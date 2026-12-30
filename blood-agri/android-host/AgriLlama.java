package dev.bloodnative.tour;

import android.app.ActivityManager;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ForkJoinPool;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONArray;
import org.json.JSONObject;

final class AgriLlama implements AutoCloseable {
    private static final long MIN_DOWNLOAD_FREE_BYTES = 500L * 1024L * 1024L;
    private static final long THREE_GB_BYTES = 3L * 1024L * 1024L * 1024L;
    private static final long PROGRESS_INTERVAL_MS = 400L;
    private static final long PROGRESS_STEP_BYTES = 1024L * 1024L;
    private static final int MAX_REDIRECTS = 10;

    interface TokenCallback {
        void onToken(String piece);
    }

    private static boolean nativeAvailable;
    static {
        try {
            System.loadLibrary("agrios_llama");
            nativeAvailable = true;
        } catch (Throwable t) {
            nativeAvailable = false;
        }
    }

    private static native String nativeInfo();
    private static native String nativeLoadModel(String path);
    private static native void nativeUnload();
    private static native void nativeAbort();
    private static native String nativeGenerate(String prompt, int maxTokens, int threads);
    private static native String nativeGenerateStream(
        String prompt, String grammar, int maxTokens, int threads, int nCtxCap, TokenCallback callback);

    private final Context context;
    private final Engine engine;
    private final ExecutorService downloadWorker = Executors.newSingleThreadExecutor();
    private final ExecutorService inferenceWorker = Executors.newSingleThreadExecutor();
    private final Map<Integer, Runnable> cancellations = new ConcurrentHashMap<>();
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile int activeInferenceToken;
    private volatile boolean closed;

    AgriLlama(Context context, Engine engine) {
        this.context = context.getApplicationContext();
        this.engine = engine;
    }

    private File modelsDir() {
        File dir = new File(new File(context.getFilesDir(), "BloodFiles"), "models");
        if (!dir.exists()) dir.mkdirs();
        return dir;
    }

    private int computeAdaptiveContextCap() {
        try {
            ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
            if (am != null) {
                ActivityManager.MemoryInfo mi = new ActivityManager.MemoryInfo();
                am.getMemoryInfo(mi);
                return mi.availMem >= THREE_GB_BYTES ? 4096 : 2048;
            }
        } catch (Throwable ignored) {
        }
        return 2048;
    }

    private void reply(int token, boolean ok, int code, String body) {
        if (token != 0) cancellations.remove(token);
        if (token == 0 || closed) return;
        main.post(() -> {
            if (!closed) engine.reply(token, ok, code, body == null ? "" : body, false);
        });
    }

    private void replyChunk(int token, int code, String body) {
        if (token == 0 || closed) return;
        main.post(() -> {
            if (!closed) engine.reply(token, true, code, body == null ? "" : body, true);
        });
    }

    void cancel(int token) {
        if (token == 0) return;
        Runnable action = cancellations.remove(token);
        if (action != null) action.run();
    }

    boolean call(int token, String module, String method, JSONArray args) {
        if (!"llama".equals(module)) return false;
        if (closed) return true;

        if ("download".equals(method) || "download_stream".equals(method)) {
            String urlStr = args.optString(0, "").trim();
            String filename = args.optString(1, "qwen2.5-0.5b-instruct-q4_k_m.gguf").trim();
            String expectedSha256 = args.optString(2, "").trim().toLowerCase(Locale.US);
            DownloadTask job = new DownloadTask(token, urlStr, filename, expectedSha256);
            if (token != 0) cancellations.put(token, job::cancel);
            try {
                job.setTask(downloadWorker.submit(job));
            } catch (RejectedExecutionException e) {
                if (token != 0) cancellations.remove(token);
            }
            return true;
        }

        final AtomicBoolean taskCancelled = new AtomicBoolean(false);
        try {
            Future<?> future = inferenceWorker.submit(() -> runInference(token, method, args, taskCancelled));
            if (token != 0) {
                cancellations.put(token, () -> {
                    taskCancelled.set(true);
                    future.cancel(false);
                    if (nativeAvailable && activeInferenceToken == token) {
                        nativeAbort();
                    }
                });
            }
        } catch (RejectedExecutionException e) {
            if (token != 0) cancellations.remove(token);
        }
        return true;
    }

