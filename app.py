import os
import re
import time
from urllib.parse import urlencode

import requests
from flask import Flask, jsonify, render_template, request, Response

app = Flask(__name__)


@app.after_request
def add_cors_headers(response):
    # Allow the GitHub Pages frontend to call this Render API.
    response.headers["Access-Control-Allow-Origin"] = "https://ghrdxgy-star.github.io"
    response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response
APP_ID = "431960"  # Wallpaper Engine Workshop
BASE = "https://steamcommunity.com/workshop/browse/"
DETAILS = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; WallpaperExplorer/1.0)"})
CACHE = {}
CACHE_TTL = 180


def cached(key):
    item = CACHE.get(key)
    if item and time.time() - item[0] < CACHE_TTL:
        return item[1]
    return None


def store(key, value):
    CACHE[key] = (time.time(), value)


def fetch_ids(page, search, sort, wallpaper_type="", tag_filters=None):
    params = {
        "appid": APP_ID,
        "searchtext": search,
        "p": page,
        "browsesort": sort,
        "section": "readytouseitems",
    }
    if wallpaper_type:
        params["requiredtags[]"] = wallpaper_type
    if tag_filters:
        params["requiredtags[]"] = [*([wallpaper_type] if wallpaper_type else []), *tag_filters]
        if not wallpaper_type:
            params["requiredtags[]"] = tag_filters
    response = SESSION.get(BASE, params=params, timeout=18)
    response.raise_for_status()
    app.logger.info("Steam Workshop browse: status=%s url=%s bytes=%s content_type=%s", response.status_code, response.url, len(response.text), response.headers.get("content-type"))
    app.logger.info("Steam Workshop HTML sample: %r", response.text[:1200])
    # Steam changes its Workshop markup periodically. Accept common
    # data attributes, embedded JSON fields, and item-detail links.
    patterns = [
        r'data-publishedfileid\s*=\s*["\'](\d{5,})',
        r'publishedfileid["\'\s:=]+(\d{5,})',
        r'"publishedfileid"\s*:\s*"?([0-9]{5,})',
        r'/sharedfiles/filedetails/\?id=(\d{5,})',
        r'/filedetails/\?id=(\d{5,})',
    ]
    found = []
    for pattern in patterns:
        found.extend(re.findall(pattern, response.text, flags=re.IGNORECASE))
    ids = list(dict.fromkeys(found))
    app.logger.info("Workshop parser found %s IDs from %s bytes of Steam HTML", len(ids), len(response.text))
    return ids[:30]


def fetch_details(ids):
    if not ids:
        return []
    data = {"itemcount": len(ids)}
    for index, item_id in enumerate(ids):
        data[f"publishedfileids[{index}]"] = item_id
    response = SESSION.post(DETAILS, data=data, timeout=20)
    response.raise_for_status()
    items = response.json().get("response", {}).get("publishedfiledetails", [])
    result = []
    for item in items:
        if item.get("result") != 1:
            continue
        result.append({
            "id": str(item.get("publishedfileid", "")),
            "title": item.get("title") or "Untitled wallpaper",
            "description": item.get("description") or "",
            "preview": item.get("preview_url") or "",
            # Steam's original Workshop file URL, when publicly available.
            "file_url": item.get("file_url") or "",
            "filename": item.get("filename") or "",
            "views": item.get("views", 0),
            "subscriptions": item.get("subscriptions", 0),
            "favorites": item.get(" favorited", item.get("favorited", 0)),
            "file_size": item.get("file_size", 0),
            "tags": [tag.get("tag") for tag in item.get("tags", []) if tag.get("tag")],
            "age_flags": {"sex": bool(item.get("maybe_inappropriate_sex", False)), "violence": bool(item.get("maybe_inappropriate_violence", False))},
            "url": f"https://steamcommunity.com/sharedfiles/filedetails/?id={item.get('publishedfileid')}",
            "created": item.get("time_created", 0),
            "updated": item.get("time_updated", 0),
        })
    return result


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/wallpapers")
def wallpapers():
    page = max(1, min(int(request.args.get("page", 1)), 100))
    search = request.args.get("search", "").strip()[:100]
    sort = request.args.get("sort", "trend")
    wallpaper_type = request.args.get("type", "").strip()[:40]
    tag_filters = [t.strip()[:40] for t in request.args.get("tags", "").split(",") if t.strip()][:5]
    age_filter = request.args.get("age", "13").strip()
    if age_filter not in {"all", "13"}:
        age_filter = "13"
    allowed_types = {"Video", "Scene", "Web", "Application", "Audio responsive"}
    if wallpaper_type not in allowed_types:
        wallpaper_type = ""
    allowed = {"trend", "mostrecent", "lastupdated", "totaluniquesubscribers", "totalvotes"}
    if sort not in allowed:
        sort = "trend"
    key = (page, search.lower(), sort, wallpaper_type, tuple(t.lower() for t in tag_filters), age_filter)
    result = cached(key)
    if result is not None:
        return jsonify(result)
    try:
        ids = fetch_ids(page, search, sort, wallpaper_type, tag_filters)
        items = fetch_details(ids)
        # Steam only exposes limited mature-content flags through this endpoint.
        # Apply a conservative filter using the available flags and creator tags.
        if age_filter == "all":
            def flagged(item):
                flags = item.get("age_flags", {})
                labels = {str(tag).strip().lower() for tag in item.get("tags", [])}
                return (flags.get("sex") or flags.get("violence")
                        or bool(labels & {"mature", "adult", "18+", "nsfw"}))
            items = [item for item in items if not flagged(item)]
        else:
            def adult_flagged(item):
                flags = item.get("age_flags", {})
                labels = {str(tag).strip().lower() for tag in item.get("tags", [])}
                return flags.get("sex") or bool(labels & {"adult", "18+", "nsfw"})
            items = [item for item in items if not adult_flagged(item)]
        if not ids:
            app.logger.warning("Steam returned no recognizable Workshop IDs for search=%r page=%s", search, page)
            return jsonify({"error": "Steam-søket ga ingen lesbare Workshop-ID-er. Steam kan ha endret sidens HTML eller blokkert forespørselen."}), 502
        result = {"items": items, "page": page, "count": len(items), "has_more": len(ids) >= 25}
        store(key, result)
        return jsonify(result)
    except requests.RequestException as exc:
        return jsonify({"error": "Steam Workshop svarer ikke akkurat nå. Prøv igjen om litt.", "detail": str(exc)}), 502
    except Exception:
        app.logger.exception("Workshop request failed")
        return jsonify({"error": "Kunne ikke hente Wallpaper Engine-elementer fra Steam."}), 502




