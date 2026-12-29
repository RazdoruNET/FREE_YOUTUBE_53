package pro.dedbox.freeyoutube53;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.graphics.Typeface;
import android.net.Uri;
import android.net.VpnService;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.Settings;
import android.security.KeyChain;
import android.text.InputType;
import android.util.Log;
import android.util.TypedValue;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

public class MainActivity extends Activity {
    private static final String TAG = "FytVpn";
    private static final int REQ_VPN = 53;

    private static final String[] DEFAULT_APPS = {
            "com.google.android.youtube",
            "com.google.android.apps.youtube.music",
            "com.android.chrome",
            "org.mozilla.firefox",
            "com.microsoft.emmx",
            "com.brave.browser",
            "com.yandex.browser",
            "org.telegram.messenger",
            "org.telegram.messenger.web",
            "org.telegram.plus",
            "tw.nekomimi.nekogram",
            "com.instagram.android",
            "com.facebook.katana",
            "com.facebook.orca",
            "com.zhiliaoapp.musically",
            "com.ss.android.ugc.trill",
            "com.google.android.apps.bard",
            "com.google.android.googlequicksearchbox",
    };

    private static final class AppEntry implements Comparable<AppEntry> {
        final String pkg;
        final String label;

        AppEntry(String pkg, String label) {
            this.pkg = pkg;
            this.label = label;
        }

        @Override
        public int compareTo(AppEntry o) {
            return label.compareToIgnoreCase(o.label);
        }
    }

    private final List<AppEntry> apps = new ArrayList<>();
    private Set<String> selected = new HashSet<>();

