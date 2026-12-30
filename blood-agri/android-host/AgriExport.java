package dev.bloodnative.tour;

import android.app.Activity;
import android.content.Intent;
import android.database.sqlite.SQLiteDatabase;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;

final class AgriExport implements AutoCloseable {
    private final Activity activity;
    private final Engine engine;
    private final AgriDatabase database;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean closed;

    AgriExport(Activity activity, Engine engine) {
        this(activity, engine, null);
    }

    AgriExport(Activity activity, Engine engine, AgriDatabase database) {
        this.activity = activity;
        this.engine = engine;
        this.database = database;
    }

    private File exportsDir() {
        File dir = new File(new File(activity.getFilesDir(), "BloodFiles"), "exports");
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
        if (!"agri".equals(module)) return false;
        if (closed) return true;
        worker.execute(() -> {
            if (closed) return;
            try {
                if ("export_file".equals(method)) {
                    String filename = args.optString(0, "export.txt").trim();
                    String payload = args.optString(1, "");
                    boolean isBase64 = args.optBoolean(2, false);
                    boolean openShare = args.optBoolean(3, true);
                    if (filename.contains("/") || filename.contains("\\") || filename.isEmpty()) {
                        reply(token, false, 400, "Invalid export filename");
                        return;
                    }
                    File out = new File(exportsDir(), filename);
                    byte[] bytes = isBase64 ? Base64.decode(payload, Base64.DEFAULT) : payload.getBytes(StandardCharsets.UTF_8);
                    try (FileOutputStream fos = new FileOutputStream(out)) {
                        fos.write(bytes);
                    }
                    if (openShare && !isBase64) {
                        main.post(() -> {
                            Intent share = new Intent(Intent.ACTION_SEND);
                            share.setType("text/plain");
                            share.putExtra(Intent.EXTRA_SUBJECT, filename);
                            share.putExtra(Intent.EXTRA_TEXT, payload);
                            activity.startActivity(Intent.createChooser(share, "Share " + filename));
                        });
                    }
                    reply(token, true, 200, "Saved " + out.getAbsolutePath() + " (" + bytes.length + " bytes)");
                    return;
                }
                if ("backup_sqlite".equals(method)) {
                    File src = activity.getDatabasePath("blood-native.sqlite");
                    if (!src.isFile()) {
                        reply(token, false, 404, "SQLite DB not initialized yet");
                        return;
                    }
                    File dst = new File(exportsDir(), "agri-os-backup.sqlite");
                    long sizeBytes;
                    if (database != null) {
                        sizeBytes = database.backupTo(dst);
                    } else {
                        try (SQLiteDatabase db = SQLiteDatabase.openDatabase(
                                src.getAbsolutePath(), null, SQLiteDatabase.OPEN_READWRITE)) {
                            AgriDatabase.checkpointWal(db);
                        }
                        sizeBytes = AgriDatabase.copyAtomic(src, dst);
                    }
                    reply(token, true, 200, "SQLite backup written: " + dst.getAbsolutePath() + " (" + sizeBytes + " bytes)");
                    return;
                }
                reply(token, false, 404, "Unknown agri method");
            } catch (FileNotFoundException e) {
                reply(token, false, 404, e.getMessage());
            } catch (Throwable e) {
                reply(token, false, 500, "Export error: " + e.getMessage());
            }
        });
        return true;
    }

    @Override public void close() {
        closed = true;
        worker.shutdown();
    }
}
