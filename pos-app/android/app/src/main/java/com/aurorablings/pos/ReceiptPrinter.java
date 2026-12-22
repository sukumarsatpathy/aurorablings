package com.aurorablings.pos;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.Set;
import java.util.UUID;

/**
 * Prints the counter receipt straight to a thermal printer, with no dialog.
 *
 * The web counter builds the receipt as ESC/POS bytes (lib/receipt/escpos.ts)
 * and hands them over through window.AuroraPos. Two kinds of printer:
 *
 *  - "bt:<MAC>"          a Bluetooth printer already paired in Android settings
 *                        (classic Bluetooth, serial port profile — what 80 mm
 *                        Bluetooth receipt printers speak);
 *  - "tcp:<host>:<port>" a Wi-Fi / LAN printer (raw port, usually 9100).
 *
 * Each print opens the connection, writes, waits for the printer to take the
 * data and closes — nothing is held open between sales, so a printer that was
 * switched off and on again just works on the next receipt.
 */
final class ReceiptPrinter {

    /** Serial Port Profile — the channel Bluetooth receipt printers listen on. */
    private static final UUID SPP = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    static final int PERMISSION_REQUEST = 4711;

    private final Activity activity;

    ReceiptPrinter(Activity activity) {
        this.activity = activity;
    }

    private BluetoothAdapter adapter() {
        BluetoothManager manager = (BluetoothManager) activity.getSystemService(Context.BLUETOOTH_SERVICE);
        return manager == null ? null : manager.getAdapter();
    }

    private boolean hasBluetoothPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true;
        return ContextCompat.checkSelfPermission(activity, Manifest.permission.BLUETOOTH_CONNECT)
                == PackageManager.PERMISSION_GRANTED;
    }

    /**
     * Paired Bluetooth devices, for the printer picker.
     * {"state": "ok"|"permission"|"off"|"none", "devices": [{"name", "address"}]}
     * "permission": Android 12+ asked the user for "Nearby devices" just now —
     * the page tries again once they answer.
     */
    @SuppressLint("MissingPermission")
    String pairedPrinters() {
        JSONObject out = new JSONObject();
        JSONArray devices = new JSONArray();
        try {
            BluetoothAdapter adapter = adapter();
            if (adapter == null) {
                out.put("state", "none");
            } else if (!hasBluetoothPermission()) {
                activity.runOnUiThread(() -> ActivityCompat.requestPermissions(
                        activity, new String[]{Manifest.permission.BLUETOOTH_CONNECT}, PERMISSION_REQUEST));
                out.put("state", "permission");
            } else if (!adapter.isEnabled()) {
                out.put("state", "off");
            } else {
                Set<BluetoothDevice> bonded = adapter.getBondedDevices();
                if (bonded != null) {
                    for (BluetoothDevice d : bonded) {
                        JSONObject item = new JSONObject();
                        String name = d.getName();
                        item.put("name", name == null || name.isEmpty() ? d.getAddress() : name);
                        item.put("address", d.getAddress());
                        devices.put(item);
                    }
                }
                out.put("state", "ok");
            }
            out.put("devices", devices);
        } catch (JSONException | SecurityException e) {
            return "{\"state\":\"permission\",\"devices\":[]}";
        }
        return out.toString();
    }

    /** Send the bytes; throws with a message fit to show the cashier. */
    void print(String target, byte[] data) throws Exception {
        if (target == null || target.isEmpty()) throw new Exception("Choose the receipt printer first.");
        if (target.startsWith("bt:")) {
            printBluetooth(target.substring(3), data);
        } else if (target.startsWith("tcp:")) {
            printNetwork(target.substring(4), data);
        } else {
            throw new Exception("Unknown printer setting — choose the printer again.");
        }
    }

    @SuppressLint("MissingPermission")
    private void printBluetooth(String address, byte[] data) throws Exception {
        if (!hasBluetoothPermission()) throw new Exception("Allow \"Nearby devices\" for Aurora POS in Android settings.");
        BluetoothAdapter adapter = adapter();
        if (adapter == null) throw new Exception("This device has no Bluetooth.");
        if (!adapter.isEnabled()) throw new Exception("Bluetooth is off — turn it on and print again.");
        BluetoothDevice device;
        try {
            device = adapter.getRemoteDevice(address);
        } catch (IllegalArgumentException e) {
            throw new Exception("The saved printer address is not valid — choose the printer again.");
        }
        // A running device search slows or breaks the connection, so stop it.
        // On Android 12+ that needs the separate "scan" permission, which a
        // paired printer doesn't need — without it, just carry on.
        try {
            adapter.cancelDiscovery();
        } catch (SecurityException ignored) {
            // no BLUETOOTH_SCAN: nothing to cancel that we started
        }

        BluetoothSocket socket = null;
        try {
            socket = device.createRfcommSocketToServiceRecord(SPP);
            socket.connect();
        } catch (SecurityException denied) {
            closeQuietly(socket);
            throw new Exception("Allow \"Nearby devices\" for Aurora POS in Android settings, then print again.");
        } catch (IOException first) {
            closeQuietly(socket);
            // Many low-cost printers don't publish the SPP record; channel 1 is
            // where they listen.
            try {
                Method m = device.getClass().getMethod("createRfcommSocket", int.class);
                socket = (BluetoothSocket) m.invoke(device, 1);
                socket.connect();
            } catch (Exception second) {
                closeQuietly(socket);
                throw new Exception("Could not reach the printer. Check it is on, has paper, and is paired with this phone.");
            }
        }
        try {
            OutputStream out = socket.getOutputStream();
            writeInChunks(out, data);
            // Closing straight away cuts the end of the receipt off on some
            // printers: give their buffer time to take it.
            Thread.sleep(Math.min(5000, 800 + data.length / 8));
        } finally {
            closeQuietly(socket);
        }
    }

    private void printNetwork(String hostPort, byte[] data) throws Exception {
        String host = hostPort;
        int port = 9100;
        int colon = hostPort.lastIndexOf(':');
        if (colon > 0) {
            host = hostPort.substring(0, colon);
            try {
                port = Integer.parseInt(hostPort.substring(colon + 1));
            } catch (NumberFormatException ignored) {
                port = 9100;
            }
        }
        Socket socket = new Socket();
        try {
            socket.connect(new InetSocketAddress(host, port), 5000);
            socket.setSoTimeout(10000);
            OutputStream out = socket.getOutputStream();
            writeInChunks(out, data);
            Thread.sleep(300);
        } catch (IOException e) {
            throw new Exception("Could not reach the printer at " + host + ":" + port + ". Check it is on and on the same Wi-Fi.");
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
                // already closed
            }
        }
    }

    private static void writeInChunks(OutputStream out, byte[] data) throws IOException, InterruptedException {
        final int chunk = 512;
        for (int i = 0; i < data.length; i += chunk) {
            out.write(data, i, Math.min(chunk, data.length - i));
            out.flush();
            Thread.sleep(15);
        }
    }

    private static void closeQuietly(BluetoothSocket socket) {
        if (socket == null) return;
        try {
            socket.close();
        } catch (IOException ignored) {
            // nothing to do
        }
    }
}
