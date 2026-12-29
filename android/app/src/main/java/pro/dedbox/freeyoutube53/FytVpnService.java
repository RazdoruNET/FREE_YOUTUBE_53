package pro.dedbox.freeyoutube53;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.net.VpnService;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.util.Log;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.File;
import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Set;

public class FytVpnService extends VpnService {
    static final String TAG = "FytVpn";
    static final String ACTION_START = "pro.dedbox.freeyoutube53.START";
    static final String ACTION_STOP = "pro.dedbox.freeyoutube53.STOP";
    private static final String CHANNEL_ID = "fyt-vpn";
    private static final int NOTIF_ID = 53;

    static volatile boolean isRunning = false;

    private ParcelFileDescriptor tun;
    private Process core;
    private LocalServerSocket serverSocket;
    private Thread acceptThread;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;
        if (ACTION_STOP.equals(action)) {
            stopEverything();
            stopSelf();
            return START_NOT_STICKY;
        }
        startVpn();
        return START_NOT_STICKY;
    }

    private void startVpn() {
        if (isRunning) {
            return;
        }

        Set<String> apps = Prefs.apps(this);
        if (apps.isEmpty()) {
            Log.w(TAG, "не выбрано ни одного приложения");
            stopSelf();
            return;
        }

        try {
            startForeground(NOTIF_ID, buildNotification());
        } catch (Exception e) {
            Log.e(TAG, "startForeground", e);
        }

        try {
            File configFile = new File(getFilesDir(), "fyt-config.json");
            JSONObject cfg = new JSONObject();
            cfg.put("relay", Prefs.relay(this));
            cfg.put("relay_auth", Prefs.auth(this));
            cfg.put("youtube_mode", Prefs.youtubeRelay(this) ? "relay" : "local");
            cfg.put("data_dir", getFilesDir().getAbsolutePath());
            try (FileOutputStream out = new FileOutputStream(configFile)) {
                out.write(cfg.toString().getBytes(StandardCharsets.UTF_8));
            }

            Builder builder = new Builder();
            builder.setSession("Free YouTube 53");
            builder.addAddress("10.111.222.2", 24);
            builder.addAddress("fd00:111:222::2", 64);
            builder.addRoute("0.0.0.0", 0);
            builder.addRoute("::", 0);
            builder.addDnsServer("10.111.222.1");
            builder.setMtu(1500);
            builder.setBlocking(false);

            boolean any = false;
            for (String pkg : apps) {
                try {
                    builder.addAllowedApplication(pkg);
                    any = true;
                } catch (PackageManager.NameNotFoundException e) {
                    Log.w(TAG, "приложение не найдено: " + pkg);
                }
            }
            if (!any) {
                Log.w(TAG, "ни одно из выбранных приложений не установлено");
                stopEverything();
                stopSelf();
                return;
            }

            tun = builder.establish();
            if (tun == null) {
                Log.e(TAG, "VpnService.Builder.establish() вернул null (нет разрешения?)");
                stopEverything();
                stopSelf();
                return;
            }

            // Java LocalSocket в abstract-пространстве кладёт имя в sun_path как есть,
            // а Go-овский "@name" означает имя без '@' после ведущего NUL.
            String socketName = "fyt-" + android.os.Process.myPid();
            serverSocket = new LocalServerSocket(socketName);

            File binary = new File(getApplicationInfo().nativeLibraryDir, "libfytcore.so");
            if (!binary.exists()) {
                Log.e(TAG, "нет ядра: " + binary);
                stopEverything();
                stopSelf();
                return;
            }
            ProcessBuilder pb = new ProcessBuilder(
                    binary.getAbsolutePath(),
                    "--config", configFile.getAbsolutePath(),
                    "--tun-socket", "@" + socketName);
            pb.redirectErrorStream(true);
            core = pb.start();

            final ParcelFileDescriptor tunFd = tun;
            acceptThread = new Thread(() -> {
                try (LocalSocket sock = serverSocket.accept()) {
                    sock.setFileDescriptorsForSend(new FileDescriptor[]{tunFd.getFileDescriptor()});
                    sock.getOutputStream().write(1);
                    sock.getOutputStream().flush();
                    Thread.sleep(300);
                    Log.i(TAG, "tun fd передан ядру");
                } catch (Exception e) {
                    Log.e(TAG, "передача tun fd", e);
                }
            }, "fyt-fd");
            acceptThread.start();

            Thread logThread = new Thread(() -> {
                File logFile = new File(getFilesDir(), "fyt-core.log");
                try (BufferedReader br = new BufferedReader(
                        new InputStreamReader(core.getInputStream(), StandardCharsets.UTF_8));
                     BufferedWriter bw = new BufferedWriter(new OutputStreamWriter(
                             new FileOutputStream(logFile, false), StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = br.readLine()) != null) {
                        Log.i(TAG + "Core", line);
                        bw.write(line);
                        bw.newLine();
                        bw.flush();
                    }
                } catch (Exception e) {
                    Log.e(TAG, "чтение логов ядра", e);
                }
                int code = -1;
                try {
                    code = core.waitFor();
                } catch (Exception ignored) {
                }
                Log.i(TAG, "ядро завершилось, код=" + code);
                new Handler(Looper.getMainLooper()).post(() -> {
                    if (isRunning) {
                        stopEverything();
                        stopSelf();
                    }
                });
            }, "fyt-log");
            logThread.setDaemon(true);
            logThread.start();

            isRunning = true;
            Log.i(TAG, "VPN запущен, приложений: " + apps.size());
        } catch (Exception e) {
            Log.e(TAG, "запуск VPN", e);
            stopEverything();
            stopSelf();
        }
    }

    private Notification buildNotification() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm != null) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID, "Free YouTube 53", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Работа VPN-прокси");
            nm.createNotificationChannel(ch);
        }

        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPi = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Intent stop = new Intent(this, FytVpnService.class).setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 1, stop,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setContentTitle("Free YouTube 53")
                .setContentText("VPN активен: выбранные приложения идут через прокси")
                .setSmallIcon(android.R.drawable.ic_lock_lock)
                .setOngoing(true)
                .setContentIntent(openPi)
                .addAction(new Notification.Action.Builder(
                        null, "Остановить", stopPi).build());
        return b.build();
    }

    private void stopEverything() {
        isRunning = false;
        if (core != null) {
            try {
                core.destroy();
            } catch (Exception ignored) {
            }
            core = null;
        }
        if (serverSocket != null) {
            try {
                serverSocket.close();
            } catch (Exception ignored) {
            }
            serverSocket = null;
        }
        if (tun != null) {
            try {
                tun.close();
            } catch (Exception ignored) {
            }
            tun = null;
        }
        try {
            stopForeground(true);
        } catch (Exception ignored) {
        }
    }

    @Override
    public void onRevoke() {
        Log.i(TAG, "VPN отозван системой");
        stopEverything();
        stopSelf();
        super.onRevoke();
    }

    @Override
    public void onDestroy() {
        stopEverything();
        super.onDestroy();
    }
}
