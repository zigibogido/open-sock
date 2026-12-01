package com.blerelay.app;

import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Bundle;
import java.io.File;
import java.io.FileWriter;
import java.util.UUID;

public class MainActivity extends Activity {
    private BluetoothGatt gatt;
    private File logFile;
    private BluetoothLeScanner scanner;

    private final ScanCallback scanCallback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            log("SCAN_HIT addr=" + result.getDevice().getAddress()
                    + " rssi=" + result.getRssi() + " connectable=" + result.isConnectable()
                    + " raw=" + (result.getScanRecord() == null ? "" : bytesToHex(result.getScanRecord().getBytes())));
        }
        @Override
        public void onScanFailed(int errorCode) {
            log("SCAN_FAILED code=" + errorCode);
        }
    };

    private void log(String s) {
        try {
            FileWriter fw = new FileWriter(logFile, true);
            fw.write(System.currentTimeMillis() + " " + s + "\n");
            fw.close();
        } catch (Exception e) { }
    }

    private static String bytesToHex(byte[] b) {
        if (b == null) return "null";
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    private static byte[] hexToBytes(String s) {
        int len = s.length();
        byte[] data = new byte[len / 2];
        for (int i = 0; i < len; i += 2) {
            data[i / 2] = (byte) ((Character.digit(s.charAt(i), 16) << 4) + Character.digit(s.charAt(i + 1), 16));
        }
        return data;
    }

    private BluetoothGattCharacteristic findChar(String uuid) {
        if (gatt == null) return null;
        for (BluetoothGattService svc : gatt.getServices()) {
            for (BluetoothGattCharacteristic ch : svc.getCharacteristics()) {
                if (ch.getUuid().toString().equalsIgnoreCase(uuid)) return ch;
            }
        }
        return null;
    }

    private final BluetoothGattCallback callback = new BluetoothGattCallback() {
        @Override
        public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            log("CONN_STATE status=" + status + " newState=" + newState);
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                g.discoverServices();
            }
        }

        @Override
        public void onServicesDiscovered(BluetoothGatt g, int status) {
            log("SERVICES_DISCOVERED status=" + status);
            for (BluetoothGattService svc : g.getServices()) {
                for (BluetoothGattCharacteristic ch : svc.getCharacteristics()) {
                    log("CHAR svc=" + svc.getUuid() + " char=" + ch.getUuid()
                            + " props=" + ch.getProperties() + " instanceId=" + ch.getInstanceId());
                }
            }
        }

        @Override
        public void onCharacteristicWrite(BluetoothGatt g, BluetoothGattCharacteristic ch, int status) {
            log("WRITE_DONE char=" + ch.getUuid() + " status=" + status);
        }

        @Override
        public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch) {
            log("NOTIFY char=" + ch.getUuid() + " value=" + bytesToHex(ch.getValue()));
        }

        @Override
        public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor d, int status) {
            log("DESC_WRITE_DONE status=" + status);
        }

        @Override
        public void onMtuChanged(BluetoothGatt g, int mtu, int status) {
            log("MTU_CHANGED mtu=" + mtu + " status=" + status);
        }
    };

    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            String op = intent.getStringExtra("op");
            log("CMD op=" + op);
            try {
                if ("connect".equals(op)) {
                    String addr = intent.getStringExtra("addr");
                    boolean auto = intent.getBooleanExtra("auto", false);
                    BluetoothManager bm = (BluetoothManager) getSystemService(BLUETOOTH_SERVICE);
                    BluetoothDevice dev = bm.getAdapter().getRemoteDevice(addr);
                    gatt = dev.connectGatt(MainActivity.this, auto, callback, BluetoothDevice.TRANSPORT_LE);
                } else if ("scan".equals(op)) {
                    BluetoothManager bm = (BluetoothManager) getSystemService(BLUETOOTH_SERVICE);
                    scanner = bm.getAdapter().getBluetoothLeScanner();
                    scanner.startScan(scanCallback);
                    log("SCAN_STARTED");
                } else if ("stopscan".equals(op)) {
                    if (scanner != null) scanner.stopScan(scanCallback);
                    log("SCAN_STOPPED");
                } else if ("enable_notify".equals(op)) {
                    String uuid = intent.getStringExtra("uuid");
                    BluetoothGattCharacteristic ch = findChar(uuid);
                    if (ch == null) { log("ERROR char not found " + uuid); return; }
                    gatt.setCharacteristicNotification(ch, true);
                    BluetoothGattDescriptor desc = ch.getDescriptor(
                            UUID.fromString("00002902-0000-1000-8000-00805f9b34fb"));
                    if (desc == null) { log("ERROR no CCCD on " + uuid); return; }
                    desc.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                    gatt.writeDescriptor(desc);
                } else if ("write".equals(op)) {
                    String uuid = intent.getStringExtra("uuid");
                    String hex = intent.getStringExtra("hex");
                    boolean noResponse = intent.getBooleanExtra("noresponse", false);
                    BluetoothGattCharacteristic ch = findChar(uuid);
                    if (ch == null) { log("ERROR char not found " + uuid); return; }
                    ch.setWriteType(noResponse
                            ? BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
                            : BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT);
                    ch.setValue(hexToBytes(hex));
                    boolean ok = gatt.writeCharacteristic(ch);
                    log("WRITE_ISSUED ok=" + ok);
                } else if ("disconnect".equals(op)) {
                    if (gatt != null) gatt.disconnect();
                } else {
                    log("ERROR unknown op " + op);
                }
            } catch (Exception e) {
                log("ERROR " + e);
            }
        }
    };

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        logFile = new File(getFilesDir(), "blerelay.log");
        IntentFilter filter = new IntentFilter("com.blerelay.app.CMD");
        registerReceiver(receiver, filter, Context.RECEIVER_EXPORTED);
        log("READY");
    }
}
