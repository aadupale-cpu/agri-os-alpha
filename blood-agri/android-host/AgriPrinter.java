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
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import org.json.JSONArray;
import org.json.JSONObject;

final class AgriPrinter implements AutoCloseable {
    private static final int DEFAULT_ZPL_PORT = 9100;
    private static final int SOCKET_TIMEOUT_MS = 5000;
    private static final UUID SPP_UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");

    private final Context context;
    private final Engine engine;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean closed;

    AgriPrinter(Context context, Engine engine) {
        this.context = context.getApplicationContext();
        this.engine = engine;
    }

    private void reply(int token, boolean ok, int code, String body) {
        if (token == 0 || closed) return;
        main.post(() -> {
            if (!closed) engine.reply(token, ok, code, body == null ? "" : body);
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

    private static boolean isValidZpl(String zpl) {
        if (zpl == null) return false;
        String trimmed = zpl.trim();
        return trimmed.length() >= 6 && trimmed.startsWith("^XA") && trimmed.endsWith("^XZ");
    }

    boolean call(int token, String module, String method, JSONArray args) {
        if (!"printer".equals(module)) return false;
        if (closed) return true;
        try {
            worker.execute(() -> {
                if (closed) return;
                try {
                    switch (method) {
                        case "zpl_tcp":
                            printTcp(token, args);
                            break;
                        case "zpl_bt":
                            printBluetooth(token, args);
                            break;
                        case "bt_list":
                            listBluetoothDevices(token);
                            break;
                        default:
                            reply(token, false, 404, "Unknown printer method");
                    }
                } catch (SecurityException e) {
                    reply(token, false, 403, "Bluetooth permission denied: " + e.getMessage());
                } catch (Throwable e) {
                    String msg = e.getMessage();
                    reply(token, false, 500, "Printer error: " +
                        (msg != null && !msg.isEmpty() ? msg : e.getClass().getSimpleName()));
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
        return true;
    }

    private void printTcp(int token, JSONArray args) throws IOException {
        String host = args.optString(0, "").trim();
        int port = args.optInt(1, DEFAULT_ZPL_PORT);
        String zpl = args.optString(2, "");
        if (port <= 0) port = DEFAULT_ZPL_PORT;
        if (host.isEmpty() || port > 65535) {
            reply(token, false, 400, "Invalid Zebra printer host or port");
            return;
        }
        if (!isValidZpl(zpl)) {
            reply(token, false, 400, "Invalid ZPL payload (must start with ^XA and end with ^XZ)");
            return;
        }
        byte[] payload = zpl.getBytes(StandardCharsets.UTF_8);
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress(host, port), SOCKET_TIMEOUT_MS);
            socket.setSoTimeout(SOCKET_TIMEOUT_MS);
            OutputStream out = socket.getOutputStream();
            out.write(payload);
            out.flush();
        }
        reply(token, true, 200, "Printed " + payload.length + " ZPL bytes to " + host + ":" + port);
    }

    private void printBluetooth(int token, JSONArray args) throws IOException {
        String target = args.optString(0, "").trim();
        String zpl = args.optString(1, "");
        if (target.isEmpty()) {
            reply(token, false, 400, "Bluetooth printer MAC or name required");
            return;
        }
        if (!isValidZpl(zpl)) {
            reply(token, false, 400, "Invalid ZPL payload (must start with ^XA and end with ^XZ)");
            return;
        }
        if (!hasBluetoothConnectPermission()) {
            reply(token, false, 403, "Missing BLUETOOTH_CONNECT permission");
            return;
        }
        BluetoothAdapter adapter = bluetoothAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            reply(token, false, 503, "Bluetooth adapter unavailable or disabled");
            return;
        }

        BluetoothDevice device = resolveBluetoothDevice(adapter, target);
        if (device == null) {
            reply(token, false, 404, "Paired Bluetooth printer not found: " + target);
            return;
        }

        byte[] payload = zpl.getBytes(StandardCharsets.UTF_8);
        try (BluetoothSocket socket = device.createRfcommSocketToServiceRecord(SPP_UUID)) {
            socket.connect();
            OutputStream out = socket.getOutputStream();
            out.write(payload);
            out.flush();
        }
        reply(token, true, 200, "Printed " + payload.length + " ZPL bytes via Bluetooth to " + device.getAddress());
    }

    private BluetoothDevice resolveBluetoothDevice(BluetoothAdapter adapter, String target) {
        String upper = target.toUpperCase(java.util.Locale.ROOT);
        if (BluetoothAdapter.checkBluetoothAddress(upper)) {
            return adapter.getRemoteDevice(upper);
        }
        Set<BluetoothDevice> bonded = adapter.getBondedDevices();
        if (bonded != null) {
            for (BluetoothDevice d : bonded) {
                String name = d.getName();
                if (name != null && name.equalsIgnoreCase(target)) {
                    return d;
                }
            }
        }
        return null;
    }

    private void listBluetoothDevices(int token) throws Exception {
        if (!hasBluetoothConnectPermission()) {
            reply(token, false, 403, "Missing BLUETOOTH_CONNECT permission");
            return;
        }
        BluetoothAdapter adapter = bluetoothAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            reply(token, false, 503, "Bluetooth adapter unavailable or disabled");
            return;
        }
        JSONArray list = new JSONArray();
        Set<BluetoothDevice> bonded = adapter.getBondedDevices();
        if (bonded != null) {
            for (BluetoothDevice d : bonded) {
                JSONObject item = new JSONObject();
                item.put("name", d.getName() == null ? "" : d.getName());
                item.put("address", d.getAddress() == null ? "" : d.getAddress());
                list.put(item);
            }
        }
        reply(token, true, 200, list.toString());
    }

    @Override public void close() {
        closed = true;
        worker.shutdownNow();
    }
}
