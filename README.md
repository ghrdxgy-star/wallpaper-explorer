# TikTok Image Bot API

Cloud backend for a TikTok group-chat image bot. The image-generation endpoint uses the official OpenAI Images API.

## Endpoints

- `GET /` — service status and endpoint list
- `GET /health` — Render health check
- `POST /api/generate` — generate an image from a prompt

### Generate an image

Send JSON to `/api/generate` with the secret header:

```http
POST /api/generate
Content-Type: application/json
X-Bot-Secret: YOUR_BOT_API_SECRET

{"prompt":"A small red fox reading a book in a cozy library, detailed digital illustration"}
```

The response contains `mime_type` and `image_base64`. Decode the base64 field to obtain the PNG bytes for upload to the chat provider.

## Render configuration

- Runtime: Python
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app`
- Health check path: `/health`

Set these environment variables in Render:

- `OPENAI_API_KEY` — API key for the OpenAI Images API
- `BOT_API_SECRET` — a long random secret used by the bot integration
- `OPENAI_IMAGE_MODEL` — optional; defaults to `gpt-image-2.5-flare`

Never put API keys or secrets in GitHub source code.

## Integration status

The image-generation backend is implemented. The TikTok group-chat adapter is a separate integration step and must use a supported TikTok/TikUltra interface. No TikTok login password, session cookie, or API secret is stored in this repository.
