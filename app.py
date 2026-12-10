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


def fetch_ids(page, search, sort, required_tags=None, excluded_tags=None):
    # Steam's Workshop browse endpoint accepts repeated requiredtags[] and
    # excludedtags[] parameters. Keep them as repeated query parameters.
    params = [
        ("appid", APP_ID),
        ("searchtext", search),
        ("p", page),
        ("browsesort", sort),
        ("section", "readytouseitems"),
    ]
    for tag in required_tags or []:
        params.append(("requiredtags[]", tag))
    for tag in excluded_tags or []:
        params.append(("excludedtags[]", tag))
    response = SESSION.get(BASE, params=params, timeout=18)
    response.raise_for_status()
    app.logger.info("Steam Workshop browse: status=%s url=%s bytes=%s", response.status_code, response.url, len(response.text))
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
    return list(dict.fromkeys(found))[:30]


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
    allowed_sorts = {"trend", "mostrecent", "lastupdated", "totaluniquesubscribers", "toprated"}
    if sort not in allowed_sorts:
        sort = "trend"

    # Wallpaper Engine / Steam Workshop filter labels mapped to Steam tags.
    allowed_tags = {
        "Scene", "Video", "Web", "Application",
        "Abstract", "Animal", "Anime", "Cartoon", "CGI", "Cyberpunk",
        "Fantasy", "Game", "Girls", "Guys", "Landscape", "Medieval",
        "Memes", "MMD", "Music", "Nature", "Pixel art", "Relaxing",
        "Retro", "Sci-Fi", "Sports", "Technology", "Television",
        "Vehicle", "Unspecified",
        "Approved", "Audio responsive", "Customizable",
        "Widescreen", "Ultrawide", "Dual monitor", "Triple monitor",
        "Portrait", "Other resolution", "Dynamic resolution",
        "1280 x 720", "1366 x 768", "1920 x 1080", "2560 x 1440",
        "3840 x 2160", "3440 x 1440", "5120 x 1440", "1080 x 1920",
    }
    required_tags = [t for t in request.args.getlist("required") if t in allowed_tags]
    if request.args.get("tagmode") == "none":
        excluded_tags = [t for t in ("Abstract", "Animal", "Anime", "Cartoon", "CGI", "Cyberpunk", "Fantasy", "Game", "Girls", "Guys", "Landscape", "Medieval", "Memes", "MMD", "Music", "Nature", "Pixel art", "Relaxing", "Retro", "Sci-Fi", "Sports", "Technology", "Television", "Vehicle", "Unspecified")]
    else:
        excluded_tags = []
    # The default age selection is G only. PG-13 and R content are excluded
    # unless explicitly enabled in the age filter.
    age_allowed = set(request.args.getlist("age"))
    # Mature content remains excluded.
    excluded_tags.append("Mature")
    for rating in ("General", "Questionable"):
        if rating not in age_allowed:
            excluded_tags.append(rating)
    # The Type section is an allow-list: unchecked types are excluded.
    selected_types = set(request.args.getlist("type"))
    for item_type in ("Scene", "Video", "Web", "Application"):
        if item_type not in selected_types:
            excluded_tags.append(item_type)

    required_tags = list(dict.fromkeys(required_tags))
    excluded_tags = [t for t in dict.fromkeys(excluded_tags) if t not in required_tags]
    key = (page, search.lower(), sort, tuple(required_tags), tuple(excluded_tags))
    result = cached(key)
    if result is not None:
        return jsonify(result)
    try:
        ids = fetch_ids(page, search, sort, required_tags, excluded_tags)
        if not ids:
            return jsonify({"items": [], "page": page, "count": 0, "has_more": False})
        items = fetch_details(ids)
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
