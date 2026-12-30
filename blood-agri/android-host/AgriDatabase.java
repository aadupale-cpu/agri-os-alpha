package dev.bloodnative.tour;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteConstraintException;
import android.database.sqlite.SQLiteCursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteException;
import android.database.sqlite.SQLiteProgram;
import android.database.sqlite.SQLiteStatement;
import android.util.Base64;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.util.Locale;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

final class AgriDatabase implements AutoCloseable {
    private final File file;
    private final Engine engine;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private SQLiteDatabase connection;
    private boolean walEnabled;
    private volatile boolean closed;

    AgriDatabase(Context context, Engine engine) {
        this.file = context.getDatabasePath("blood-native.sqlite");
        this.engine = engine;
    }

    private SQLiteDatabase openDb() throws IOException {
        if (closed) throw new IOException("Database closed");
        if (connection != null && connection.isOpen()) return connection;
        File parent = file.getParentFile();
        if (parent == null) throw new IOException("Missing database directory");
        if (!parent.exists() && !parent.mkdirs()) throw new IOException("Cannot create database directory");
        if (Files.isSymbolicLink(file.toPath()) ||
            !new File(parent.getCanonicalFile(), file.getName()).equals(file.getCanonicalFile())) {
            throw new IOException("Unsafe database path");
        }
        SQLiteDatabase db = SQLiteDatabase.openOrCreateDatabase(file, null);
        try {
            walEnabled = db.enableWriteAheadLogging();
            db.setForeignKeyConstraintsEnabled(true);
            try (Cursor cursor = db.rawQuery("PRAGMA busy_timeout=5000", null)) {
                cursor.moveToFirst();
            }
            connection = db;
            return connection;
        } catch (RuntimeException error) {
            db.close();
            throw error;
        }
    }

