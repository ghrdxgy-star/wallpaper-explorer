import os
import re
import time
from itertools import product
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


def filter_workshop_items(items):
    """Apply Wallpaper Engine-style filters to the Steam details for each item.

    Choices within a filter group are OR; different groups are AND.
    Steam's public browse page does not consistently apply every exclusion,
    so these checks are done against the actual tags returned for each item.
    """
    selected_age = set(request.args.getlist("age"))
    selected_types = set(request.args.getlist("type"))
    selected_genres = set(request.args.getlist("genre"))
    selected_resolutions = set(request.args.getlist("resolution"))

    all_types = {"Scene", "Video", "Web", "Application"}
    # Only safe ratings are supported; Mature items are always excluded.
    all_age = {"General", "Questionable"}
    all_genres = {
        "Abstract", "Animal", "Anime", "Cartoon", "CGI", "Cyberpunk",
        "Fantasy", "Game", "Girls", "Guys", "Landscape", "Medieval",
        "Memes", "MMD", "Music", "Nature", "Pixel art", "Relaxing",
        "Retro", "Sci-Fi", "Sports", "Technology", "Television",
        "Vehicle", "Unspecified",
    }
    all_resolutions = {
        "1280 x 720", "1366 x 768", "1920 x 1080", "2560 x 1440",
        "3840 x 2160", "3440 x 1440", "5120 x 1440", "1080 x 1920",
        "Other resolution",
    }

    # Ignore unknown values supplied by the browser.
    selected_age &= all_age
    selected_types &= all_types
    selected_genres &= all_genres
    selected_resolutions &= all_resolutions

    filtered = []
    for item in items:
        tags = set(item.get("tags") or [])

        # Steam provides content-warning flags rather than reliable age-rating tags.
        # Keep sex-flagged items hidden; classify violence-only warnings as PG-13.
        flags = item.get("age_flags") or {}
        if flags.get("sex"):
            continue
        rating = "Questionable" if flags.get("violence") else "General"
        if selected_age and rating not in selected_age:
            continue

        # Type: selected types are alternatives, not simultaneous requirements.
        if selected_types and len(selected_types) < len(all_types):
            if not (tags & selected_types):
                continue

        # Genre tags are alternatives (OR) within this group.
        if selected_genres and len(selected_genres) < len(all_genres):
            if not (tags & selected_genres):
                continue

        # Resolution tags are alternatives (OR) within this group.
        if selected_resolutions and len(selected_resolutions) < len(all_resolutions):
            if not (tags & selected_resolutions):
                continue

        filtered.append(item)
    return filtered


@app.get("/api/wallpapers")
def wallpapers():
    page = max(1, min(int(request.args.get("page", 1)), 100))
    search = request.args.get("search", "").strip()[:100]
    sort = request.args.get("sort", "trend")
    allowed_sorts = {"trend", "mostrecent", "lastupdated", "totaluniquesubscribers", "toprated"}
    if sort not in allowed_sorts:
        sort = "trend"

    # Include every filter in the cache key so changing a checkbox cannot
    # accidentally return results cached for a different filter combination.
    filter_key = tuple(sorted(
        (name, value)
        for name in ("age", "type", "genre", "resolution")
        for value in request.args.getlist(name)
    ))
    key = (page, search.lower(), sort, filter_key)
    result = cached(key)
    if result is not None:
        return jsonify(result)

    try:
        # Steam ANDs repeated requiredtags[] values. Query the cross-product
        # of selected options so choices within one group behave as OR.
        # Age is filtered locally from Steam's content-warning flags, not Workshop tags.
        all_groups = {
            "type": {"Scene", "Video", "Web", "Application"},
            "genre": {"Abstract", "Animal", "Anime", "Cartoon", "CGI", "Cyberpunk",
                      "Fantasy", "Game", "Girls", "Guys", "Landscape", "Medieval",
                      "Memes", "MMD", "Music", "Nature", "Pixel art", "Relaxing",
                      "Retro", "Sci-Fi", "Sports", "Technology", "Television",
                      "Vehicle", "Unspecified"},
            "resolution": {"1280 x 720", "1366 x 768", "1920 x 1080", "2560 x 1440",
                           "3840 x 2160", "3440 x 1440", "5120 x 1440", "1080 x 1920",
                           "Other resolution"},
        }
        groups = []
        for param, allowed in all_groups.items():
            chosen = set(request.args.getlist(param)) & allowed
            if chosen and chosen != allowed:
                groups.append(sorted(chosen))
        combinations = list(product(*groups)) if groups else [()]
        ids, seen = [], set()
        for combination in combinations[:24]:
            for item_id in fetch_ids(page, search, sort, required_tags=combination):
                if item_id not in seen:
                    seen.add(item_id)
                    ids.append(item_id)
                if len(ids) >= 60:
                    break
            if len(ids) >= 60:
                break
        if not ids:
            return jsonify({"items": [], "page": page, "count": 0, "has_more": False})
        items = filter_workshop_items(fetch_details(ids))
        result = {
            "items": items,
            "page": page,
            "count": len(items),
            "has_more": len(ids) >= 25,
        }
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
