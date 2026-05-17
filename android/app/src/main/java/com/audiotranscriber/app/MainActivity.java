package com.audiotranscriber.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private static final int PICK_AUDIO = 42;

    private static final int BG = 0xfff6f8fb;
    private static final int SURFACE = 0xffffffff;
    private static final int INK = 0xff1f2933;
    private static final int MUTED = 0xff697586;
    private static final int LINE = 0xffd8e0e8;
    private static final int BLUE = 0xff1769aa;
    private static final int GREEN = 0xff0f766e;
    private static final int RED = 0xffc2410c;
    private static final int SOFT_BLUE = 0xffeaf3ff;
    private static final int SOFT_GREEN = 0xffeaf8f2;
    private static final int SOFT_RED = 0xfffff1ed;

    private static final String DEFAULT_ENGINE = "parakeet";
    private static final String DEFAULT_SERVER_URL = "http://10.0.0.211/audio-transcriber";
    private static final String PREVIOUS_DIRECT_SERVER_URL = "http://10.0.0.211:8765";
    private static final int JOB_POLL_INTERVAL_MS = 1500;
    private static final int JOB_MAX_POLLS = 7200;

    private final ExecutorService io = Executors.newFixedThreadPool(2);
    private final Handler main = new Handler(Looper.getMainLooper());
    private Db db;
    private LinearLayout root;
    private TextView status;
    private ProgressBar spinner;
    private TextView liveTranscriptText;
    private TextView liveJobText;

    @Override public void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        db = new Db(this);
        if (TextUtils.isEmpty(db.setting("engine", ""))) {
            db.setSetting("engine", DEFAULT_ENGINE);
        }
        String savedServer = db.setting("server_url", "");
        if (TextUtils.isEmpty(savedServer) || PREVIOUS_DIRECT_SERVER_URL.equals(normalizeServerUrl(savedServer))) {
            db.setSetting("server_url", DEFAULT_SERVER_URL);
        }
        safeScreen(this::showHome);
    }

    @Override protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }

    private void base(String title) {
        liveTranscriptText = null;
        liveJobText = null;
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(16), dp(18), dp(36));
        scroll.addView(root);
        setContentView(scroll);

        TextView h = text(title, 30, INK, true);
        h.setPadding(0, dp(2), 0, dp(4));
        root.addView(h);

        LinearLayout nav = row();
        nav.setBackground(rounded(SURFACE, dp(20), LINE));
        nav.setPadding(dp(4), dp(4), dp(4), dp(4));
        nav.addView(navButton("Transcribe", v -> safeScreen(this::showHome)));
        nav.addView(navButton("Saved", v -> safeScreen(this::showSaved)));
        nav.addView(navButton("Settings", v -> safeScreen(this::showSettings)));
        root.addView(nav);

        LinearLayout statusPanel = new LinearLayout(this);
        statusPanel.setOrientation(LinearLayout.HORIZONTAL);
        statusPanel.setGravity(Gravity.CENTER_VERTICAL);
        statusPanel.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(-1, -2);
        sp.setMargins(0, dp(10), 0, dp(8));
        statusPanel.setLayoutParams(sp);
        statusPanel.setBackground(rounded(SOFT_BLUE, dp(14), 0));
        spinner = new ProgressBar(this);
        LinearLayout.LayoutParams spinnerParams = new LinearLayout.LayoutParams(dp(24), dp(24));
        spinnerParams.rightMargin = dp(10);
        statusPanel.addView(spinner, spinnerParams);
        spinner.setVisibility(View.GONE);
        status = text("", 14, MUTED, false);
        statusPanel.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        root.addView(statusPanel);
    }

    private void showHome() {
        base("Audio Transcriber");
        setBusy(false);
        setStatus("Ready.");

        LinearLayout setup = card();
        setup.addView(text("Windows service", 18, INK, true));
        String server = serverUrlSetting();
        String serverText = TextUtils.isEmpty(server)
            ? "Server URL is not set yet."
            : server;
        setup.addView(text(serverText, 14, TextUtils.isEmpty(server) ? RED : MUTED, false));
        LinearLayout setupActions = row();
        setupActions.addView(button("Test", v -> testConnection()));
        setupActions.addView(secondaryButton("Settings", v -> safeScreen(this::showSettings)));
        setup.addView(setupActions);
        root.addView(setup);

        section("Engine");
        root.addView(enginePicker());

        LinearLayout pick = card();
        pick.addView(text("New transcript", 18, INK, true));
        Button choose = button("Choose audio file", v -> chooseAudio());
        LinearLayout.LayoutParams chooseParams = new LinearLayout.LayoutParams(-1, -2);
        chooseParams.setMargins(0, dp(8), 0, 0);
        pick.addView(choose, chooseParams);
        root.addView(pick);

        section("Recent");
        ArrayList<Transcript> recent = db.transcripts(5);
        if (recent.isEmpty()) {
            root.addView(emptyState("Saved transcript text will appear here."));
        } else {
            for (Transcript transcript : recent) {
                root.addView(transcriptRow(transcript, true));
            }
        }
    }

    private void showSettings() {
        base("Settings");
        setBusy(false);
        setStatus("Connection settings.");

        section("Connection");
        EditText serverInput = input("http://your-windows-host/audio-transcriber");
        serverInput.setText(serverUrlSetting());
        root.addView(serverInput);
        section("Relay token");
        EditText tokenInput = input("optional shared token");
        tokenInput.setText(relayTokenSetting());
        root.addView(tokenInput);
        LinearLayout connectionActions = row();
        connectionActions.addView(button("Save", v -> {
            hideKeyboard(serverInput);
            hideKeyboard(tokenInput);
            db.setSetting("server_url", normalizeServerUrl(serverInput.getText().toString()));
            db.setSetting("relay_token", tokenInput.getText().toString().trim());
            setStatus("Server URL saved.");
        }));
        connectionActions.addView(secondaryButton("Test", v -> {
            hideKeyboard(serverInput);
            hideKeyboard(tokenInput);
            db.setSetting("server_url", normalizeServerUrl(serverInput.getText().toString()));
            db.setSetting("relay_token", tokenInput.getText().toString().trim());
            testConnection();
        }));
        root.addView(connectionActions);

        section("Engine");
        root.addView(enginePicker());

        section("Storage");
        root.addView(text(db.countTranscripts() + " saved text transcript(s) on this phone.", 16, INK, false));
        root.addView(secondaryButton("Delete all saved transcripts", v -> confirm("Delete all saved transcripts?", () -> {
            db.deleteAll();
            safeScreen(this::showSettings);
        })));
    }

    private void showSaved() {
        base("Saved");
        setBusy(false);
        setStatus("Saved transcripts.");
        ArrayList<Transcript> items = db.transcripts(500);
        if (items.isEmpty()) {
            root.addView(emptyState("No saved transcripts yet."));
            return;
        }
        for (Transcript transcript : items) {
            root.addView(transcriptRow(transcript, false));
        }
    }

    private void showProcessing(FileInfo info, String engine) {
        base("Transcribing");
        setBusy(true);
        setStatus("Uploading " + info.displayName + " to Windows...");

        LinearLayout job = card();
        job.addView(text(info.displayName, 19, INK, true));
        job.addView(text("Engine: " + engine, 14, MUTED, false));
        liveJobText = text("Preparing upload", 14, MUTED, false);
        liveJobText.setPadding(0, dp(6), 0, 0);
        job.addView(liveJobText);
        root.addView(job);

        LinearLayout transcript = card();
        transcript.addView(text("Live transcript", 18, INK, true));
        liveTranscriptText = text("Waiting for transcript...", 16, MUTED, false);
        liveTranscriptText.setTextIsSelectable(true);
        liveTranscriptText.setLineSpacing(0, 1.12f);
        liveTranscriptText.setPadding(0, dp(8), 0, 0);
        transcript.addView(liveTranscriptText);
        root.addView(transcript);
    }

    private void showTranscript(String id) {
        Transcript transcript = db.transcript(id);
        if (transcript == null) {
            showSaved();
            setStatus("Transcript was not found.");
            return;
        }

        base("Transcript");
        setBusy(false);
        setStatus(transcript.engine + " | " + transcript.createdAt);

        LinearLayout card = card();
        card.addView(text(transcript.title, 20, INK, true));
        card.addView(text(transcript.engine, 14, MUTED, false));
        if (!TextUtils.isEmpty(transcript.meta)) {
            card.addView(text(transcript.meta, 13, MUTED, false));
        }
        LinearLayout actions = row();
        actions.addView(button("Copy", v -> copyText(transcript.text)));
        actions.addView(secondaryButton("Delete", v -> confirm("Delete this transcript?", () -> {
            db.deleteTranscript(id);
            safeScreen(this::showSaved);
        })));
        card.addView(actions);
        root.addView(card);

        TextView body = text(transcript.text, 17, INK, false);
        body.setTextIsSelectable(true);
        body.setLineSpacing(0, 1.12f);
        LinearLayout textBox = card();
        textBox.addView(body);
        root.addView(textBox);
    }

    private LinearLayout transcriptRow(Transcript transcript, boolean compact) {
        LinearLayout card = card();
        card.addView(text(transcript.title, 18, INK, true));
        card.addView(text(transcript.engine + " | " + transcript.createdAt, 13, MUTED, false));
        String preview = transcript.text.replace('\n', ' ').trim();
        if (preview.length() > (compact ? 180 : 260)) {
            preview = preview.substring(0, compact ? 180 : 260).trim() + "...";
        }
        card.addView(text(preview, 14, INK, false));
        LinearLayout actions = row();
        actions.addView(button("Open", v -> safeScreen(() -> showTranscript(transcript.id))));
        actions.addView(secondaryButton("Copy", v -> copyText(transcript.text)));
        actions.addView(secondaryButton("Delete", v -> confirm("Delete this transcript?", () -> {
            db.deleteTranscript(transcript.id);
            safeScreen(compact ? this::showHome : this::showSaved);
        })));
        card.addView(actions);
        return card;
    }

    private LinearLayout enginePicker() {
        LinearLayout group = new LinearLayout(this);
        group.setOrientation(LinearLayout.HORIZONTAL);
        group.setPadding(0, dp(4), 0, dp(4));
        String current = db.setting("engine", DEFAULT_ENGINE);
        String[][] options = {
            {"parakeet", "Parakeet"},
            {"whisper", "Whisper"},
            {"compare", "Compare"},
            {"auto", "Auto"}
        };
        for (String[] option : options) {
            String key = option[0];
            Button b = new Button(this);
            b.setText(option[1]);
            b.setTextSize(12);
            b.setAllCaps(false);
            b.setPadding(dp(4), dp(6), dp(4), dp(6));
            b.setTextColor(key.equals(current) ? 0xffffffff : INK);
            b.setBackground(rounded(key.equals(current) ? BLUE : SURFACE, dp(18), LINE));
            b.setOnClickListener(v -> {
                db.setSetting("engine", key);
                safeScreen(this::showHome);
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1f);
            lp.setMargins(dp(2), 0, dp(2), 0);
            group.addView(b, lp);
        }
        return group;
    }

    private void chooseAudio() {
        if (TextUtils.isEmpty(serverUrlSetting())) {
            safeScreen(this::showSettings);
            setStatus("Set the Windows service URL before choosing audio.");
            return;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("audio/*");
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivityForResult(intent, PICK_AUDIO);
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == PICK_AUDIO && resultCode == RESULT_OK && data != null && data.getData() != null) {
            Uri uri = data.getData();
            try {
                getContentResolver().takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
            } catch (Exception ignored) {}
            uploadForTranscription(uri);
        }
    }

    private void testConnection() {
        String server = serverUrlSetting();
        if (TextUtils.isEmpty(server)) {
            setStatus("Set the Windows service URL first.");
            return;
        }
        setBusy(true);
        setStatus("Checking " + server + "...");
        io.execute(() -> {
            try {
                JSONObject health = getJson(server + "/api/health", 15000, 30000);
                String engines = health.optJSONArray("engines") == null ? "" : health.optJSONArray("engines").toString();
                postUi(() -> {
                    setBusy(false);
                    setStatus("Connected. Engines: " + engines);
                });
            } catch (Exception ex) {
                postUi(() -> {
                    setBusy(false);
                    showError("Connection failed", ex.getMessage());
                });
            }
        });
    }

    private void uploadForTranscription(Uri uri) {
        final FileInfo info = fileInfo(uri);
        final String engine = db.setting("engine", DEFAULT_ENGINE);
        showProcessing(info, engine);

        io.execute(() -> {
            try {
                String server = serverUrlSetting();
                JSONObject created = postAudioJob(server, uri, info, engine);
                String jobId = created.optString("job_id", "").trim();
                if (TextUtils.isEmpty(jobId)) {
                    throw new RuntimeException("The service did not return a job id.");
                }
                postUi(() -> updateProcessingProgress("Queued", 0, ""));
                JSONObject result = pollTranscriptionJob(server, jobId);
                String text = result.optString("text", "").trim();
                if (TextUtils.isEmpty(text)) {
                    throw new RuntimeException("The service returned an empty transcript.");
                }
                String selectedEngine = result.optString("selected_engine", engine);
                double elapsed = result.optDouble("elapsed_seconds", -1);
                String engineLabel = selectedEngine;
                if ("compare".equals(engine)) {
                    engineLabel = "compare -> " + selectedEngine;
                }
                String meta = elapsed >= 0
                    ? String.format(Locale.US, "Completed in %.1f seconds", elapsed)
                    : "";
                if (result.has("results")) {
                    meta = meta + "\n" + summarizeResults(result.optJSONObject("results"));
                }
                String id = db.saveTranscript(info.displayName, text, engineLabel, meta.trim());
                postUi(() -> safeScreen(() -> showTranscript(id)));
            } catch (Exception ex) {
                postUi(() -> {
                    setBusy(false);
                    showError("Transcription failed", ex.getMessage());
                });
            }
        });
    }

    private void updateProcessingProgress(String stage, double progress, String partialText) {
        String progressText = progress > 0
            ? stage + " (" + (int)Math.round(progress) + "%)"
            : stage;
        setStatus(progressText);
        if (liveJobText != null) {
            liveJobText.setText(progressText);
        }
        if (!TextUtils.isEmpty(partialText) && liveTranscriptText != null) {
            liveTranscriptText.setTextColor(INK);
            liveTranscriptText.setText(partialText);
        }
    }

    private JSONObject postAudioJob(String server, Uri uri, FileInfo info, String engine) throws Exception {
        String url = server + "/api/jobs?engine=" + URLEncoder.encode(engine, "UTF-8");
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(30000);
        connection.setReadTimeout(300000);
        connection.setRequestMethod("POST");
        connection.setDoOutput(true);
        connection.setRequestProperty("User-Agent", "AudioTranscriberAndroid/1.0");
        applyAuthHeader(connection);
        connection.setRequestProperty("Content-Type", TextUtils.isEmpty(info.mimeType) ? "application/octet-stream" : info.mimeType);
        connection.setRequestProperty("X-File-Name", URLEncoder.encode(info.displayName, "UTF-8"));
        if (info.size > 0) {
            connection.setFixedLengthStreamingMode(info.size);
        } else {
            connection.setChunkedStreamingMode(64 * 1024);
        }

        long sent = 0;
        long nextUpdate = 2L * 1024L * 1024L;
        try (InputStream input = getContentResolver().openInputStream(uri);
             OutputStream output = connection.getOutputStream()) {
            if (input == null) throw new RuntimeException("Could not open selected audio.");
            byte[] buffer = new byte[64 * 1024];
            int read;
            while ((read = input.read(buffer)) != -1) {
                output.write(buffer, 0, read);
                sent += read;
                if (sent >= nextUpdate) {
                    long uploaded = sent;
                    nextUpdate += 2L * 1024L * 1024L;
                    postUi(() -> updateProcessingProgress("Uploaded " + readableBytes(uploaded), 0, ""));
                }
            }
            output.flush();
        }

        int code = connection.getResponseCode();
        String body = readConnectionBody(connection, code);
        if (code >= 400) {
            throw new RuntimeException(summarizeError(body, code));
        }
        return new JSONObject(body);
    }

    private JSONObject pollTranscriptionJob(String server, String jobId) throws Exception {
        String encodedId = URLEncoder.encode(jobId, "UTF-8");
        for (int poll = 0; poll < JOB_MAX_POLLS; poll++) {
            JSONObject job = getJson(server + "/api/jobs/" + encodedId, 15000, 60000);
            String state = job.optString("status", "");
            String stage = job.optString("stage", state);
            double progress = job.optDouble("progress", 0);
            String partialText = job.optString("text", "");
            postUi(() -> updateProcessingProgress(stage, progress, partialText));
            if ("completed".equals(state)) {
                return job;
            }
            if ("failed".equals(state)) {
                String error = job.optString("error", "Transcription failed.");
                throw new RuntimeException(error);
            }
            Thread.sleep(JOB_POLL_INTERVAL_MS);
        }
        throw new RuntimeException("Timed out waiting for the Windows transcription job.");
    }

    private JSONObject getJson(String url, int connectTimeout, int readTimeout) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(connectTimeout);
        connection.setReadTimeout(readTimeout);
        connection.setRequestMethod("GET");
        connection.setRequestProperty("User-Agent", "AudioTranscriberAndroid/1.0");
        applyAuthHeader(connection);
        int code = connection.getResponseCode();
        String body = readConnectionBody(connection, code);
        if (code >= 400) {
            throw new RuntimeException(summarizeError(body, code));
        }
        return new JSONObject(body);
    }

    private String readConnectionBody(HttpURLConnection connection, int code) throws Exception {
        InputStream stream = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
        if (stream == null) return "";
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            StringBuilder out = new StringBuilder();
            String line;
            while ((line = reader.readLine()) != null) {
                out.append(line).append('\n');
            }
            return out.toString().trim();
        }
    }

    private String summarizeError(String body, int code) {
        if (TextUtils.isEmpty(body)) return "HTTP " + code;
        try {
            JSONObject json = new JSONObject(body);
            String error = json.optString("error", "");
            if (!TextUtils.isEmpty(error)) return error;
            String message = json.optString("message", "");
            if (!TextUtils.isEmpty(message)) return message;
        } catch (Exception ignored) {}
        return "HTTP " + code + ": " + body;
    }

    private String summarizeResults(JSONObject results) {
        if (results == null) return "";
        ArrayList<String> parts = new ArrayList<>();
        for (String key : new String[]{"whisper", "parakeet"}) {
            JSONObject item = results.optJSONObject(key);
            if (item == null) continue;
            if (item.optBoolean("ok", false)) {
                parts.add(String.format(Locale.US, "%s %.1fs", key, item.optDouble("elapsed_seconds", 0)));
            } else {
                parts.add(key + " failed");
            }
        }
        return TextUtils.join(" | ", parts);
    }

    private FileInfo fileInfo(Uri uri) {
        String name = "audio-" + System.currentTimeMillis();
        long size = -1;
        String mime = getContentResolver().getType(uri);
        Cursor cursor = null;
        try {
            cursor = getContentResolver().query(uri, null, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (nameIndex >= 0) {
                    String candidate = cursor.getString(nameIndex);
                    if (!TextUtils.isEmpty(candidate)) name = candidate;
                }
                if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) {
                    size = cursor.getLong(sizeIndex);
                }
            }
        } finally {
            if (cursor != null) cursor.close();
        }
        return new FileInfo(name, size, mime);
    }

    private String serverUrlSetting() {
        return normalizeServerUrl(db.setting("server_url", DEFAULT_SERVER_URL));
    }

    private String relayTokenSetting() {
        return db.setting("relay_token", "").trim();
    }

    private void applyAuthHeader(HttpURLConnection connection) {
        String token = relayTokenSetting();
        if (!TextUtils.isEmpty(token)) {
            connection.setRequestProperty("X-Transcriber-Token", token);
        }
    }

    private String normalizeServerUrl(String value) {
        String cleaned = value == null ? "" : value.trim();
        while (cleaned.endsWith("/")) cleaned = cleaned.substring(0, cleaned.length() - 1);
        if (TextUtils.isEmpty(cleaned)) return "";
        if (!cleaned.startsWith("http://") && !cleaned.startsWith("https://")) {
            cleaned = "http://" + cleaned;
        }
        return cleaned;
    }

    private void copyText(String value) {
        ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
        clipboard.setPrimaryClip(ClipData.newPlainText("Transcript", value));
        setStatus("Transcript copied.");
    }

    private void showError(String title, String message) {
        setBusy(false);
        new AlertDialog.Builder(this)
            .setTitle(title)
            .setMessage(TextUtils.isEmpty(message) ? "Unknown error." : message)
            .setPositiveButton("OK", null)
            .show();
        setStatus(title + ".");
    }

    private void confirm(String message, Runnable onConfirm) {
        new AlertDialog.Builder(this)
            .setTitle(message)
            .setPositiveButton("Delete", (dialog, which) -> onConfirm.run())
            .setNegativeButton("Cancel", null)
            .show();
    }

    private void safeScreen(Runnable runnable) {
        try {
            runnable.run();
        } catch (Exception ex) {
            base("Audio Transcriber");
            showError("App error", ex.getMessage());
        }
    }

    private void postUi(Runnable runnable) {
        main.post(runnable);
    }

    private void setStatus(String value) {
        if (status != null) status.setText(value == null ? "" : value);
    }

    private void setBusy(boolean busy) {
        if (spinner != null) spinner.setVisibility(busy ? View.VISIBLE : View.GONE);
    }

    private TextView text(String value, int sp, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value == null ? "" : value);
        view.setTextSize(sp);
        view.setTextColor(color);
        view.setLineSpacing(0, 1.08f);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return view;
    }

    private EditText input(String hint) {
        EditText edit = new EditText(this);
        edit.setSingleLine(true);
        edit.setHint(hint);
        edit.setTextColor(INK);
        edit.setHintTextColor(MUTED);
        edit.setTextSize(16);
        edit.setPadding(dp(12), dp(8), dp(12), dp(8));
        edit.setBackground(rounded(SURFACE, dp(14), LINE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(6), 0, dp(8));
        edit.setLayoutParams(lp);
        return edit;
    }

    private Button button(String label, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(0xffffffff);
        button.setBackground(rounded(BLUE, dp(18), 0));
        button.setPadding(dp(12), dp(6), dp(12), dp(6));
        button.setOnClickListener(listener);
        return button;
    }

    private Button secondaryButton(String label, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(INK);
        button.setBackground(rounded(SURFACE, dp(18), LINE));
        button.setPadding(dp(12), dp(6), dp(12), dp(6));
        button.setOnClickListener(listener);
        return button;
    }

    private Button navButton(String label, View.OnClickListener listener) {
        Button button = secondaryButton(label, listener);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1f);
        lp.setMargins(dp(2), 0, dp(2), 0);
        button.setLayoutParams(lp);
        return button;
    }

    private LinearLayout card() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(14), dp(12), dp(14), dp(12));
        card.setBackground(rounded(SURFACE, dp(8), LINE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(8), 0, dp(8));
        card.setLayoutParams(lp);
        return card;
    }

    private LinearLayout emptyState(String message) {
        LinearLayout empty = card();
        empty.setBackground(rounded(SOFT_GREEN, dp(8), 0));
        empty.addView(text(message, 15, GREEN, false));
        return empty;
    }

    private LinearLayout row() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(0, dp(4), 0, dp(4));
        return row;
    }

    private void section(String label) {
        TextView section = text(label, 13, MUTED, true);
        section.setPadding(0, dp(16), 0, dp(4));
        root.addView(section);
    }

    private GradientDrawable rounded(int color, int radius, int strokeColor) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(radius);
        if (strokeColor != 0) drawable.setStroke(dp(1), strokeColor);
        return drawable;
    }

    private void hideKeyboard(View view) {
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(view.getWindowToken(), 0);
    }

    private int dp(int value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private String readableBytes(long bytes) {
        if (bytes >= 1024L * 1024L) return (bytes / (1024L * 1024L)) + " MB";
        if (bytes >= 1024L) return (bytes / 1024L) + " KB";
        return bytes + " B";
    }

    static class FileInfo {
        final String displayName;
        final long size;
        final String mimeType;
        FileInfo(String displayName, long size, String mimeType) {
            this.displayName = displayName;
            this.size = size;
            this.mimeType = mimeType;
        }
    }

    static class Transcript {
        String id;
        String title;
        String text;
        String engine;
        String meta;
        String createdAt;
    }

    static class Db extends SQLiteOpenHelper {
        Db(Context context) {
            super(context, "audio_transcriber.db", null, 1);
        }

        @Override public void onCreate(SQLiteDatabase db) {
            db.execSQL("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)");
            db.execSQL("CREATE TABLE transcripts (id TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, engine TEXT NOT NULL, meta TEXT, created_at TEXT NOT NULL)");
        }

        @Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {}

        String now() {
            SimpleDateFormat format = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss 'UTC'", Locale.US);
            format.setTimeZone(TimeZone.getTimeZone("UTC"));
            return format.format(new Date());
        }

        String setting(String key, String fallback) {
            Cursor cursor = getReadableDatabase().rawQuery("SELECT value FROM settings WHERE key=?", new String[]{key});
            try {
                return cursor.moveToFirst() ? cursor.getString(0) : fallback;
            } finally {
                cursor.close();
            }
        }

        void setSetting(String key, String value) {
            ContentValues values = new ContentValues();
            values.put("key", key);
            values.put("value", value == null ? "" : value);
            values.put("updated_at", now());
            getWritableDatabase().insertWithOnConflict("settings", null, values, SQLiteDatabase.CONFLICT_REPLACE);
        }

        String saveTranscript(String title, String text, String engine, String meta) {
            String id = System.currentTimeMillis() + "-" + UUID.randomUUID().toString();
            ContentValues values = new ContentValues();
            values.put("id", id);
            values.put("title", TextUtils.isEmpty(title) ? "Untitled audio" : title);
            values.put("text", text);
            values.put("engine", engine);
            values.put("meta", meta);
            values.put("created_at", now());
            getWritableDatabase().insert("transcripts", null, values);
            return id;
        }

        ArrayList<Transcript> transcripts(int limit) {
            ArrayList<Transcript> out = new ArrayList<>();
            Cursor cursor = getReadableDatabase().rawQuery(
                "SELECT id,title,text,engine,meta,created_at FROM transcripts ORDER BY created_at DESC LIMIT " + Math.max(1, limit),
                null
            );
            try {
                while (cursor.moveToNext()) out.add(readTranscript(cursor));
            } finally {
                cursor.close();
            }
            return out;
        }

        Transcript transcript(String id) {
            Cursor cursor = getReadableDatabase().rawQuery(
                "SELECT id,title,text,engine,meta,created_at FROM transcripts WHERE id=?",
                new String[]{id}
            );
            try {
                return cursor.moveToFirst() ? readTranscript(cursor) : null;
            } finally {
                cursor.close();
            }
        }

        Transcript readTranscript(Cursor cursor) {
            Transcript transcript = new Transcript();
            transcript.id = cursor.getString(0);
            transcript.title = cursor.getString(1);
            transcript.text = cursor.getString(2);
            transcript.engine = cursor.getString(3);
            transcript.meta = cursor.getString(4);
            transcript.createdAt = cursor.getString(5);
            return transcript;
        }

        void deleteTranscript(String id) {
            getWritableDatabase().delete("transcripts", "id=?", new String[]{id});
        }

        void deleteAll() {
            getWritableDatabase().delete("transcripts", null, null);
        }

        int countTranscripts() {
            Cursor cursor = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM transcripts", null);
            try {
                cursor.moveToFirst();
                return cursor.getInt(0);
            } finally {
                cursor.close();
            }
        }
    }
}
