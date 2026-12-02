# PRIME GHOST UPLOADER

Telegram batch uploader based on the original VIZIP project.

## Hosting start command

```bash
python3 main.py
```

`python3 app.py` and `python3 run.py` are also supported as compatibility entry points.
The bot runs in the foreground so hosting logs show the Telegram/Pyrogram startup and crash tracebacks.


## Teachx/Appx video-details links

Links ending in `get/fetchVideoDetailsById` are resolved as metadata API requests before the video downloader runs. If the platform requires a signed-in Appx session, configure these hosting environment variables using your own authorized account session:

- `APPX_AUTH_TOKEN`
- `APPX_USER_ID`

If the endpoint returns HTTP 401/403, a valid session is required. HTTP 429 is reported as rate limiting; the bot does not rotate IPs or attempt to bypass platform limits.
