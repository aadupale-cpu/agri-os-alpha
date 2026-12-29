#include <jni.h>
#include <android/log.h>
#include <mutex>
#include <string>
#include <vector>
#include "llama.h"

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "AgriOSLlama", __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "AgriOSLlama", __VA_ARGS__)

namespace {
std::mutex g_mtx;
bool g_backend_inited = false;
llama_model * g_model = nullptr;
std::string g_model_path;

void batch_set_tokens(llama_batch_ext * batch, const llama_token * tokens, int32_t n_tokens, llama_pos pos_0) {
    llama_batch_ext_clear(batch);
    for (int32_t i = 0; i < n_tokens; ++i) {
        const int32_t idx = llama_batch_ext_add_token(batch, 0, tokens[i]);
        const llama_pos pos = pos_0 + i;
        llama_batch_ext_set_pos(batch, idx, &pos);
    }
    llama_batch_ext_set_output_logits(batch, n_tokens - 1, true);
}
} // namespace

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeInfo(JNIEnv * env, jclass) {
    std::lock_guard<std::mutex> lock(g_mtx);
    std::string out = "{\"engine\":\"llama.cpp-arm64\",\"loaded\":";
    out += (g_model != nullptr ? "true" : "false");
    out += ",\"model\":\"";
    out += g_model_path;
    out += "\"}";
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
    std::lock_guard<std::mutex> lock(g_mtx);
    if (g_model != nullptr) {
        llama_model_free(g_model);
        g_model = nullptr;
        g_model_path.clear();
    }
}

extern "C" JNIEXPORT jstring JNICALL
Java_dev_bloodnative_tour_AgriLlama_nativeGenerate(JNIEnv * env, jclass, jstring jprompt, jint max_tokens, jint threads) {
    const char * cprompt = env->GetStringUTFChars(jprompt, nullptr);
    std::string prompt = cprompt ? cprompt : "";
    env->ReleaseStringUTFChars(jprompt, cprompt);

    std::lock_guard<std::mutex> lock(g_mtx);
    if (!g_model) {
        return env->NewStringUTF("ERR: no GGUF model loaded");
    }
    const llama_vocab * vocab = llama_model_get_vocab(g_model);
    int32_t n_prompt = -llama_tokenize(vocab, prompt.c_str(), static_cast<int32_t>(prompt.size()), nullptr, 0, true, true);
    if (n_prompt <= 0) {
        return env->NewStringUTF("ERR: prompt tokenization failed");
    }
    std::vector<llama_token> prompt_tokens(static_cast<size_t>(n_prompt));
    if (llama_tokenize(vocab, prompt.c_str(), static_cast<int32_t>(prompt.size()), prompt_tokens.data(), n_prompt, true, true) < 0) {
        return env->NewStringUTF("ERR: prompt tokenization failed");
    }

    int32_t n_predict = max_tokens > 0 && max_tokens <= 1024 ? max_tokens : 256;
    llama_context_params cparams = llama_context_default_params();
    cparams.n_ctx = static_cast<uint32_t>(n_prompt + n_predict + 64);
    cparams.n_batch = static_cast<uint32_t>(n_prompt > 512 ? n_prompt : 512);
    cparams.n_threads = threads > 0 ? threads : 4;
    cparams.n_threads_batch = cparams.n_threads;
    cparams.no_perf = true;

    llama_context * ctx = llama_init_from_model(g_model, cparams);
    if (!ctx) {
        return env->NewStringUTF("ERR: failed to create llama context");
    }

    auto sparams = llama_sampler_chain_default_params();
    sparams.no_perf = true;
    llama_sampler * smpl = llama_sampler_chain_init(sparams);
    llama_sampler_chain_add(smpl, llama_sampler_init_top_k(40));
    llama_sampler_chain_add(smpl, llama_sampler_init_top_p(0.92f, 1));
    llama_sampler_chain_add(smpl, llama_sampler_init_temp(0.35f));
    llama_sampler_chain_add(smpl, llama_sampler_init_dist(42));

    llama_batch_ext * batch = llama_batch_ext_init(ctx);
    batch_set_tokens(batch, prompt_tokens.data(), n_prompt, 0);

    std::string generated;
    int32_t n_tokens = n_prompt;
    for (int32_t n_pos = 0; n_pos + n_tokens < n_prompt + n_predict; ) {
        if (llama_process(ctx, LLAMA_PROCESS_TYPE_DECODE, batch) != 0) {
            break;
        }
        n_pos += n_tokens;
        llama_token next_tok = llama_sampler_sample(smpl, ctx, -1);
        if (llama_vocab_is_eog(vocab, next_tok)) {
            break;
        }
        char piece[256];
        int32_t plen = llama_token_to_piece(vocab, next_tok, piece, sizeof(piece), 0, true);
        if (plen > 0) {
            generated.append(piece, static_cast<size_t>(plen));
            if (generated.find("<|im_end|>") != std::string::npos) {
                generated.erase(generated.find("<|im_end|>"));
                break;
            }
        }
        batch_set_tokens(batch, &next_tok, 1, n_pos);
        n_tokens = 1;
    }

    llama_batch_ext_free(batch);
    llama_sampler_free(smpl);
    llama_free(ctx);

    return env->NewStringUTF(generated.c_str());
}
