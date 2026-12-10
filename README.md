# Wallpaper Explorer

A small Flask web app for browsing Wallpaper Engine Workshop (Steam App ID 431960).

## Run locally

```bash
python -m venv .venv
# Windows PowerShell:
.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:10000.

## Deploy

The repository includes a Render Blueprint (`render.yaml`). Connect the repository to Render and apply the Blueprint, or create a Python web service with:

- Build: `pip install -r requirements.txt`
- Start: `gunicorn app:app`
- Health check: `/health`

## Notes

The app reads Workshop item IDs from Steam's public browse page and fetches metadata using Steam's public GetPublishedFileDetails endpoint. Steam can change its page markup or rate-limit requests, so the catalogue endpoint may occasionally need maintenance. Preview media is whatever Steam exposes as `preview_url`; animated GIFs remain animated, but Steam does not provide a guaranteed playable video file for every item.