    boolean call(int token, String module, String method, JSONArray args) {
        if (!"sqlite".equals(module)) return false;
        boolean batch = "batch".equals(method);
        boolean info = "info".equals(method);
        if (!batch && !info && !"execute".equals(method)) return false;
        if (closed) return true;
        try {
            worker.execute(() -> {
                if (closed) return;
                try {
                    if (info) {
                        SQLiteDatabase db = openDb();
                        boolean walMode = walEnabled || db.isWriteAheadLoggingEnabled();
                        JSONObject payload = new JSONObject()
                            .put("path", file.getAbsolutePath())
                            .put("size_bytes", file.isFile() ? file.length() : 0L)
                            .put("wal_mode", walMode);
                        engine.reply(token, true, 200, payload.toString());
                        return;
                    }
                    if (batch && (args.length() != 1 || args.optJSONArray(0) == null || args.getJSONArray(0).length() == 0)) {
                        throw new IllegalArgumentException();
                    }
                    SQLiteDatabase db = openDb();
                    String result = batch ? transaction(db, args.getJSONArray(0)) : execute(db, args).toString();
                    engine.reply(token, true, 200, result);
                } catch (SQLiteConstraintException e) {
                    engine.reply(token, false, 409, "Constraint failed");
                } catch (IllegalArgumentException | JSONException e) {
                    engine.reply(token, false, 400, "Invalid statement, arguments or result");
                } catch (SQLiteException e) {
                    if (e.getClass() == SQLiteException.class)
                        engine.reply(token, false, 400, "Invalid statement, arguments or result");
                    else engine.reply(token, false, 500, "Database unavailable");
                } catch (IOException | RuntimeException e) {
                    engine.reply(token, false, 500, "Database unavailable");
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
        return true;
    }

    long backupTo(File dst) throws IOException {
        if (closed) throw new IOException("Database closed");
        try {
            return worker.submit(() -> {
                if (closed) throw new IOException("Database closed");
                if (!file.isFile()) throw new FileNotFoundException("SQLite DB not initialized yet");
                SQLiteDatabase db = openDb();
                checkpointWal(db);
                return copyAtomic(file, dst);
            }).get();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("Backup interrupted", e);
        } catch (ExecutionException e) {
            Throwable cause = e.getCause();
            if (cause instanceof IOException) throw (IOException) cause;
            if (cause instanceof RuntimeException) throw (RuntimeException) cause;
            throw new IOException("Backup failed", cause);
        } catch (RejectedExecutionException e) {
            throw new IOException("Database closed", e);
        }
    }

    static void checkpointWal(SQLiteDatabase db) {
        for (int attempt = 0; attempt < 2; attempt++) {
            int busy = 0;
            try (Cursor cursor = db.rawQuery("PRAGMA wal_checkpoint(TRUNCATE)", null)) {
                if (cursor.moveToFirst() && cursor.getColumnCount() > 0) {
                    busy = cursor.getInt(0);
                }
            }
            if (busy == 0) return;
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    static long copyAtomic(File src, File dst) throws IOException {
        File parent = dst.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            throw new IOException("Cannot create backup directory");
        }
        File tmp = new File(parent, "." + dst.getName() + ".part");
        boolean moved = false;
        try {
            try (FileInputStream in = new FileInputStream(src);
                 FileOutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
                out.flush();
                out.getFD().sync();
            }
            if (dst.exists() && !dst.delete()) {
                throw new IOException("Failed replacing previous backup");
            }
            if (!tmp.renameTo(dst)) {
                throw new IOException("Failed finalizing SQLite backup");
            }
            moved = true;
            // Remove any stale sidecar files next to the backup so it is strictly self-contained
            new File(dst.getAbsolutePath() + "-wal").delete();
            new File(dst.getAbsolutePath() + "-shm").delete();
            return dst.length();
        } finally {
            if (!moved && tmp.exists()) tmp.delete();
        }
    }

    private static String validate(String sql, int count) {
        int first = 0;
        while (first < sql.length() && Character.isLetter(sql.charAt(first))) first++;
        String verb = sql.substring(0, first).toUpperCase(Locale.ROOT);
        if (!verb.matches("SELECT|INSERT|REPLACE|DELETE|UPDATE|CREATE|DROP|ALTER|PRAGMA"))
            throw new IllegalArgumentException();
        char quote = 0;
        int parameters = 0;
        for (int i = 0; i < sql.length(); i++) {
            char c = sql.charAt(i);
            char next = i + 1 < sql.length() ? sql.charAt(i + 1) : 0;
            if (quote != 0) {
                if (c == quote && next == quote && quote != ']') i++;
                else if (c == quote) quote = 0;
            } else if (c == '\'' || c == '"' || c == '`' || c == '[') {
                quote = c == '[' ? ']' : c;
            } else if (c == '?') {
                if (Character.isDigit(next)) throw new IllegalArgumentException();
                parameters++;
            } else if ((c == ';' && next != 0) || (c == '-' && next == '-') ||
                       (c == '/' && next == '*') || c == ':' || c == '$' || c == '@') {
                throw new IllegalArgumentException();
            }
        }
        if (quote != 0 || parameters != count) throw new IllegalArgumentException();
        return verb;
    }

    private static Object[] arguments(JSONArray args) throws JSONException {
        Object[] values = new Object[args.length()];
        for (int i = 0; i < values.length; i++) {
            Object value = args.get(i);
            if (value == JSONObject.NULL) value = null;
            else if (value instanceof Boolean) value = ((Boolean) value) ? 1L : 0L;
            else if (value instanceof JSONObject) {
                JSONObject blob = (JSONObject) value;
                if (blob.length() != 1 || !(blob.opt("base64") instanceof String)) throw new IllegalArgumentException();
                String encoded = blob.getString("base64");
                value = Base64.decode(encoded, Base64.NO_WRAP);
                if (!encoded.equals(Base64.encodeToString((byte[]) value, Base64.NO_WRAP)))
                    throw new IllegalArgumentException();
            } else if (!(value instanceof String || value instanceof Integer || value instanceof Long ||
                         (value instanceof Double && Double.isFinite((Double) value)))) {
                throw new IllegalArgumentException();
            }
            values[i] = value;
        }
        return values;
    }

    private static void bind(SQLiteProgram statement, Object[] values) {
        for (int i = 0; i < values.length; i++) {
            Object value = values[i];
            if (value == null) statement.bindNull(i + 1);
            else if (value instanceof byte[]) statement.bindBlob(i + 1, (byte[]) value);
            else if (value instanceof String) statement.bindString(i + 1, (String) value);
            else if (value instanceof Double) statement.bindDouble(i + 1, (Double) value);
            else statement.bindLong(i + 1, ((Number) value).longValue());
        }
    }

    private static Object column(Cursor cursor, int index) throws JSONException {
        switch (cursor.getType(index)) {
            case Cursor.FIELD_TYPE_INTEGER: return cursor.getLong(index);
            case Cursor.FIELD_TYPE_FLOAT: return cursor.getDouble(index);
            case Cursor.FIELD_TYPE_STRING: return cursor.getString(index);
            case Cursor.FIELD_TYPE_BLOB:
                return new JSONObject().put("base64", Base64.encodeToString(cursor.getBlob(index), Base64.NO_WRAP));
            default: return JSONObject.NULL;
        }
    }

    private static String transaction(SQLiteDatabase db, JSONArray commands) throws JSONException {
        JSONArray results = new JSONArray();
        db.beginTransactionNonExclusive();
        Throwable failure = null;
        try {
            for (int i = 0; i < commands.length(); i++)
                results.put(execute(db, commands.getJSONArray(i)));
            String body = results.toString();
            if (body == null) throw new IllegalArgumentException();
            db.setTransactionSuccessful();
            return body;
        } catch (Throwable error) {
            failure = error;
            throw error;
        } finally {
            try { db.endTransaction(); }
            catch (RuntimeException cleanup) {
                if (failure == null) throw cleanup;
                failure.addSuppressed(cleanup);
            }
        }
    }

    private static JSONObject execute(SQLiteDatabase db, JSONArray args) throws JSONException {
        if (args.length() != 2 || !(args.opt(0) instanceof String) || args.optJSONArray(1) == null)
            throw new IllegalArgumentException();
        String source = args.getString(0);
        if (source.indexOf(0) >= 0) throw new IllegalArgumentException();
        String sql = source.trim();
        Object[] values = arguments(args.getJSONArray(1));
        String verb = validate(sql, values.length);
        JSONArray columns = new JSONArray();
        JSONArray rows = new JSONArray();
        int changes = 0;
        if (verb.equals("SELECT") || verb.equals("PRAGMA")) {
            try (Cursor cursor = db.rawQueryWithFactory((database, driver, table, program) -> {
                bind(program, values);
                return new SQLiteCursor(driver, table, program);
            }, sql, null, null)) {
                for (String name : cursor.getColumnNames()) columns.put(name);
                while (cursor.moveToNext()) {
                    JSONArray row = new JSONArray();
                    for (int i = 0; i < columns.length(); i++) row.put(column(cursor, i));
                    rows.put(row);
                }
            }
        } else {
            try (SQLiteStatement statement = db.compileStatement(sql)) {
                bind(statement, values);
                if (verb.matches("CREATE|DROP|ALTER")) statement.execute();
                else changes = statement.executeUpdateDelete();
            }
        }
        return new JSONObject().put("columns", columns).put("rows", rows).put("changes", changes);
    }

    @Override public void close() {
        closed = true;
        try {
            worker.execute(() -> {
                if (connection != null) {
                    try {
                        if (connection.isOpen()) connection.close();
                    } catch (RuntimeException ignored) {
                    } finally {
                        connection = null;
                    }
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
        worker.shutdown();
    }
}
