package com.kbrelay;

import android.accessibilityservice.AccessibilityService;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.wifi.WifiManager;
import android.os.PowerManager;
import android.view.KeyEvent;
import android.view.accessibility.AccessibilityEvent;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Service d'accessibilité : reçoit les touches du clavier (même écran éteint)
 * et les envoie au PC par TCP. Quand le PC n'est pas connecté, les touches
 * restent au téléphone (le clavier fonctionne normalement).
 */
public class KeyRelayService extends AccessibilityService {

    static final String PREFS = "cfg";
    static final int DEFAULT_PORT = 8765;
    private static final int PING_EVERY_MS = 5000;
    private static final int PONG_TIMEOUT_MS = 15000;

    /** État partagé avec l'écran principal (même processus). */
    static volatile boolean running = false;
    static volatile boolean connected = false;
    static volatile String status = "";

    private final LinkedBlockingQueue<String> queue = new LinkedBlockingQueue<>();
    private volatile boolean stop = false;
    private Thread worker;
    private PowerManager.WakeLock wakeLock;
    private WifiManager.WifiLock wifiLock;

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        running = true;
        stop = false;
        status = "Démarrage...";
        acquireLocks();
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(this::loop, "kbrelay-net");
            worker.start();
        }
    }

    @Override
    public boolean onUnbind(Intent intent) {
        shutdown();
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        shutdown();
        super.onDestroy();
    }

    private void shutdown() {
        stop = true;
        running = false;
        connected = false;
        if (worker != null) {
            worker.interrupt();
        }
        releaseLocks();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        // rien : on n'utilise que les événements clavier
    }

    @Override
    public void onInterrupt() {
    }

    @Override
    protected boolean onKeyEvent(KeyEvent event) {
        if (!connected) {
            return false;                      // PC absent : le clavier reste au téléphone
        }
        int code = event.getKeyCode();
        if (isPhoneButton(code)) {
            return false;                      // boutons du téléphone : jamais interceptés
        }
        int action = event.getAction();
        if (action != KeyEvent.ACTION_DOWN && action != KeyEvent.ACTION_UP) {
            return false;
        }
        queue.offer((action == KeyEvent.ACTION_DOWN ? "D " : "U ")
                + code + " " + event.getScanCode() + "\n");
        return true;                           // consommée : le téléphone ne la traite pas
    }

    private static boolean isPhoneButton(int code) {
        switch (code) {
            case KeyEvent.KEYCODE_HOME:
            case KeyEvent.KEYCODE_BACK:
            case KeyEvent.KEYCODE_APP_SWITCH:
            case KeyEvent.KEYCODE_POWER:
            case KeyEvent.KEYCODE_VOLUME_UP:
            case KeyEvent.KEYCODE_VOLUME_DOWN:
            case KeyEvent.KEYCODE_VOLUME_MUTE:
            case KeyEvent.KEYCODE_CAMERA:
            case KeyEvent.KEYCODE_CALL:
            case KeyEvent.KEYCODE_ENDCALL:
            case KeyEvent.KEYCODE_HEADSETHOOK:
                return true;
            default:
                return false;
        }
    }

    // ----------------------------------------------------------------------
    // Réseau
    // ----------------------------------------------------------------------

    private static String configKey(SharedPreferences p) {
        return p.getBoolean("enabled", true) + "|" + p.getString("host", "").trim()
                + "|" + p.getString("port", "") + "|" + p.getString("pin", "").trim();
    }

    private void loop() {
        while (!stop) {
            SharedPreferences p = getSharedPreferences(PREFS, MODE_PRIVATE);
            String key = configKey(p);
            String host = p.getString("host", "").trim();
            String pin = p.getString("pin", "").trim();
            int port = parsePort(p.getString("port", ""));

            if (!p.getBoolean("enabled", true)) {
                status = "Relais désactivé";
                sleep(1000);
                continue;
            }
            if (host.isEmpty() || pin.isEmpty()) {
                status = "Renseigne l'IP du PC et le code dans l'app";
                sleep(1000);
                continue;
            }

            Socket socket = null;
            try {
                status = "Connexion à " + host + ":" + port + "...";
                socket = new Socket();
                socket.connect(new InetSocketAddress(host, port), 5000);
                socket.setTcpNoDelay(true);
                socket.setKeepAlive(true);
                socket.setSoTimeout(5000);
                OutputStream out = socket.getOutputStream();
                final BufferedReader in = new BufferedReader(
                        new InputStreamReader(socket.getInputStream(), "UTF-8"));

                out.write(("AUTH " + pin + "\n").getBytes("UTF-8"));
                out.flush();
                String reply = in.readLine();
                if (!"OK".equals(reply)) {
                    if ("NO".equals(reply)) {
                        status = "Code refusé par le PC (vérifie le code affiché sur le PC)";
                    } else if ("BUSY".equals(reply)) {
                        status = "PC déjà utilisé par un autre téléphone";
                    } else {
                        status = "Réponse inattendue du PC";
                    }
                    closeQuietly(socket);
                    sleep(3000);
                    continue;
                }

                socket.setSoTimeout(0);
                final AtomicLong lastPong = new AtomicLong(System.currentTimeMillis());
                Thread reader = new Thread(() -> {
                    try {
                        while (in.readLine() != null) {
                            lastPong.set(System.currentTimeMillis());
                        }
                    } catch (IOException ignored) {
                        // connexion fermée
                    }
                }, "kbrelay-read");
                reader.setDaemon(true);
                reader.start();

                queue.clear();
                connected = true;
                status = "Connecté au PC";
                long lastPing = System.currentTimeMillis();

                while (!stop && key.equals(configKey(p))) {
                    if (!reader.isAlive()) {
                        throw new IOException("connexion fermée par le PC");
                    }
                    String line = queue.poll(500, TimeUnit.MILLISECONDS);
                    long now = System.currentTimeMillis();
                    if (line != null) {
                        out.write(line.getBytes("UTF-8"));
                    }
                    if (now - lastPing >= PING_EVERY_MS) {
                        out.write("P\n".getBytes("UTF-8"));
                        lastPing = now;
                    }
                    out.flush();
                    if (now - lastPong.get() > PONG_TIMEOUT_MS) {
                        throw new IOException("le PC ne répond plus");
                    }
                }
            } catch (InterruptedException e) {
                if (stop) {
                    break;
                }
            } catch (IOException e) {
                status = "Déconnecté : " + e.getMessage();
            } finally {
                connected = false;
                closeQuietly(socket);
            }
            sleep(2000);
        }
        connected = false;
    }

    private static int parsePort(String s) {
        try {
            int port = Integer.parseInt(s.trim());
            return (port > 0 && port < 65536) ? port : DEFAULT_PORT;
        } catch (NumberFormatException e) {
            return DEFAULT_PORT;
        }
    }

    private static void closeQuietly(Socket s) {
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
    }

    private void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            // arrêt demandé : la boucle vérifie `stop`
        }
    }

    // ----------------------------------------------------------------------
    // Garder le CPU et le Wi-Fi actifs écran éteint
    // ----------------------------------------------------------------------

    @SuppressWarnings("deprecation")
    private void acquireLocks() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (wakeLock == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "kbrelay:net");
                wakeLock.setReferenceCounted(false);
            }
            if (!wakeLock.isHeld()) {
                wakeLock.acquire();
            }
        } catch (Exception ignored) {
        }
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
            if (wifiLock == null) {
                wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "kbrelay:wifi");
                wifiLock.setReferenceCounted(false);
            }
            if (!wifiLock.isHeld()) {
                wifiLock.acquire();
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseLocks() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
        } catch (Exception ignored) {
        }
        try {
            if (wifiLock != null && wifiLock.isHeld()) {
                wifiLock.release();
            }
        } catch (Exception ignored) {
        }
    }
}
