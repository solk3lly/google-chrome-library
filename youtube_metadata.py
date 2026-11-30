"""Fetch public video metadata at build time without exposing credentials to the viewer."""

from __future__ import annotations

from datetime import datetime
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen


def youtube_video_id(url: str) -> str:
    """Resolve only valid video IDs from supported YouTube URLs, not activity queries."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"}:
            return ""
        path = parts.path.strip("/").split("/")
        if parts.hostname in {"youtu.be", "www.youtu.be"} and len(path) == 1:
            video_id = path[0]
        elif parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            if parts.path == "/watch":
                video_id = parse_qs(parts.query).get("v", [""])[0]
            elif len(path) == 2 and path[0] in {"shorts", "embed", "live"}:
                video_id = path[1]
            else:
                return ""
        else:
            return ""
        return video_id if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else ""
    except (TypeError, ValueError):
        return ""


def collect_video_ids(archive: dict) -> list[str]:
    """Keep first-seen order and fetch repeated saved/watched videos only once."""
    ids = {}
    for collection in ("watch-later", "youtube-watch", "youtube-search"):
        for row in archive.get("y", {}).get(collection, []):
            video_id = youtube_video_id(row[1])
            if video_id:
                ids[video_id] = None
    return list(ids)


def _request_batch(ids: list[str], api_key: str) -> list[dict]:
    query = urlencode({
        "part": "snippet", "id": ",".join(ids),
        "fields": "items(id,snippet(title,channelTitle,publishedAt,thumbnails))",
    })
    request = Request("https://www.googleapis.com/youtube/v3/videos?" + query,
                      headers={"X-Goog-Api-Key": api_key})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as source:
                data = json.load(source)
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("Invalid YouTube API response: expected an items list.")
            return data["items"]
        except HTTPError as error:
            if error.code in {429, 500, 502, 503, 504} and attempt < 2:
                error.close()
                time.sleep(2 ** attempt)
                continue
            try:
                detail = json.load(error).get("error", {})
                reasons = ", ".join(str(item.get("reason", "")) for item in detail.get("errors", []))
                message = str(detail.get("message", "Request denied"))
            except (ValueError, AttributeError, TypeError):
                reasons, message = "", "Request denied"
            finally:
                error.close()
            text = f"YouTube API HTTP {error.code} ({reasons}): {message}"
            raise ValueError(text.replace(api_key, "[redacted]")) from None
        except (URLError, OSError):
            if attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise ValueError("YouTube API connection failed after 3 attempts. Check your network and retry.") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Invalid YouTube API response: expected JSON.") from None
    raise ValueError("YouTube API request failed.")


def _normalize_video(item: dict) -> dict:
    snippet = item.get("snippet")
    if not isinstance(snippet, dict) or not isinstance(snippet.get("title"), str) or not snippet["title"].strip():
        raise ValueError("Invalid YouTube API response: missing video title.")
    published = snippet.get("publishedAt", "")
    try:
        date = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if date.tzinfo is None:
            published = ""
    except (AttributeError, TypeError, ValueError):
        published = ""
    thumbnails = snippet.get("thumbnails") or {}
    thumbnail = ""
    if isinstance(thumbnails, dict):
        for size in ("medium", "high", "standard", "maxres", "default"):
            image = thumbnails.get(size)
            if not isinstance(image, dict) or not isinstance(image.get("url"), str):
                continue
            try:
                url = urlsplit(image["url"])
                if url.scheme == "https" and url.hostname == "i.ytimg.com" and not url.username and not url.password:
                    thumbnail = image["url"]
                    break
            except ValueError:
                pass
    channel = snippet.get("channelTitle")
    return {"status": "available", "title": snippet["title"],
            "channel": channel if isinstance(channel, str) else "", "published": published,
            "thumbnail": thumbnail}


def fetch_video_metadata(video_ids: list[str], api_key: str) -> dict:
    """Fetch at most 50 IDs per API call; missing public resources stay explicit."""
    api_key = api_key.strip()
    if not api_key:
        raise ValueError("Set YOUTUBE_API_KEY in the environment before using --enrich-youtube.")
    ids = list(dict.fromkeys(video_ids))
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) for video_id in ids):
        raise ValueError("Cannot fetch metadata for an invalid YouTube video ID.")
    records = {}
    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]
        available = {}
        for item in _request_batch(batch, api_key):
            if not isinstance(item, dict) or item.get("id") not in batch or item["id"] in available:
                raise ValueError("Invalid YouTube API response: unexpected or duplicate video ID.")
            available[item["id"]] = _normalize_video(item)
        records.update({video_id: available.get(video_id, {"status": "unavailable"}) for video_id in batch})
    return records
