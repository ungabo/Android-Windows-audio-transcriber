# Audio Transcriber

Android app plus Windows LAN transcription service.

## Outputs

- APK: `D:\__MY APPS\audio transcriber\dist\audio-transcriber-debug.apk`
- Windows service: `D:\__MY APPS\audio transcriber\windows-service\transcribe_server.py`
- Start script: `D:\__MY APPS\audio transcriber\windows-service\start-server.ps1`

## Start The Windows Service

From PowerShell:

```powershell
cd "D:\__MY APPS\audio transcriber\windows-service"
.\start-server.ps1
```

The service prints URLs like:

```text
http://10.0.0.211:8765
http://127.0.0.1:8765
```

Use the LAN URL in the Android app settings. The current APK default is:

```text
http://10.0.0.211:8765
```

If Windows Firewall blocks the phone, allow Python on private networks or add an inbound rule for TCP port `8765`.

## Stable WAMP Bridge

For the most stable phone connection, let WAMP be the URL the Android app talks to and let WAMP forward requests to the local transcription service:

```text
Android app -> WAMP -> http://127.0.0.1:8765 -> Parakeet/Whisper
```

Recommended Android app server URL:

```text
http://your-wamp-host/audio-transcriber
```

Bridge files are in:

```text
D:\__MY APPS\audio transcriber\windows-service\wamp-bridge
```

Use `apache-audio-transcriber-proxy.conf` when WAMP Apache proxy modules are available. Use `php-relay` as a fallback if you need a drop-in WAMP web folder.

To make the local Parakeet/Whisper server come back after reboot/logon:

```powershell
cd "D:\__MY APPS\audio transcriber\windows-service"
.\install-startup-task.ps1
```

The installer creates a hidden Startup watchdog shortcut. After Windows login, it checks once per minute and starts the local transcription server on `127.0.0.1:8765` if it is not already running. That local address is intended to be reached through WAMP instead of directly from the phone.

## Install The APK

With ADB:

```powershell
adb install -r "D:\__MY APPS\audio transcriber\dist\audio-transcriber-debug.apk"
```

Or copy the APK to the phone and open it there.

To rebuild the APK locally:

```powershell
cd "D:\__MY APPS\audio transcriber\android"
.\build-debug.ps1
```

## How It Works

1. The app opens Android's file picker for an audio file.
2. The app streams the selected audio to `POST /api/jobs?engine=...`.
3. The service returns a `job_id` immediately after upload.
4. The app polls `GET /api/jobs/{job_id}` every few seconds for `progress`, `stage`, and partial `text`.
5. The Windows service writes the upload to a temporary request folder.
6. FFmpeg converts it to low-fidelity mono 16 kHz WAV.
7. Whisper, Parakeet, Auto, or Compare runs locally.
8. The service returns final JSON transcript text through the job status endpoint.
9. The temporary request folder is deleted.
10. The app saves only transcript text in its local SQLite database.

The Android app does not save audio files. The Windows service does not save uploaded audio or transcript results beyond the active request temp folder.

Whisper reports progress while it runs and returns text at completion. Parakeet reports progress and writes partial transcript text after each audio chunk, so the Android app can start showing readable text before the full job is complete.

## Engines

- `Parakeet`: uses the existing CUDA-capable runtime at `C:\Users\Gabe\Documents\Codex\2026-05-08\podcast ad remover\parakeet-runtime\Scripts\python.exe`
- `Whisper`: uses the existing `whisper-cli.exe` and `ggml-base.bin` model from `C:\Users\Gabe\Documents\Codex\2026-05-08\podcast ad remover\tools`
- `Compare`: runs both on the same uploaded file and saves the faster successful result.
- `Auto`: tries Parakeet first when available, falling back to Whisper if needed.

## Smoke Test Results

Test file: `serpent-parakeet-test.mp3`

- Whisper: succeeded, about `2.5s`, 35 words.
- Parakeet: succeeded, about `76.6s`, 33 words. This short sample is dominated by Parakeet model startup time.

## Useful URLs

- Health: `GET http://10.0.0.211:8765/api/health`
- Create async job: `POST http://10.0.0.211:8765/api/jobs?engine=whisper`
- Poll async job: `GET http://10.0.0.211:8765/api/jobs/{job_id}`
- Blocking compatibility endpoint: `POST http://10.0.0.211:8765/api/transcribe?engine=whisper`
- Transcribe with compare: `POST http://10.0.0.211:8765/api/jobs?engine=compare`
