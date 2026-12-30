package dev.bloodnative.tour;

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ForkJoinPool;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import org.json.JSONArray;
import org.json.JSONObject;

final class AgriRfid implements AutoCloseable {
    private static final long DEBOUNCE_WINDOW_MS = 3000L;
    private static final UUID SPP_UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");

    private final Context context;
    private final Engine engine;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Object lock = new Object();
    private volatile boolean closed;
    private volatile BluetoothSocket activeSocket;
    private volatile Future<?> activeTask;
    private volatile int activeToken;
    private volatile boolean activeCancelled;

    AgriRfid(Context context, Engine engine) {
        this.context = context.getApplicationContext();
        this.engine = engine;
    }

    private void reply(int token, boolean ok, int code, String body, boolean more) {
        if (token == 0 || closed) return;
        main.post(() -> {
            if (!closed) engine.reply(token, ok, code, body == null ? "" : body, more);
        });
    }

    private boolean hasBluetoothConnectPermission() {
        if (Build.VERSION.SDK_INT < 31) return true;
        return context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private BluetoothAdapter bluetoothAdapter() {
        BluetoothManager manager = context.getSystemService(BluetoothManager.class);
        return manager == null ? null : manager.getAdapter();
    }

    static String parseIso11784Tag(String raw) {
        if (raw == null) throw new IllegalArgumentException("ISO 11784 tag is null");
        String trimmed = raw.trim();
        String country;
        String national;
        if (trimmed.length() == 16) {
            char sep = trimmed.charAt(3);
            if (sep != '-' && sep != ' ') {
                throw new IllegalArgumentException("Invalid ISO 11784 separator in '" + trimmed + "'");
            }
            country = trimmed.substring(0, 3);
            national = trimmed.substring(4, 16);
        } else if (trimmed.length() == 15) {
            country = trimmed.substring(0, 3);
            national = trimmed.substring(3, 15);
        } else {
            throw new IllegalArgumentException("ISO 11784 tag must be 15 digits (CCC-NNNNNNNNNNNN)");
        }
        for (int i = 0; i < country.length(); i++) {
            char c = country.charAt(i);
            if (c < '0' || c > '9') throw new IllegalArgumentException("Non-digit in ISO 11784 country code");
        }
        for (int i = 0; i < national.length(); i++) {
            char c = national.charAt(i);
            if (c < '0' || c > '9') throw new IllegalArgumentException("Non-digit in ISO 11784 national ID");
        }
        if ("000".equals(country)) throw new IllegalArgumentException("ISO 11784 country code cannot be 000");
        if ("000000000000".equals(national)) throw new IllegalArgumentException("ISO 11784 national ID cannot be all zeros");
        return country + "-" + national;
    }

    static boolean shouldDebounce(String lastTag, long lastMs, String newTag, long nowMs) {
        if (lastTag == null || lastTag.isEmpty() || !lastTag.equals(newTag)) return false;
        if (nowMs < lastMs) return false;
        return (nowMs - lastMs) < DEBOUNCE_WINDOW_MS;
    }

    void cancel(int token) {
        if (token == 0) return;
        synchronized (lock) {
            if (activeToken == token) {
                disconnectActiveLocked(true);
            }
        }
    }

    private void disconnectActiveLocked(boolean cancelled) {
        activeCancelled = cancelled;
        activeToken = 0;
        Future<?> task = activeTask;
        activeTask = null;
        if (task != null) task.cancel(true);
        BluetoothSocket sock = activeSocket;
        activeSocket = null;
        if (sock != null) {
            ForkJoinPool.commonPool().execute(() -> {
                try {
                    sock.close();
                } catch (IOException ignored) {
                }
            });
        }
    }

    boolean call(int token, String module, String method, JSONArray args) {
        if (!"rfid".equals(module)) return false;
        if (closed) return true;

        switch (method) {
            case "parse": {
                String raw = args.optString(0, "");
                try {
                    String canonical = parseIso11784Tag(raw);
                    reply(token, true, 200, canonical, false);
                } catch (IllegalArgumentException e) {
                    reply(token, false, 400, e.getMessage(), false);
                }
                return true;
            }
            case "disconnect": {
                synchronized (lock) {
                    disconnectActiveLocked(false);
                }
                reply(token, true, 200, "RFID disconnected", false);
                return true;
            }
            case "bt_connect": {
                String mac = args.optString(0, "").trim().toUpperCase(Locale.ROOT);
                synchronized (lock) {
                    disconnectActiveLocked(true);
                    activeToken = token;
                    activeCancelled = false;
                    try {
                        activeTask = worker.submit(() -> streamBluetoothRfid(token, mac));
                    } catch (RejectedExecutionException e) {
                        activeToken = 0;
                    }
                }
                return true;
            }
            default:
                reply(token, false, 404, "Unknown rfid method", false);
                return true;
        }
    }

    private void streamBluetoothRfid(int token, String mac) {
        if (closed) return;
        if (!BluetoothAdapter.checkBluetoothAddress(mac)) {
            reply(token, false, 400, "Invalid Bluetooth RFID reader MAC address: " + mac, false);
            return;
        }
        if (!hasBluetoothConnectPermission()) {
            reply(token, false, 403, "Missing BLUETOOTH_CONNECT permission", false);
            return;
        }
        BluetoothAdapter adapter = bluetoothAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            reply(token, false, 503, "Bluetooth adapter unavailable or disabled", false);
            return;
        }

        BluetoothSocket socket = null;
        try {
            BluetoothDevice device = adapter.getRemoteDevice(mac);
            socket = device.createRfcommSocketToServiceRecord(SPP_UUID);
            synchronized (lock) {
                if (closed || activeCancelled || activeToken != token) {
                    socket.close();
                    return;
                }
                activeSocket = socket;
            }
            socket.connect();

            String lastTag = "";
            long lastMs = 0L;
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while (!closed && !activeCancelled && activeToken == token && (line = reader.readLine()) != null) {
                    String trimmed = line.trim();
                    if (trimmed.isEmpty()) continue;
                    String canonical;
                    try {
                        canonical = parseIso11784Tag(trimmed);
                    } catch (IllegalArgumentException ignored) {
                        continue;
                    }
                    long nowMs = System.currentTimeMillis();
                    if (shouldDebounce(lastTag, lastMs, canonical, nowMs)) {
                        continue;
                    }
                    lastTag = canonical;
                    lastMs = nowMs;
                    JSONObject event = new JSONObject()
                        .put("tag", canonical)
                        .put("raw", trimmed)
                        .put("ts_ms", nowMs);
                    reply(token, true, 200, event.toString(), true);
                }
            }
            if (!closed && !activeCancelled && activeToken == token) {
                reply(token, true, 200, "", false);
            }
        } catch (SecurityException e) {
            if (!closed && !activeCancelled) {
                reply(token, false, 403, "Bluetooth permission denied: " + e.getMessage(), false);
            }
        } catch (Throwable e) {
            if (!closed && !activeCancelled && activeToken == token) {
                String msg = e.getMessage();
                reply(token, false, 500, "RFID stream error: " +
                    (msg != null && !msg.isEmpty() ? msg : e.getClass().getSimpleName()), false);
            }
        } finally {
            synchronized (lock) {
                if (activeSocket == socket) activeSocket = null;
                if (activeToken == token) activeToken = 0;
            }
            if (socket != null) {
                try {
                    socket.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    @Override public void close() {
        closed = true;
        synchronized (lock) {
            disconnectActiveLocked(true);
        }
        worker.shutdownNow();
    }
}
