package com.kbrelay;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

public class MainActivity extends Activity {

    private EditText hostEdit;
    private EditText portEdit;
    private EditText pinEdit;
    private Switch enableSwitch;
    private TextView statusView;
    private SharedPreferences prefs;
    private final Handler handler = new Handler(Looper.getMainLooper());

    private final Runnable refresh = new Runnable() {
        @Override
        public void run() {
            updateStatus();
            handler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(KeyRelayService.PREFS, MODE_PRIVATE);

        int pad = dp(16);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("KB Relay");
        title.setTextSize(24);
        root.addView(title);

        TextView intro = new TextView(this);
        intro.setText("Envoie les touches du clavier Bluetooth branché sur ce téléphone vers ton PC, par Wi-Fi.");
        intro.setPadding(0, dp(4), 0, dp(12));
        root.addView(intro);

        statusView = new TextView(this);
        statusView.setTextSize(16);
        statusView.setPadding(0, 0, 0, dp(12));
        root.addView(statusView);

        hostEdit = addField(root, "Adresse IP du PC (affichée par le programme du PC)",
                prefs.getString("host", ""), InputType.TYPE_CLASS_PHONE);
        portEdit = addField(root, "Port",
                prefs.getString("port", String.valueOf(KeyRelayService.DEFAULT_PORT)),
                InputType.TYPE_CLASS_NUMBER);
        pinEdit = addField(root, "Code d'accès (affiché par le programme du PC)",
                prefs.getString("pin", ""), InputType.TYPE_CLASS_NUMBER);

        enableSwitch = new Switch(this);
        enableSwitch.setText("Relais activé");
        enableSwitch.setChecked(prefs.getBoolean("enabled", true));
        enableSwitch.setPadding(0, dp(8), 0, dp(8));
        enableSwitch.setOnCheckedChangeListener((b, checked) ->
                prefs.edit().putBoolean("enabled", checked).apply());
        root.addView(enableSwitch);

        addButton(root, "Enregistrer", v -> {
            prefs.edit()
                    .putString("host", hostEdit.getText().toString().trim())
                    .putString("port", portEdit.getText().toString().trim())
                    .putString("pin", pinEdit.getText().toString().trim())
                    .apply();
            Toast.makeText(this, "Enregistré", Toast.LENGTH_SHORT).show();
        });

        addButton(root, "1. Activer le service (Accessibilité)", v ->
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));

        addButton(root, "Si c'est grisé : infos de l'appli", v -> {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            i.setData(Uri.parse("package:" + getPackageName()));
            startActivity(i);
        });

        addButton(root, "Désactiver l'économie de batterie", v -> {
            try {
                startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
            } catch (Exception e) {
                Toast.makeText(this, "Réglage introuvable sur ce téléphone", Toast.LENGTH_LONG).show();
            }
        });

        TextView help = new TextView(this);
        help.setText("\nMode d'emploi\n"
                + "1. Lance le programme KB Relay sur le PC et note l'IP et le code.\n"
                + "2. Saisis-les ici, puis Enregistrer.\n"
                + "3. Active « KB Relay » dans Accessibilité. Sur Android 13 et plus, si le "
                + "bouton est grisé : Infos de l'appli, menu ⋮ (3 points), « Autoriser les "
                + "paramètres restreints », puis reviens l'activer.\n"
                + "4. Appaire ton clavier Bluetooth au téléphone. Dès que le statut indique "
                + "« Connecté », tes touches vont au PC (écran allumé ou éteint).\n\n"
                + "Quand le PC n'est pas connecté, le clavier reste utilisable sur le téléphone.");
        root.addView(help);

        ScrollView scroll = new ScrollView(this);
        scroll.addView(root);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.post(refresh);
    }

    @Override
    protected void onPause() {
        super.onPause();
        handler.removeCallbacks(refresh);
    }

    private void updateStatus() {
        String s;
        if (!KeyRelayService.running) {
            s = "Service d'accessibilité non activé";
        } else if (!prefs.getBoolean("enabled", true)) {
            s = "Relais désactivé";
        } else {
            s = KeyRelayService.status;
        }
        statusView.setText("État : " + s);
    }

    private EditText addField(LinearLayout parent, String label, String value, int inputType) {
        TextView l = new TextView(this);
        l.setText(label);
        parent.addView(l);
        EditText e = new EditText(this);
        e.setInputType(inputType);
        e.setSingleLine(true);
        e.setText(value);
        parent.addView(e);
        return e;
    }

    private void addButton(LinearLayout parent, String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        parent.addView(b);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
