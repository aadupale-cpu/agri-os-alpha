#include <jni.h>
#include <android/log.h>
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>
#include "llama.h"

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "AgriOSLlama", __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "AgriOSLlama", __VA_ARGS__)

namespace {
std::mutex g_mtx;
std::atomic<bool> g_abort{false};
bool g_backend_inited = false;
llama_model * g_model = nullptr;
llama_context * g_ctx = nullptr;
uint32_t g_ctx_size = 0;
int32_t g_ctx_threads = 0;
std::vector<llama_token> g_kv_tokens;
std::string g_model_path;

constexpr uint32_t kDefaultCtxCap = 4096;
constexpr uint32_t kMinCtxSize = 512;
constexpr uint32_t kBatchSize = 512;
constexpr const char * kStopSeq = "<|im_end|>";
constexpr size_t kStopSeqLen = 10;

bool abort_callback(void *) {
    return g_abort.load(std::memory_order_acquire);
}

void reset_context_locked() {
    if (g_ctx != nullptr) {
        llama_free(g_ctx);
        g_ctx = nullptr;
    }
    g_ctx_size = 0;
    g_ctx_threads = 0;
    g_kv_tokens.clear();
}

void sync_kv_tokens_with_memory_locked(llama_memory_t mem) {
    if (!mem) {
        g_kv_tokens.clear();
        return;
    }
    const llama_pos pos_max = llama_memory_seq_pos_max(mem, 0);
    if (pos_max < 0) {
        g_kv_tokens.clear();
    } else {
        const size_t valid_len = static_cast<size_t>(pos_max + 1);
        if (g_kv_tokens.size() > valid_len) {
            g_kv_tokens.resize(valid_len);
        }
    }
}

void batch_set_tokens(
        llama_batch_ext * batch,
        const llama_token * tokens,
        int32_t n_tokens,
        llama_pos pos_0,
        bool need_logits) {
    llama_batch_ext_clear(batch);
    for (int32_t i = 0; i < n_tokens; ++i) {
        const int32_t idx = llama_batch_ext_add_token(batch, 0, tokens[i]);
        const llama_pos pos = pos_0 + i;
        llama_batch_ext_set_pos(batch, idx, &pos);
    }
    if (need_logits && n_tokens > 0) {
        llama_batch_ext_set_output_logits(batch, n_tokens - 1, true);
    }
}

// Returns the byte length of the longest valid UTF-8 prefix of s (excluding any incomplete trailing codepoint).
size_t valid_utf8_prefix_len(const std::string & s) {
    const size_t n = s.size();
    if (n == 0) return 0;
    // Check up to 3 trailing bytes for an incomplete multi-byte UTF-8 sequence.
    size_t back = 0;
    while (back < 3 && back < n && (static_cast<unsigned char>(s[n - 1 - back]) & 0xC0) == 0x80) {
        ++back;
    }
    if (back == n) return 0;
    const unsigned char lead = static_cast<unsigned char>(s[n - 1 - back]);
    size_t expected = 1;
    if ((lead & 0x80) == 0x00) expected = 1;
    else if ((lead & 0xE0) == 0xC0) expected = 2;
    else if ((lead & 0xF0) == 0xE0) expected = 3;
    else if ((lead & 0xF8) == 0xF0) expected = 4;
    else return n - 1 - back; // invalid lead byte, hold back

    const size_t have = back + 1;
    if (have < expected) {
        return n - have;
    }
    return n;
}

// Returns number of trailing bytes in s that form a non-empty proper prefix of kStopSeq.
size_t stop_seq_overlap_len(const std::string & s) {
    const size_t max_check = std::min(s.size(), kStopSeqLen - 1);
    for (size_t len = max_check; len > 0; --len) {
        if (s.compare(s.size() - len, len, kStopSeq, len) == 0) {
            return len;
        }
    }
    return 0;
}

bool emit_callback_chunk(JNIEnv * env, jobject callback, jmethodID on_token, const std::string & chunk) {
    if (!callback || !on_token || chunk.empty()) return true;
    jstring jchunk = env->NewStringUTF(chunk.c_str());
    if (!jchunk) {
        if (env->ExceptionCheck()) env->ExceptionClear();
        return false;
    }
    env->CallVoidMethod(callback, on_token, jchunk);
    env->DeleteLocalRef(jchunk);
    if (env->ExceptionCheck()) {
        env->ExceptionClear();
        return false;
    }
    return true;
}

std::string generate_impl(
        JNIEnv * env,
        const std::string & prompt,
        const std::string & gbnf,
        int32_t max_tokens,
        int32_t threads,
        int32_t n_ctx_cap,
        jobject callback) {
    std::lock_guard<std::mutex> lock(g_mtx);
    g_abort.store(false, std::memory_order_release);

    if (!g_model) {
        return "ERR: no GGUF model loaded";
    }

    const llama_vocab * vocab = llama_model_get_vocab(g_model);
    const int32_t n_prompt = -llama_tokenize(
        vocab, prompt.c_str(), static_cast<int32_t>(prompt.size()), nullptr, 0, true, true);
    if (n_prompt <= 0) {
        return "ERR: prompt tokenization failed";
    }
    std::vector<llama_token> prompt_tokens(static_cast<size_t>(n_prompt));
    if (llama_tokenize(
            vocab, prompt.c_str(), static_cast<int32_t>(prompt.size()),
            prompt_tokens.data(), n_prompt, true, true) < 0) {
        return "ERR: prompt tokenization failed";
    }

    int32_t n_predict = (max_tokens > 0 && max_tokens <= 2048) ? max_tokens : 256;
    const int32_t n_threads = (threads > 0 && threads <= 16) ? threads : 4;

    uint32_t target_ctx = (n_ctx_cap > 0) ? static_cast<uint32_t>(n_ctx_cap) : kDefaultCtxCap;
    const int32_t model_train_ctx = llama_model_n_ctx_train(g_model);
    if (model_train_ctx > 0 && target_ctx > static_cast<uint32_t>(model_train_ctx)) {
        target_ctx = static_cast<uint32_t>(model_train_ctx);
    }
    if (target_ctx < kMinCtxSize) {
        target_ctx = kMinCtxSize;
    }

    if (static_cast<uint32_t>(n_prompt) + 16u > target_ctx) {
        return "ERR: prompt exceeds context window (" + std::to_string(n_prompt) + "/" + std::to_string(target_ctx) + " tokens)";
    }
    const int32_t remaining_ctx = static_cast<int32_t>(target_ctx) - n_prompt;
    if (n_predict > remaining_ctx) {
        n_predict = remaining_ctx;
    }

    // Reuse persistent llama_context across turns whenever n_ctx cap matches.
    if (g_ctx == nullptr || g_ctx_size != target_ctx) {
        reset_context_locked();
        llama_context_params cparams = llama_context_default_params();
        cparams.n_ctx = target_ctx;
        cparams.n_batch = kBatchSize;
        cparams.n_ubatch = kBatchSize;
        cparams.n_threads = n_threads;
        cparams.n_threads_batch = n_threads;
        cparams.no_perf = true;
        cparams.abort_callback = abort_callback;
        cparams.abort_callback_data = nullptr;

        g_ctx = llama_init_from_model(g_model, cparams);
        if (!g_ctx) {
            return "ERR: failed to create llama context";
        }
        g_ctx_size = target_ctx;
        g_ctx_threads = n_threads;
        g_kv_tokens.clear();
    } else if (g_ctx_threads != n_threads) {
        llama_set_n_threads(g_ctx, n_threads, n_threads);
        g_ctx_threads = n_threads;
    }

    llama_memory_t mem = llama_get_memory(g_ctx);
    if (!mem) {
        reset_context_locked();
        return "ERR: llama context has no KV memory";
    }

    // Compute longest common token prefix between cached KV tokens and new prompt.
    size_t common_prefix = 0;
    const size_t max_common = std::min(g_kv_tokens.size(), prompt_tokens.size());
    while (common_prefix < max_common && g_kv_tokens[common_prefix] == prompt_tokens[common_prefix]) {
        ++common_prefix;
    }
    // Keep at least the final prompt token un-cached so logits are computed for sampling.
    if (common_prefix > 0 && common_prefix == prompt_tokens.size()) {
        --common_prefix;
    }

    const llama_pos kv_pos_max = llama_memory_seq_pos_max(mem, 0);
    if (common_prefix == 0 || kv_pos_max < 0 || static_cast<size_t>(kv_pos_max + 1) < common_prefix) {
        llama_memory_clear(mem, true);
        g_kv_tokens.clear();
        common_prefix = 0;
    } else if (common_prefix < g_kv_tokens.size() || static_cast<size_t>(kv_pos_max + 1) > common_prefix) {
        if (!llama_memory_seq_rm(mem, 0, static_cast<llama_pos>(common_prefix), -1)) {
            llama_memory_clear(mem, true);
            g_kv_tokens.clear();
            common_prefix = 0;
        } else {
            g_kv_tokens.resize(common_prefix);
        }
    }

    LOGI("KV prefix reuse: %zu/%d tokens cached (n_ctx=%u)", common_prefix, n_prompt, g_ctx_size);

    llama_batch_ext * batch = llama_batch_ext_init(g_ctx);
    if (!batch) {
        return "ERR: failed to allocate llama batch";
    }

    // Evaluate only the uncached suffix of prompt_tokens in chunks of kBatchSize.
    const uint32_t batch_cap = std::max<uint32_t>(1u, llama_n_batch(g_ctx));
    size_t eval_pos = common_prefix;
    bool aborted = false;
    while (eval_pos < prompt_tokens.size()) {
        if (g_abort.load(std::memory_order_acquire)) {
            aborted = true;
            break;
        }
        const int32_t chunk_len = static_cast<int32_t>(
            std::min<size_t>(prompt_tokens.size() - eval_pos, batch_cap));
        const bool is_last_chunk = (eval_pos + static_cast<size_t>(chunk_len) == prompt_tokens.size());
        batch_set_tokens(
            batch,
            prompt_tokens.data() + eval_pos,
            chunk_len,
            static_cast<llama_pos>(eval_pos),
            is_last_chunk);

        const int32_t rc = llama_process(g_ctx, LLAMA_PROCESS_TYPE_DECODE, batch);
        if (rc != 0) {
            if (rc == 2 || g_abort.load(std::memory_order_acquire)) {
                sync_kv_tokens_with_memory_locked(mem);
                aborted = true;
                break;
            }
            llama_memory_clear(mem, true);
            g_kv_tokens.clear();
            llama_batch_ext_free(batch);
            return "ERR: prompt decode failed (" + std::to_string(rc) + ")";
        }
        g_kv_tokens.insert(
            g_kv_tokens.end(),
            prompt_tokens.begin() + static_cast<std::ptrdiff_t>(eval_pos),
            prompt_tokens.begin() + static_cast<std::ptrdiff_t>(eval_pos + chunk_len));
        eval_pos += static_cast<size_t>(chunk_len);
    }

    if (aborted) {
        llama_batch_ext_free(batch);
        return "";
    }

    // Build sampler chain with optional lazy GBNF grammar triggered on "<tool_call>".
    auto sparams = llama_sampler_chain_default_params();
    sparams.no_perf = true;
    llama_sampler * smpl = llama_sampler_chain_init(sparams);
    if (!gbnf.empty()) {
        const char * triggers[1] = { "<tool_call>" };
        llama_sampler * grm = llama_sampler_init_grammar_lazy_patterns(
            vocab, gbnf.c_str(), "root", triggers, 1, nullptr, 0);
        if (grm != nullptr) {
            llama_sampler_chain_add(smpl, grm);
        } else {
            LOGE("Failed to initialize lazy GBNF grammar; falling back to unconstrained sampling");
        }
    }
    llama_sampler_chain_add(smpl, llama_sampler_init_top_k(40));
    llama_sampler_chain_add(smpl, llama_sampler_init_top_p(0.92f, 1));
    llama_sampler_chain_add(smpl, llama_sampler_init_temp(0.35f));
    llama_sampler_chain_add(smpl, llama_sampler_init_dist(42));

    jmethodID on_token = nullptr;
    if (callback != nullptr && env != nullptr) {
        jclass cb_cls = env->GetObjectClass(callback);
        if (cb_cls != nullptr) {
            on_token = env->GetMethodID(cb_cls, "onToken", "(Ljava/lang/String;)V");
            env->DeleteLocalRef(cb_cls);
            if (env->ExceptionCheck()) {
                env->ExceptionClear();
                on_token = nullptr;
            }
        }
    }

    std::string generated;
    std::string pending;
    llama_pos n_pos = static_cast<llama_pos>(prompt_tokens.size());
    bool hit_stop_seq = false;

    for (int32_t i = 0; i < n_predict; ++i) {
        if (g_abort.load(std::memory_order_acquire)) {
            break;
        }
        const llama_token next_tok = llama_sampler_sample(smpl, g_ctx, -1);
        if (llama_vocab_is_eog(vocab, next_tok)) {
            break;
        }

        char piece[256];
        const int32_t plen = llama_token_to_piece(vocab, next_tok, piece, sizeof(piece), 0, true);
        if (plen > 0) {
            pending.append(piece, static_cast<size_t>(plen));

            const size_t stop_pos = pending.find(kStopSeq);
            if (stop_pos != std::string::npos) {
                std::string before = pending.substr(0, stop_pos);
                const size_t safe_len = valid_utf8_prefix_len(before);
                if (safe_len > 0) {
                    const std::string out_piece = before.substr(0, safe_len);
                    generated.append(out_piece);
                    emit_callback_chunk(env, callback, on_token, out_piece);
                }
                pending.clear();
                hit_stop_seq = true;
                break;
            }

            // Stream only valid UTF-8 bytes that are not a partial prefix of "<|im_end|>".
            const size_t utf8_len = valid_utf8_prefix_len(pending);
            if (utf8_len > 0) {
                const std::string utf8_part = pending.substr(0, utf8_len);
                const size_t hold = stop_seq_overlap_len(utf8_part);
                const size_t emit_len = utf8_len - hold;
                if (emit_len > 0) {
                    const std::string out_piece = pending.substr(0, emit_len);
                    generated.append(out_piece);
                    pending.erase(0, emit_len);
                    if (!emit_callback_chunk(env, callback, on_token, out_piece)) {
                        break;
                    }
                }
            }
        }

        if (i + 1 >= n_predict || g_abort.load(std::memory_order_acquire)) {
            break;
        }
        if (static_cast<uint32_t>(n_pos) >= g_ctx_size) {
            break;
        }

        batch_set_tokens(batch, &next_tok, 1, n_pos, true);
        const int32_t rc = llama_process(g_ctx, LLAMA_PROCESS_TYPE_DECODE, batch);
        if (rc != 0) {
            if (rc == 2 || g_abort.load(std::memory_order_acquire)) {
                sync_kv_tokens_with_memory_locked(mem);
            } else {
                llama_memory_clear(mem, true);
                g_kv_tokens.clear();
            }
            break;
        }
        g_kv_tokens.push_back(next_tok);
        n_pos += 1;
    }

    if (!hit_stop_seq && !pending.empty() && !g_abort.load(std::memory_order_acquire)) {
        const size_t safe_len = valid_utf8_prefix_len(pending);
        if (safe_len > 0) {
            const std::string tail = pending.substr(0, safe_len);
            generated.append(tail);
            emit_callback_chunk(env, callback, on_token, tail);
        }
    }

    llama_batch_ext_free(batch);
    llama_sampler_free(smpl);

    return generated;
}
} // namespace

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeInfo(JNIEnv * env, jclass) {
    std::lock_guard<std::mutex> lock(g_mtx);
    std::string out = "{\"engine\":\"llama.cpp-arm64\",\"loaded\":";
    out += (g_model != nullptr ? "true" : "false");
    out += ",\"model\":\"";
    out += g_model_path;
    out += "\",\"n_ctx\":";
    out += std::to_string(g_ctx_size);
    out += ",\"kv_tokens\":";
    out += std::to_string(g_kv_tokens.size());
    out += "}";
    return env->NewStringUTF(out.c_str());
}

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeLoadModel(JNIEnv * env, jclass, jstring jpath) {
    const char * cpath = env->GetStringUTFChars(jpath, nullptr);
    std::string path = cpath ? cpath : "";
    env->ReleaseStringUTFChars(jpath, cpath);

    std::lock_guard<std::mutex> lock(g_mtx);
    if (!g_backend_inited) {
        llama_backend_init();
        g_backend_inited = true;
    }
    reset_context_locked();
    if (g_model != nullptr) {
        llama_model_free(g_model);
        g_model = nullptr;
        g_model_path.clear();
    }
    llama_model_params mparams = llama_model_default_params();
    mparams.n_gpu_layers = 0;
    llama_model * loaded = llama_model_load_from_file(path.c_str(), mparams);
    if (!loaded) {
        LOGE("Failed to load GGUF model: %s", path.c_str());
        return env->NewStringUTF("ERR: failed to load GGUF model");
    }
    g_model = loaded;
    g_model_path = path;
    LOGI("Loaded ARM64 GGUF model: %s", path.c_str());
    return env->NewStringUTF("OK");
}

