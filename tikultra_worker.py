"""One-shot TikUltra group-chat poller for a Render Cron Job.

Required environment variables:
  TIKULTRA_API_KEY
  TIKULTRA_ACCOUNT_ID
  TIKULTRA_GROUP_ID
  OPENAI_API_KEY
  BOT_API_SECRET
Optional:
  OPENAI_IMAGE_MODEL (defaults to gpt-image-2.5-flare)
  IMAGE_BACKEND_URL (defaults to https://wallpaper-explorer.onrender.com)
  TIKULTRA_SELF_UID (ignore messages sent by the connected account)
  MAX_MESSAGES_PER_RUN (defaults to 3)
"""
import base64
import json
import os
import re
import sys
import time

import requests
from openai import OpenAI

TIKULTRA_BASE = "https://api.tikultra.com"
IMAGE_BACKEND = os.environ.get(
    "IMAGE_BACKEND_URL", "https://wallpaper-explorer.onrender.com"
).rstrip("/")
TIMEOUT = 90


def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def tikultra(method, path, *, params=None, body=None):
    response = requests.request(
        method,
        TIKULTRA_BASE + path,
        headers={"x-api-key": required("TIKULTRA_API_KEY")},
        params=params,
        json=body,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    if isinstance(data, dict) and data.get("status_code", 0) not in (0, None):
        raise RuntimeError(f"TikUltra returned status_code={data.get('status_code')}")
    return data


def generate(prompt):
    client = OpenAI(api_key=required("OPENAI_API_KEY"))
    model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
    result = client.images.generate(
        model=model,
        prompt=prompt,
        size="1024x1024",
        quality="medium",
        output_format="png",
    )
    image_b64 = result.data[0].b64_json
    if not image_b64:
        raise RuntimeError("Image generation returned no image")
    return image_b64


def publish_image(image_b64):
    response = requests.post(
        IMAGE_BACKEND + "/api/publish-image",
        headers={"X-Bot-Secret": required("BOT_API_SECRET")},
        json={"image_base64": image_b64},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    image_url = data.get("image_url")
    if not image_url:
        raise RuntimeError("Image backend did not return image_url")
    return image_url


def extract_prompt(message_text):
    match = re.search(r"@Flow\b\s*[:,\-]?\s*(.+)", message_text or "", re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    prompt = match.group(1).strip()
    return prompt[:4000] if prompt else None


def process_message(item, account_id, group_id, self_uid):
    conversation_id = item.get("conversation_id", "")
    message_id = str(item.get("message_id") or item.get("server_message_id") or "")
    sender_uid = str(item.get("sender_uid") or "")
    text = item.get("text", "")

    if not message_id or conversation_id != group_id:
        return False
    if self_uid and sender_uid == self_uid:
        return False
    if item.get("type") not in (None, "text") and item.get("msg_type") not in (None, 7):
        return False

    prompt = extract_prompt(text)
    if not prompt:
        return False

    print(f"Processing @Flow request message_id={message_id}", flush=True)
    image_b64 = generate(prompt)
    image_url = publish_image(image_b64)

    sent = tikultra(
        "POST",
        "/v1/account/dm/send-image",
        body={
            "account_id": account_id,
            "conversation_id": conversation_id,
            "image_url": image_url,
        },
    )
    if sent.get("status") not in (None, "sent") and sent.get("status_code") != 0:
        raise RuntimeError("TikUltra did not confirm image delivery")

    # Acknowledge this exact message after successful image delivery.
    tikultra(
        "POST",
        "/v1/account/dm/ack",
        body={
            "account_id": account_id,
            "messages": json.dumps([{"server_message_id": message_id}]),
            "scene": "pull",
        },
    )
    print(f"Image sent for message_id={message_id}", flush=True)
    return True


def main():
    account_id = required("TIKULTRA_ACCOUNT_ID")
    group_id = required("TIKULTRA_GROUP_ID")
    self_uid = os.environ.get("TIKULTRA_SELF_UID", "").strip()
    max_messages = max(1, min(int(os.environ.get("MAX_MESSAGES_PER_RUN", "3")), 10))

    inbox = tikultra(
        "GET",
        "/v1/account/dm/inbox",
        params={"account_id": account_id, "count": 50},
    )
    items = inbox.get("items") or []
    processed = 0

    # Newest-first inboxes are reversed so older requests are handled first.
    for item in reversed(items):
        if processed >= max_messages:
            break
        if item.get("conversation_id") != group_id:
            continue
        if not extract_prompt(item.get("text", "")):
            continue
        if process_message(item, account_id, group_id, self_uid):
            processed += 1

    if processed:
        tikultra(
            "POST",
            "/v1/account/dm/conversation/read",
            body={"account_id": account_id, "conversation_id": group_id},
        )
    print(json.dumps({"checked": len(items), "generated": processed}), flush=True)


if __name__ == "__main__":
    main()
