package dev.bloodnative.tour;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONObject;

final class AgriLlama implements AutoCloseable {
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
    private static native String nativeGenerate(String prompt, int maxTokens, int threads);

    private final Context context;
    private final Engine engine;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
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

    private void reply(int token, boolean ok, int code, String body) {
        if (token == 0 || closed) return;
        main.post(() -> {
            if (!closed) engine.reply(token, ok, code, body == null ? "" : body);
        });
    }

    boolean call(int token, String module, String method, JSONArray args) {
        if (!"llama".equals(module)) return false;
        worker.execute(() -> {
            try {
                switch (method) {
                    case "info": {
                        JSONObject obj = nativeAvailable ? new JSONObject(nativeInfo()) : new JSONObject();
                        obj.put("available", nativeAvailable);
                        JSONArray list = new JSONArray();
                        File[] files = modelsDir().listFiles();
                        if (files != null) {
                            for (File f : files) {
                                if (f.isFile() && f.getName().endsWith(".gguf")) {
                                    list.put(f.getName() + " (" + (f.length() / (1024 * 1024)) + "MB)");
                                }
                            }
                        }
                        obj.put("models", list);
                        obj.put("models_dir", modelsDir().getAbsolutePath());
                        reply(token, true, 200, obj.toString());
                        break;
                    }
                    case "load": {
                        if (!nativeAvailable) { reply(token, false, 503, "libagrios_llama.so unavailable"); return; }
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
                        if (!nativeAvailable) { reply(token, false, 503, "libagrios_llama.so unavailable"); return; }
                        String prompt = args.optString(0, "");
                        int maxTokens = args.optInt(1, 256);
                        int threads = Math.max(2, Math.min(6, Runtime.getRuntime().availableProcessors() / 2));
                        String out = nativeGenerate(prompt, maxTokens, threads);
                        if (out.startsWith("ERR:")) reply(token, false, 500, out);
                        else reply(token, true, 200, out);
                        break;
                    }
                    case "download": {
                        String urlStr = args.optString(0, "").trim();
                        String filename = args.optString(1, "qwen2.5-0.5b-instruct-q4_k_m.gguf").trim();
                        if (filename.contains("/") || filename.contains("\\") || !filename.endsWith(".gguf")) {
                            reply(token, false, 400, "Invalid .gguf filename");
                            return;
                        }
                        File dst = new File(modelsDir(), filename);
                        File tmp = new File(modelsDir(), "." + filename + ".part");
                        URL url = new URL(urlStr);
                        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
                        conn.setInstanceFollowRedirects(true);
                        conn.setConnectTimeout(15000);
                        conn.setReadTimeout(60000);
                        int code = conn.getResponseCode();
                        if (code < 200 || code >= 300) {
                            conn.disconnect();
                            reply(token, false, code, "GGUF download failed (HTTP " + code + ")");
                            return;
                        }
                        try (InputStream in = conn.getInputStream(); FileOutputStream out = new FileOutputStream(tmp)) {
                            byte[] buf = new byte[32768];
                            int n;
                            while ((n = in.read(buf)) != -1) {
                                if (closed) { tmp.delete(); return; }
                                out.write(buf, 0, n);
                            }
                        } finally {
                            conn.disconnect();
                        }
                        if (dst.exists()) dst.delete();
                        if (!tmp.renameTo(dst)) throw new RuntimeException("Failed moving GGUF into models/");
                        reply(token, true, 200, "Downloaded " + filename + " (" + (dst.length() / (1024 * 1024)) + "MB)");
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
                reply(token, false, 500, "llama error: " + e.getMessage());
            }
        });
        return true;
    }

    @Override public void close() {
        closed = true;
        worker.execute(() -> {
            if (nativeAvailable) nativeUnload();
        });
        worker.shutdown();
    }
}