    private void runInference(int token, String method, JSONArray args, AtomicBoolean taskCancelled) {
        if (closed || taskCancelled.get()) return;
        activeInferenceToken = token;
        try {
            switch (method) {
                case "info": {
                    JSONObject obj = nativeAvailable ? new JSONObject(nativeInfo()) : new JSONObject();
                    obj.put("available", nativeAvailable);
                    obj.put("n_ctx_cap", computeAdaptiveContextCap());
                    JSONArray list = new JSONArray();
                    File dir = modelsDir();
                    File[] files = dir.listFiles();
                    if (files != null) {
                        for (File f : files) {
                            if (f.isFile() && f.getName().endsWith(".gguf")) {
                                list.put(f.getName() + " (" + (f.length() / (1024L * 1024L)) + "MB)");
                            }
                        }
                    }
                    obj.put("models", list);
                    obj.put("models_dir", dir.getAbsolutePath());
                    reply(token, true, 200, obj.toString());
                    break;
                }
                case "load": {
                    if (!nativeAvailable) {
                        reply(token, false, 503, "libagrios_llama.so unavailable");
                        return;
                    }
                    String name = args.optString(0, "").trim();
                    File target = name.startsWith("/") ? new File(name) : new File(modelsDir(), name);
                    if (!target.isFile()) {
                        reply(token, false, 404, "GGUF model not found at " + target.getAbsolutePath());
                        return;
                    }
                    String res = nativeLoadModel(target.getAbsolutePath());
                    if ("OK".equals(res)) reply(token, true, 200, "Loaded " + target.getName());
                    else reply(token, false, 500, res);
                    break;
                }
                case "generate": {
                    if (!nativeAvailable) {
                        reply(token, false, 503, "libagrios_llama.so unavailable");
                        return;
                    }
                    String prompt = args.optString(0, "");
                    int maxTokens = args.optInt(1, 256);
                    String grammar = args.optString(2, "");
                    int threads = Math.max(2, Math.min(6, Runtime.getRuntime().availableProcessors() / 2));
                    int nCtxCap = computeAdaptiveContextCap();
                    String out = nativeGenerateStream(prompt, grammar, maxTokens, threads, nCtxCap, null);
                    if (taskCancelled.get() || closed) return;
                    if (out != null && out.startsWith("ERR:")) reply(token, false, 500, out);
                    else reply(token, true, 200, out == null ? "" : out);
                    break;
                }
                case "generate_stream": {
                    if (!nativeAvailable) {
                        reply(token, false, 503, "libagrios_llama.so unavailable");
                        return;
                    }
                    String prompt = args.optString(0, "");
                    int maxTokens = args.optInt(1, 256);
                    String grammar = args.optString(2, "");
                    int threads = Math.max(2, Math.min(6, Runtime.getRuntime().availableProcessors() / 2));
                    int nCtxCap = computeAdaptiveContextCap();
                    String out = nativeGenerateStream(prompt, grammar, maxTokens, threads, nCtxCap, piece -> {
                        if (!closed && !taskCancelled.get() && piece != null && !piece.isEmpty()) {
                            replyChunk(token, 200, piece);
                        }
                    });
                    if (taskCancelled.get() || closed) return;
                    if (out != null && out.startsWith("ERR:")) {
                        reply(token, false, 500, out);
                    } else {
                        reply(token, true, 200, "");
                    }
                    break;
                }
                case "abort": {
                    if (nativeAvailable) nativeAbort();
                    reply(token, true, 200, "Aborted");
                    break;
                }
                case "unload": {
                    if (nativeAvailable) nativeUnload();
                    reply(token, true, 200, "Unloaded model");
                    break;
                }
                default:
                    reply(token, false, 404, "Unknown llama method");
            }
        } catch (Throwable e) {
            if (!taskCancelled.get() && !closed) {
                String msg = e.getMessage();
                reply(token, false, 500, "llama error: " + (msg != null && !msg.isEmpty() ? msg : e.getClass().getSimpleName()));
            }
        } finally {
            if (activeInferenceToken == token) activeInferenceToken = 0;
            if (token != 0) cancellations.remove(token);
        }
    }

    private static boolean isValidSha256Hex(String s) {
        if (s == null || s.length() != 64) return false;
        for (int i = 0; i < 64; i++) {
            char c = s.charAt(i);
            boolean hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
            if (!hex) return false;
        }
        return true;
    }

