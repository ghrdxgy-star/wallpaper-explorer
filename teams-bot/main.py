import asyncio
import base64
import html
import io
import os
import re
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from openai import OpenAI
from PIL import Image
from microsoft_teams.api import Attachment, MessageActivity, MessageActivityInput, TypingActivityInput
from microsoft_teams.apps import ActivityContext, App, FastAPIAdapter

load_dotenv()

# Teams SDK handles Teams activity authentication and routing.
http_app = FastAPI()
adapter = FastAPIAdapter(app=http_app)
teams_app = App(http_server_adapter=adapter)

# Avoid duplicate image jobs if Teams retries a slow activity.
_seen_activity_ids: set[str] = set()
_seen_lock = asyncio.Lock()


def extract_flow_prompt(message_text: str) -> str | None:
    text = html.unescape(message_text or "")
    text = re.sub(r"</?at[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    match = re.search(r"^\s*@?Flow\b\s*[:,\-]?\s*(.+)$", text, re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    prompt = match.group(1).strip()
    if not prompt or len(prompt) > 4000:
        return None
    return prompt


def create_image_data_uri(prompt: str) -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is missing in the service environment")

    model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1")
    client = OpenAI(api_key=api_key)
    result = client.images.generate(
        model=model,
        prompt=prompt,
        size="1024x1024",
        quality="medium",
        output_format="png",
    )
    encoded = result.data[0].b64_json
    if not encoded:
        raise RuntimeError("The image provider returned no image data")

    raw = base64.b64decode(encoded)
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    image.thumbnail((1024, 1024))

    # Teams inline images are limited to 1 MB. JPEG quality is reduced if needed.
    for quality in (88, 82, 76, 70, 64):
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=quality, optimize=True)
        data = output.getvalue()
        if len(data) <= 900_000:
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")

    raise RuntimeError("Generated image could not be compressed below the Teams 1 MB limit")


@teams_app.on_message
async def handle_message(ctx: ActivityContext[MessageActivity]) -> None:
    prompt = extract_flow_prompt(ctx.activity.text or "")
    if not prompt:
        return

    activity_id = str(ctx.activity.id or "")
    if activity_id:
        async with _seen_lock:
            if activity_id in _seen_activity_ids:
                return
            _seen_activity_ids.add(activity_id)

    try:
        await ctx.send(TypingActivityInput())
        image_uri = await asyncio.to_thread(create_image_data_uri, prompt)
        attachment = Attachment(
            content_type="image/jpeg",
            content_url=image_uri,
            name="flow-image.jpg",
        )
        await ctx.send(
            MessageActivityInput(text="Her er bildet ditt:").add_attachments(attachment)
        )
    except Exception:
        # Keep credentials and provider details out of the chat response.
        print("Flow image request failed", flush=True)
        await ctx.send("Jeg klarte ikke å lage bildet denne gangen. Prøv igjen litt senere.")


@http_app.get("/")
async def health():
    return {"service": "Flow Teams image bot", "status": "ready"}


async def main() -> None:
    await teams_app.initialize()
    import uvicorn
    config = uvicorn.Config(http_app, host="0.0.0.0", port=int(os.getenv("PORT", "3978")))
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
