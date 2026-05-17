# WAMP Bridge

Use WAMP as the stable front door and keep Parakeet/Whisper local to this Windows machine.

Recommended flow:

```text
Android app -> WAMP Apache -> http://127.0.0.1:8765 -> Parakeet/Whisper
```

## Recommended: Apache Reverse Proxy

Use `apache-audio-transcriber-proxy.conf`.

The Android app server URL should be:

```text
http://your-wamp-host/audio-transcriber
```

This is the best option because Apache streams the upload directly to the local transcription service.

## Fallback: PHP Relay

If Apache proxy modules are not available, copy the `php-relay` folder into your WAMP web root as `audio-transcriber`.

The Android app server URL should still be:

```text
http://your-wamp-host/audio-transcriber
```

If you set `TRANSCRIBER_TOKEN` in `php-relay/config.php`, set the same value in the Android app's Relay token setting.

Large uploads through PHP may require increasing WAMP/PHP settings:

```ini
upload_max_filesize = 2048M
post_max_size = 2048M
max_execution_time = 3600
memory_limit = 2048M
```