    private static String computeFileSha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream fis = new FileInputStream(file)) {
            byte[] buf = new byte[65536];
            int n;
            while ((n = fis.read(buf)) != -1) {
                digest.update(buf, 0, n);
            }
        }
        byte[] hash = digest.digest();
        StringBuilder sb = new StringBuilder(64);
        for (byte b : hash) {
            sb.append(String.format(Locale.US, "%02x", b & 0xff));
        }
        return sb.toString();
    }

    private final class DownloadTask implements Runnable {
        private final int token;
        private final String urlStr;
        private final String filename;
        private final String expectedSha256;
        private volatile boolean cancelled;
        private volatile HttpURLConnection activeConn;
        private volatile Future<?> task;

        DownloadTask(int token, String urlStr, String filename, String expectedSha256) {
            this.token = token;
            this.urlStr = urlStr;
            this.filename = filename;
            this.expectedSha256 = expectedSha256 == null ? "" : expectedSha256;
        }

        void setTask(Future<?> task) {
            this.task = task;
            if (cancelled && task != null) task.cancel(true);
        }

        void cancel() {
            cancelled = true;
            Future<?> f = task;
            if (f != null) f.cancel(true);
            HttpURLConnection conn = activeConn;
            if (conn != null) {
                ForkJoinPool.commonPool().execute(() -> {
                    try {
                        conn.disconnect();
                    } catch (Throwable ignored) {
                    }
                });
            }
        }

        private void emitProgress(long downloaded, long total, long resumed) {
            try {
                JSONObject p = new JSONObject();
                p.put("event", "download_progress");
                p.put("filename", filename);
                p.put("downloaded_bytes", downloaded);
                p.put("total_bytes", total);
                p.put("resumed_bytes", resumed);
                int pct = total > 0 ? (int) Math.min(100L, (downloaded * 100L) / total) : -1;
                p.put("pct", pct);
                replyChunk(token, 206, p.toString());
            } catch (Throwable ignored) {
            }
        }

        private boolean verifyAndPromote(File tmp, File dst) throws Exception {
            if (!expectedSha256.isEmpty()) {
                String actual = computeFileSha256(tmp);
                if (!actual.equalsIgnoreCase(expectedSha256)) {
                    tmp.delete();
                    reply(token, false, 422,
                        "SHA-256 mismatch for " + filename + ": expected " + expectedSha256 + ", got " + actual);
                    return false;
                }
            }
            if (dst.exists() && !dst.delete()) {
                throw new IOException("Failed replacing existing GGUF: " + dst.getName());
            }
            if (!tmp.renameTo(dst)) {
                throw new IOException("Failed moving GGUF into models/");
            }
            String verifiedNote = expectedSha256.isEmpty() ? "" : ", sha256 verified";
            reply(token, true, 200,
                "Downloaded " + filename + " (" + (dst.length() / (1024L * 1024L)) + "MB" + verifiedNote + ")");
            return true;
        }

        @Override public void run() {
            File tmp = null;
            boolean deletePartOnExit = false;
            try {
                if (cancelled || closed || Thread.currentThread().isInterrupted()) return;
                if (filename.isEmpty() || filename.startsWith(".") ||
                    filename.contains("/") || filename.contains("\\") ||
                    !filename.endsWith(".gguf")) {
                    reply(token, false, 400, "Invalid .gguf filename");
                    return;
                }
                if (urlStr.isEmpty()) {
                    reply(token, false, 400, "Missing GGUF download URL");
                    return;
                }
                if (!expectedSha256.isEmpty() && !isValidSha256Hex(expectedSha256)) {
                    reply(token, false, 400, "Invalid expectedSha256 hex digest (need 64 hex chars)");
                    return;
                }

                File dir = modelsDir();
                long usableBytes = dir.getUsableSpace();
                if (usableBytes <= MIN_DOWNLOAD_FREE_BYTES) {
                    reply(token, false, 507,
                        "Insufficient storage space: " + (usableBytes / (1024L * 1024L)) +
                        "MB available, need > 500MB");
                    return;
                }

                URL currentUrl = new URL(urlStr);
                File dst = new File(dir, filename);
                tmp = new File(dir, "." + filename + ".part");
                long existingBytes = (tmp.isFile() && tmp.length() > 0L) ? tmp.length() : 0L;
                boolean retriedRange = false;

                for (int hop = 0; hop <= MAX_REDIRECTS; hop++) {
                    if (cancelled || closed || Thread.currentThread().isInterrupted()) return;
                    String protocol = currentUrl.getProtocol();
                    if (currentUrl.getHost() == null || currentUrl.getHost().isEmpty() ||
                        !("https".equalsIgnoreCase(protocol) || "http".equalsIgnoreCase(protocol))) {
                        reply(token, false, 400, "Invalid GGUF download URL protocol");
                        return;
                    }

                    HttpURLConnection conn = (HttpURLConnection) currentUrl.openConnection();
                    activeConn = conn;
                    try {
                        if (cancelled || closed) return;
                        conn.setInstanceFollowRedirects(false);
                        conn.setConnectTimeout(15000);
                        conn.setReadTimeout(60000);
                        conn.setRequestMethod("GET");
                        conn.setRequestProperty("User-Agent", "AgriOS-Android/1.0");
                        if (existingBytes > 0L) {
                            conn.setRequestProperty("Range", "bytes=" + existingBytes + "-");
                        }

                        int code = conn.getResponseCode();
                        if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                            String location = conn.getHeaderField("Location");
                            if (location == null || location.trim().isEmpty()) {
                                reply(token, false, code, "GGUF download redirect missing Location (HTTP " + code + ")");
                                return;
                            }
                            if (hop == MAX_REDIRECTS) {
                                reply(token, false, 502, "GGUF download failed: too many redirects");
                                return;
                            }
                            currentUrl = new URL(currentUrl, location.trim());
                            continue;
                        }

                        if (code == 416 && existingBytes > 0L && !retriedRange) {
                            if (!expectedSha256.isEmpty() && tmp.isFile()) {
                                String actual = computeFileSha256(tmp);
                                if (actual.equalsIgnoreCase(expectedSha256)) {
                                    verifyAndPromote(tmp, dst);
                                    return;
                                }
                            }
                            tmp.delete();
                            existingBytes = 0L;
                            retriedRange = true;
                            hop--;
                            continue;
                        }

                        if (code != 200 && code != 206) {
                            reply(token, false, code, "GGUF download failed (HTTP " + code + ")");
                            return;
                        }

                        boolean append = (code == 206 && existingBytes > 0L);
                        long resumedOffset = append ? existingBytes : 0L;
                        long contentLength = conn.getContentLengthLong();
                        long totalBytes = contentLength > 0L ? (resumedOffset + contentLength) : -1L;
                        long currentUsable = dir.getUsableSpace();
                        if (contentLength > 0L && contentLength >= currentUsable) {
                            reply(token, false, 507,
                                "Insufficient storage for model (" + (contentLength / (1024L * 1024L)) +
                                "MB required, " + (currentUsable / (1024L * 1024L)) + "MB available)");
                            return;
                        }

                        long downloaded = resumedOffset;
                        long lastNotifyBytes = downloaded;
                        long lastNotifyMs = SystemClock.uptimeMillis();
                        emitProgress(downloaded, totalBytes, resumedOffset);

                        try (InputStream in = conn.getInputStream();
                             FileOutputStream out = new FileOutputStream(tmp, append)) {
                            byte[] buf = new byte[32768];
                            int n;
                            while ((n = in.read(buf)) != -1) {
                                if (cancelled || closed || Thread.currentThread().isInterrupted()) {
                                    return;
                                }
                                out.write(buf, 0, n);
                                downloaded += n;
                                long nowMs = SystemClock.uptimeMillis();
                                if (downloaded - lastNotifyBytes >= PROGRESS_STEP_BYTES ||
                                    nowMs - lastNotifyMs >= PROGRESS_INTERVAL_MS) {
                                    emitProgress(downloaded, totalBytes, resumedOffset);
                                    lastNotifyBytes = downloaded;
                                    lastNotifyMs = nowMs;
                                }
                            }
                            out.flush();
                        }

                        if (cancelled || closed || Thread.currentThread().isInterrupted()) return;
                        emitProgress(downloaded, totalBytes > 0L ? totalBytes : downloaded, resumedOffset);
                        verifyAndPromote(tmp, dst);
                        return;
                    } finally {
                        activeConn = null;
                        conn.disconnect();
                    }
                }
            } catch (Throwable e) {
                if (!cancelled && !closed) {
                    String msg = e.getMessage();
                    reply(token, false, 500, "GGUF download error: " +
                        (msg != null && !msg.isEmpty() ? msg : e.getClass().getSimpleName()));
                }
            } finally {
                if (token != 0) cancellations.remove(token);
                if (deletePartOnExit && tmp != null && tmp.exists()) {
                    tmp.delete();
                }
            }
        }
    }

    @Override public void close() {
        closed = true;
        if (nativeAvailable) nativeAbort();
        for (Runnable action : cancellations.values()) {
            try {
                action.run();
            } catch (Throwable ignored) {
            }
        }
        cancellations.clear();
        downloadWorker.shutdownNow();
        try {
            inferenceWorker.execute(() -> {
                if (nativeAvailable) nativeUnload();
            });
        } catch (RejectedExecutionException ignored) {
        }
        inferenceWorker.shutdown();
    }
}
