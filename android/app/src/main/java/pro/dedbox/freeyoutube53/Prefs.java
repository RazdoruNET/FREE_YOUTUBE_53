package pro.dedbox.freeyoutube53;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.HashSet;
import java.util.Set;

final class Prefs {
    private static final String NAME = "fyt";
    private static final String KEY_RELAY = "relay";
    private static final String KEY_AUTH = "relay_auth";
    private static final String KEY_YT_RELAY = "youtube_relay";
    private static final String KEY_APPS = "apps";

    static final String DEFAULT_RELAY = "https://relay.dedbox.pro";

    private Prefs() {
    }

    private static SharedPreferences sp(Context ctx) {
        return ctx.getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    static String relay(Context ctx) {
        return sp(ctx).getString(KEY_RELAY, DEFAULT_RELAY);
    }

    static String auth(Context ctx) {
        return sp(ctx).getString(KEY_AUTH, "");
    }

    static boolean youtubeRelay(Context ctx) {
        return sp(ctx).getBoolean(KEY_YT_RELAY, false);
    }

    static boolean hasApps(Context ctx) {
        return sp(ctx).contains(KEY_APPS);
    }

    static Set<String> apps(Context ctx) {
        return new HashSet<>(sp(ctx).getStringSet(KEY_APPS, new HashSet<>()));
    }

    static void save(Context ctx, String relay, String auth, boolean ytRelay, Set<String> apps) {
        sp(ctx).edit()
                .putString(KEY_RELAY, relay.trim())
                .putString(KEY_AUTH, auth.trim())
                .putBoolean(KEY_YT_RELAY, ytRelay)
                .putStringSet(KEY_APPS, new HashSet<>(apps))
                .apply();
    }
}