@app.get("/api/preview")
def preview():
    """Proxy public Steam preview images."""
    from urllib.parse import urlparse

    image_url = request.args.get("url", "")
    parsed = urlparse(image_url)
    allowed = ("steamusercontent.com", "steamstatic.com", "akamaihd.net", "steamcontent.com")
    if parsed.scheme != "https" or not any(
        parsed.hostname == domain or (parsed.hostname or "").endswith("." + domain)
        for domain in allowed
    ):
        return jsonify({"error": "Ugyldig Steam-bildeadresse."}), 400
    try:
        upstream = SESSION.get(image_url, timeout=30, stream=True)
        final_host = urlparse(upstream.url).hostname or ""
        if not any(final_host == d or final_host.endswith("." + d) for d in allowed):
            upstream.close()
            return jsonify({"error": "Ugyldig videresending fra bildekilden."}), 400
        upstream.raise_for_status()
        content_type = upstream.headers.get("content-type", "image/jpeg")
        if not content_type.startswith("image/"):
            upstream.close()
            return jsonify({"error": "Steam returnerte ikke et bilde."}), 502
        body = upstream.content
        upstream.close()
        response = Response(body, content_type=content_type)
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response
    except requests.RequestException as exc:
        app.logger.warning("Preview proxy failed: %s", exc)
        return jsonify({"error": "Kunne ikke hente forhåndsvisningen fra Steam."}), 502


@app.get("/api/video")
def video():
    """Stream a public Steam-hosted video and preserve HTTP byte-range requests."""
    from urllib.parse import urlparse

    video_url = request.args.get("url", "")
    parsed = urlparse(video_url)
    allowed = ("steamusercontent.com", "steamstatic.com", "akamaihd.net", "steamcontent.com")
    if parsed.scheme != "https" or not any(
        parsed.hostname == domain or (parsed.hostname or "").endswith("." + domain)
        for domain in allowed
    ):
        return jsonify({"error": "Ugyldig Steam-videoadresse."}), 400

    headers = {}
    if request.headers.get("Range"):
        headers["Range"] = request.headers["Range"]
    try:
        upstream = SESSION.get(video_url, headers=headers, timeout=60, stream=True)
        final_host = urlparse(upstream.url).hostname or ""
        if not any(final_host == d or final_host.endswith("." + d) for d in allowed):
            upstream.close()
            return jsonify({"error": "Ugyldig videresending fra videokilden."}), 400
        if upstream.status_code not in (200, 206):
            status = upstream.status_code
            upstream.close()
            return jsonify({"error": "Steam kunne ikke levere videofilen.", "upstream_status": status}), 502

        content_type = upstream.headers.get("Content-Type", "application/octet-stream")
        response_headers = {"Accept-Ranges": upstream.headers.get("Accept-Ranges", "bytes")}
        for name in ("Content-Length", "Content-Range", "Last-Modified", "ETag"):
            if upstream.headers.get(name):
                response_headers[name] = upstream.headers[name]

        def generate():
            try:
                for chunk in upstream.iter_content(chunk_size=256 * 1024):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        response = Response(generate(), status=upstream.status_code, content_type=content_type)
        for name, value in response_headers.items():
            response.headers[name] = value
        response.headers["Cache-Control"] = "no-store"
        return response
    except requests.RequestException as exc:
        app.logger.warning("Video proxy failed: %s", exc)
        return jsonify({"error": "Kunne ikke hente videoen fra Steam."}), 502


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