extern "C" JNIEXPORT void JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeUnload(JNIEnv *, jclass) {
    g_abort.store(true, std::memory_order_release);
    std::lock_guard<std::mutex> lock(g_mtx);
    reset_context_locked();
    if (g_model != nullptr) {
        llama_model_free(g_model);
        g_model = nullptr;
        g_model_path.clear();
    }
}

extern "C" JNIEXPORT void JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeAbort(JNIEnv *, jclass) {
    g_abort.store(true, std::memory_order_release);
}

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeGenerate(
        JNIEnv * env, jclass, jstring jprompt, jint max_tokens, jint threads) {
    const char * cprompt = jprompt ? env->GetStringUTFChars(jprompt, nullptr) : nullptr;
    std::string prompt = cprompt ? cprompt : "";
    if (cprompt) env->ReleaseStringUTFChars(jprompt, cprompt);

    std::string out = generate_impl(env, prompt, "", max_tokens, threads, static_cast<int32_t>(kDefaultCtxCap), nullptr);
    return env->NewStringUTF(out.c_str());
}

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeGenerateStream(
        JNIEnv * env,
        jclass,
        jstring jprompt,
        jstring jgrammar,
        jint max_tokens,
        jint threads,
        jint n_ctx_cap,
        jobject callback) {
    const char * cprompt = jprompt ? env->GetStringUTFChars(jprompt, nullptr) : nullptr;
    std::string prompt = cprompt ? cprompt : "";
    if (cprompt) env->ReleaseStringUTFChars(jprompt, cprompt);

    const char * cgrammar = jgrammar ? env->GetStringUTFChars(jgrammar, nullptr) : nullptr;
    std::string gbnf = cgrammar ? cgrammar : "";
    if (cgrammar) env->ReleaseStringUTFChars(jgrammar, cgrammar);

    std::string out = generate_impl(env, prompt, gbnf, max_tokens, threads, n_ctx_cap, callback);
    return env->NewStringUTF(out.c_str());
}
