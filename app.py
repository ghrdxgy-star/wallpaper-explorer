import base64
import os
import re

from flask import Flask, jsonify, request
from openai import OpenAI

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024


def authorized():
    expected = os.environ.get("BOT_API_SECRET")
    if not expected:
        return False
    supplied = request.headers.get("X-Bot-Secret", "")
    return bool(supplied) and supplied == expected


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
        "endpoints": ["/health", "/api/generate"],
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

        # Validate that the provider returned decodable base64 before forwarding.
        image_bytes = base64.b64decode(image_b64, validate=True)
        return jsonify({
            "mime_type": "image/png",
            "image_base64": base64.b64encode(image_bytes).decode("ascii"),
            "model": model,
        })
    except Exception as exc:
        app.logger.exception("Image generation failed")
        # Do not expose provider response bodies, credentials, or internal details.
        return jsonify({
            "error": "Image generation failed",
            "detail": str(exc)[:300],
        }), 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
