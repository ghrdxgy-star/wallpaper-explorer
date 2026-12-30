import base64
import os
import re
import uuid
from pathlib import Path

from flask import Flask, jsonify, request, send_file, abort
from openai import OpenAI

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/tmp/tiktok-bot-media"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def authorized():
    expected = os.environ.get("BOT_API_SECRET")
    supplied = request.headers.get("X-Bot-Secret", "")
    return bool(expected and supplied and supplied == expected)


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home():
    return jsonify({
        "service": "TikTok Image Bot API",
        "status": "online",
        "endpoints": ["/health", "/api/generate", "/api/publish-image"],
    })


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.post("/api/generate")
def generate_image():
    if not authorized():
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return jsonify({"error": "prompt must be a string"}), 400

    prompt = prompt.strip()
    if not prompt:
        return jsonify({"error": "prompt cannot be empty"}), 400
    if len(prompt) > 4000:
        return jsonify({"error": "prompt is too long (max 4000 characters)"}), 400

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return jsonify({"error": "OPENAI_API_KEY is not configured"}), 503

    model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
    try:
        client = OpenAI(api_key=api_key)
        result = client.images.generate(
            model=model,
            prompt=prompt,
            size="1024x1024",
            quality="medium",
            output_format="png",
        )
        image_b64 = result.data[0].b64_json
        if not image_b64:
            app.logger.error("Image API returned no image data")
            return jsonify({"error": "Image provider returned no image"}), 502

        image_bytes = base64.b64decode(image_b64, validate=True)
        return jsonify({
            "mime_type": "image/png",
            "image_base64": base64.b64encode(image_bytes).decode("ascii"),
            "model": model,
        })
    except Exception as exc:
        app.logger.exception("Image generation failed")
        return jsonify({
            "error": "Image generation failed",
            "detail": str(exc)[:300],
        }), 502


@app.post("/api/publish-image")
def publish_image():
    """Store a generated PNG briefly so TikUltra can fetch it using image_url."""
    if not authorized():
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    image_b64 = payload.get("image_base64")
    if not isinstance(image_b64, str) or not image_b64:
        return jsonify({"error": "image_base64 must be a non-empty string"}), 400

    try:
        image_bytes = base64.b64decode(image_b64, validate=True)
    except Exception:
        return jsonify({"error": "invalid base64 image"}), 400

    if len(image_bytes) > 10 * 1024 * 1024:
        return jsonify({"error": "image exceeds 10 MB"}), 413
    if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return jsonify({"error": "only PNG images are accepted"}), 400

    image_id = uuid.uuid4().hex
    path = MEDIA_DIR / f"{image_id}.png"
    path.write_bytes(image_bytes)

    base_url = os.environ.get("PUBLIC_BASE_URL", "https://wallpaper-explorer.onrender.com").rstrip("/")
    return jsonify({
        "image_url": f"{base_url}/media/{image_id}.png",
        "expires_after_minutes": 60,
    })


@app.get("/media/<image_id>.png")
def get_media(image_id):
    if not re.fullmatch(r"[0-9a-f]{32}", image_id):
        abort(404)
    path = MEDIA_DIR / f"{image_id}.png"
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype="image/png", conditional=True, max_age=3600)
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