    private EditText etRelay;
    private EditText etAuth;
    private CheckBox cbYtRelay;
    private Button btnToggle;
    private Button btnApps;
    private Button btnCert;
    private TextView tvStatus;

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                getResources().getDisplayMetrics());
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        loadApps();
        if (Prefs.hasApps(this)) {
            selected = Prefs.apps(this);
        } else {
            Set<String> installed = new HashSet<>();
            for (AppEntry a : apps) {
                installed.add(a.pkg);
            }
            for (String pkg : DEFAULT_APPS) {
                if (installed.contains(pkg)) {
                    selected.add(pkg);
                }
            }
        }

        buildUi();

        if (getIntent() != null && getIntent().getBooleanExtra("start", false)) {
            startFlow();
        }
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(16), dp(20), dp(24));
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("Free YouTube 53");
        title.setTextSize(24);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("Локальный обход DPI для YouTube и релей для Telegram, Instagram, Facebook, TikTok, Gemini. Через VPN идут только выбранные приложения — остальной трафик устройства не затрагивается.");
        subtitle.setTextSize(13);
        subtitle.setPadding(0, dp(4), 0, dp(12));
        root.addView(subtitle);

        tvStatus = new TextView(this);
        tvStatus.setTextSize(15);
        tvStatus.setPadding(0, 0, 0, dp(8));
        root.addView(tvStatus);

        btnToggle = new Button(this);
        btnToggle.setOnClickListener(v -> {
            if (FytVpnService.isRunning) {
                stopVpn();
            } else {
                startFlow();
            }
        });
        root.addView(btnToggle);

        root.addView(section("Релей"));
        TextView relayHint = new TextView(this);
        relayHint.setText("Адрес HTTPS-релея (по умолчанию relay.dedbox.pro). Через него идут только домены сервисов из белого списка релея.");
        relayHint.setTextSize(12);
        root.addView(relayHint);

        etRelay = new EditText(this);
        etRelay.setSingleLine(true);
        etRelay.setText(Prefs.relay(this));
        etRelay.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        root.addView(etRelay);

        etAuth = new EditText(this);
        etAuth.setSingleLine(true);
        etAuth.setHint("Логин:пароль (необязательно)");
        etAuth.setText(Prefs.auth(this));
        etAuth.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        root.addView(etAuth);

        cbYtRelay = new CheckBox(this);
        cbYtRelay.setText("YouTube через релей (для приложений, не доверяющих сертификату CA; видео пойдёт через сервер)");
        cbYtRelay.setChecked(Prefs.youtubeRelay(this));
        root.addView(cbYtRelay);

        btnCert = new Button(this);
        btnCert.setText("Установить сертификат CA");
        btnCert.setOnClickListener(v -> installCa());
        root.addView(btnCert);

        TextView caHint = new TextView(this);
        caHint.setText("Нужен для YouTube в Chrome и других браузерах: без него локальный MITM не сработает и браузер покажет ошибку сертификата. Приложения (YouTube, Telegram и др.) пользовательскому CA не доверяют: для них включите «YouTube через релей» или установите CA в системное хранилище (root).");
        caHint.setTextSize(12);
        caHint.setPadding(0, 0, 0, dp(8));
        root.addView(caHint);

        root.addView(section("Приложения через VPN"));
        TextView appsHint = new TextView(this);
        appsHint.setText("Отмеченные приложения идут через VPN-прокси. Все остальные работают напрямую, как обычно.");
        appsHint.setTextSize(12);
        root.addView(appsHint);

        btnApps = new Button(this);
        btnApps.setOnClickListener(v -> pickApps());
        root.addView(btnApps);

        TextView footer = new TextView(this);
        footer.setText("Ядро: SNI-swap/MITM для YouTube, DoH, релей CONNECT host:443 без вскрытия TLS.");
        footer.setTextSize(11);
        footer.setPadding(0, dp(16), 0, 0);
        root.addView(footer);

        setContentView(scroll);
        updateUi();
    }

    private TextView section(String text) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(17);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setPadding(0, dp(18), 0, dp(6));
        return tv;
    }

    private void updateUi() {
        boolean running = FytVpnService.isRunning;
        tvStatus.setText(running ? "Статус: VPN активен" : "Статус: выключен");
        btnToggle.setText(running ? "Остановить VPN" : "Включить VPN");
        btnApps.setText("Выбрать приложения (" + selected.size() + ")");
    }

    private void loadApps() {
        PackageManager pm = getPackageManager();
        Intent main = new Intent(Intent.ACTION_MAIN, null);
        main.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> list = pm.queryIntentActivities(main, 0);
        Map<String, String> map = new LinkedHashMap<>();
        for (ResolveInfo ri : list) {
            String pkg = ri.activityInfo.packageName;
            if (pkg.equals(getPackageName()) || map.containsKey(pkg)) {
                continue;
            }
            map.put(pkg, ri.loadLabel(pm).toString());
        }
        for (Map.Entry<String, String> e : map.entrySet()) {
            apps.add(new AppEntry(e.getKey(), e.getValue()));
        }
        Collections.sort(apps);
    }

    private void pickApps() {
        String[] labels = new String[apps.size()];
        boolean[] checked = new boolean[apps.size()];
        for (int i = 0; i < apps.size(); i++) {
            labels[i] = apps.get(i).label + "\n" + apps.get(i).pkg;
            checked[i] = selected.contains(apps.get(i).pkg);
        }
        AlertDialog.Builder b = new AlertDialog.Builder(this);
        b.setTitle("Приложения через VPN");
        b.setMultiChoiceItems(labels, checked, (dialog, which, isChecked) -> checked[which] = isChecked);
        b.setPositiveButton("Готово", (dialog, which) -> {
            Set<String> next = new HashSet<>();
            for (int i = 0; i < apps.size(); i++) {
                if (checked[i]) {
                    next.add(apps.get(i).pkg);
                }
            }
            selected = next;
            savePrefs();
            updateUi();
        });
        b.setNegativeButton("Отмена", null);
        b.show();
    }

    private void savePrefs() {
        Prefs.save(this, etRelay.getText().toString(), etAuth.getText().toString(),
                cbYtRelay.isChecked(), selected);
    }

    private void startFlow() {
        savePrefs();
        if (selected.isEmpty()) {
            Toast.makeText(this, "Выберите хотя бы одно приложение", Toast.LENGTH_LONG).show();
            return;
        }
        if (Prefs.relay(this).isEmpty()) {
            Toast.makeText(this, "Укажите адрес релея", Toast.LENGTH_LONG).show();
            return;
        }
        Intent prep = VpnService.prepare(this);
        if (prep != null) {
            startActivityForResult(prep, REQ_VPN);
        } else {
            startVpn();
        }
    }

    private void startVpn() {
        Intent i = new Intent(this, FytVpnService.class).setAction(FytVpnService.ACTION_START);
        startForegroundService(i);
        btnToggle.postDelayed(() -> {
            updateUi();
        }, 500);
    }

    private void stopVpn() {
        Intent i = new Intent(this, FytVpnService.class).setAction(FytVpnService.ACTION_STOP);
        startService(i);
        btnToggle.postDelayed(() -> {
            updateUi();
        }, 300);
    }

    private void installCa() {
        btnCert.setEnabled(false);
        new Thread(() -> {
            try {
                File dataDir = getFilesDir();
                File der = new File(dataDir, "ca.der");
                File pem = new File(dataDir, "ca.crt");
                if (!der.exists() || !pem.exists()) {
                    File binary = new File(getApplicationInfo().nativeLibraryDir, "libfytcore.so");
                    Process p = new ProcessBuilder(
                            binary.getAbsolutePath(),
                            "--init-ca",
                            "--data-dir", dataDir.getAbsolutePath())
                            .redirectErrorStream(true)
                            .start();
                    try (InputStream in = p.getInputStream()) {
                        byte[] buf = new byte[256];
                        while (in.read(buf) >= 0) {
                            // дочитываем вывод, чтобы процесс не встал на пайпе
                        }
                    }
                    p.waitFor();
                }
                if (!der.exists() || !pem.exists()) {
                    throw new IllegalStateException("CA не создан (см. logcat)");
                }

                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
                    // Android 8-10: системный диалог установки умеет принимать сертификат напрямую.
                    byte[] certBytes = Files.readAllBytes(der.toPath());
                    runOnUiThread(() -> {
                        try {
                            Intent intent = KeyChain.createInstallIntent();
                            intent.putExtra(KeyChain.EXTRA_CERTIFICATE, certBytes);
                            intent.putExtra(KeyChain.EXTRA_NAME, "Free YouTube 53 CA");
                            startActivity(intent);
                        } catch (Exception e) {
                            Toast.makeText(this, "Не удалось открыть установку CA: " + e, Toast.LENGTH_LONG).show();
                        } finally {
                            btnCert.setEnabled(true);
                        }
                    });
                    return;
                }

                // Android 11+: установка CA только через Настройки. Сохраняем сертификат
                // в «Загрузки», чтобы его можно было выбрать в системном файловом диалоге.
                byte[] pemBytes = Files.readAllBytes(pem.toPath());
                String savedName = saveCaToDownloads(pemBytes, "fyt-ca.crt");
                runOnUiThread(() -> {
                    btnCert.setEnabled(true);
                    if (savedName == null) {
                        Toast.makeText(this, "Не удалось сохранить сертификат в Загрузки", Toast.LENGTH_LONG).show();
                        return;
                    }
                    final String savedFile = savedName;
                    new AlertDialog.Builder(this)
                            .setTitle("Установить сертификат CA")
                            .setMessage("Сертификат сохранён в «Загрузки» (" + savedFile + ").\n\n"
                                    + "На Android 11+ сертификаты ставятся только через Настройки:\n"
                                    + "Настройки → Безопасность → Шифрование и учётные данные → "
                                    + "Установить сертификат → Сертификат ЦС → выбрать " + savedFile
                                    + " (в «Загрузках»).\n\nНужен только для YouTube в браузере.")
                            .setPositiveButton("Открыть настройки", (d, w) -> {
                                try {
                                    startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS));
                                } catch (Exception e) {
                                    Toast.makeText(this, "Не удалось открыть настройки: " + e, Toast.LENGTH_LONG).show();
                                }
                            })
                            .setNegativeButton("Закрыть", null)
                            .show();
                });
            } catch (Exception e) {
                Log.e(TAG, "CA", e);
                runOnUiThread(() -> {
                    btnCert.setEnabled(true);
                    Toast.makeText(this, "Ошибка CA: " + e, Toast.LENGTH_LONG).show();
                });
            }
        }, "fyt-ca").start();
    }

    private String saveCaToDownloads(byte[] data, String baseName) {
        Uri collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        String rel = Environment.DIRECTORY_DOWNLOADS + "/";
        try {
            for (int attempt = 1; attempt <= 20; attempt++) {
                String name = attempt == 1
                        ? baseName
                        : baseName.replace(".crt", "-" + attempt + ".crt");
                Uri uri = null;
                try {
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.Downloads.DISPLAY_NAME, name);
                    values.put(MediaStore.Downloads.MIME_TYPE, "application/x-x509-ca-cert");
                    values.put(MediaStore.Downloads.RELATIVE_PATH, rel);
                    uri = getContentResolver().insert(collection, values);
                } catch (Exception duplicate) {
                    // занятое имя (например, файл от прошлой установки) — пробуем следующее
                    continue;
                }
                if (uri == null) {
                    continue;
                }
                try (OutputStream out = getContentResolver().openOutputStream(uri, "wt")) {
                    if (out == null) {
                        return null;
                    }
                    out.write(data);
                }
                return name;
            }
            return null;
        } catch (Exception e) {
            Log.e(TAG, "saveCaToDownloads", e);
            return null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_VPN && resultCode == RESULT_OK) {
            startVpn();
        } else if (requestCode == REQ_VPN) {
            Toast.makeText(this, "Без разрешения VPN прокси не запустится", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        updateUi();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (etRelay != null) {
            savePrefs();
        }
    }
}
