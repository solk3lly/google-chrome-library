#!/usr/bin/env python3
"""Build a self-contained browser page from Google Takeout Chrome and YouTube exports."""

from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime, timedelta, timezone
import gzip
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from youtube_metadata import collect_video_ids, fetch_video_metadata, youtube_video_id


class BookmarkParser(HTMLParser):
    """Read Chrome's Netscape-format bookmark HTML and retain folder paths."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.folders: list[tuple[str, int]] = []
        self.pending_folder: str | None = None
        self.heading: list[str] | None = None
        self.anchor: tuple[dict[str, str], list[str]] | None = None
        self.bookmarks: list[list[object]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = {key.lower(): value or "" for key, value in attrs}
        if tag == "dl":
            self.depth += 1
            if self.pending_folder is not None:
                self.folders.append((self.pending_folder, self.depth))
                self.pending_folder = None
        elif tag == "h3":
            self.heading = []
        elif tag == "a":
            self.anchor = (attributes, [])

    def handle_data(self, data: str) -> None:
        if self.heading is not None:
            self.heading.append(data)
        if self.anchor is not None:
            self.anchor[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "h3" and self.heading is not None:
            name = " ".join("".join(self.heading).split())
            self.pending_folder = name or None
            self.heading = None
        elif tag == "a" and self.anchor is not None:
            attributes, parts = self.anchor
            title = " ".join("".join(parts).split())
            url = attributes.get("href", "").strip()
            if url:
                folder = " / ".join(name for name, _ in self.folders) or "Unsorted"
                try:
                    added = int(attributes.get("add_date", "0")) * 1000
                except ValueError:
                    added = 0
                self.bookmarks.append([title or url, url, folder, added])
            self.anchor = None
        elif tag == "dl":
            while self.folders and self.folders[-1][1] == self.depth:
                self.folders.pop()
            self.depth = max(0, self.depth - 1)


class YouTubeActivityParser(HTMLParser):
    """Read the activity and optional details from each Takeout activity card."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cell = ""
        self.lines: list[str] = []
        self.url = ""
        self.records: list[list] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "div" and not self.cell:
            classes = set((attributes.get("class") or "").split())
            if "content-cell" in classes:
                if "mdl-typography--body-1" in classes and "mdl-typography--text-right" not in classes:
                    self.cell = "activity"
                    self.url = ""
                elif "mdl-typography--caption" in classes:
                    self.cell = "caption"
                self.lines = [""]
        elif self.cell and tag == "br":
            self.lines.append("")
        elif self.cell == "activity" and tag == "a" and len(self.lines) == 1 and not self.url:
            self.url = attributes.get("href") or ""

    def handle_data(self, data: str) -> None:
        if self.cell:
            self.lines[-1] += data

    def handle_endtag(self, tag: str) -> None:
        if tag != "div" or not self.cell:
            return
        lines = [line.strip() for line in self.lines if line.strip()]
        if self.cell == "activity" and lines:
            heading, *details = lines
            match = re.match(r"^(Searched for|Watched|Visited|Viewed)\s+(.+)$", heading, re.DOTALL)
            action, title = match.groups() if match else ("", heading)
            time = 0
            if details:
                time = activity_timestamp(details[-1])
                if time is not None:
                    details.pop()
            self.records.append([title, self.url, time or 0, action, details])
        elif self.cell == "caption" and self.records and "Details:" in lines:
            start = lines.index("Details:") + 1
            end = lines.index("Why is this here?") if "Why is this here?" in lines else len(lines)
            self.records[-1][4].extend(lines[start:end])
        self.cell = ""


def activity_timestamp(value: str) -> int | None:
    """Convert Takeout's local clock and explicit zone to epoch milliseconds."""
    clock, _, zone = value.rpartition(" ")
    offsets = {"WIB": 7, "WITA": 8, "WIT": 9, "UTC": 0, "GMT": 0}
    if zone not in offsets:
        return None
    try:
        date = datetime.strptime(" ".join(clock.split()), "%b %d, %Y, %I:%M:%S %p")
    except ValueError:
        return None
    return int(date.replace(tzinfo=timezone(timedelta(hours=offsets[zone]))).timestamp() * 1000)


def takeout_csv(path: Path, *columns: str) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        if not set(columns).issubset(rows.fieldnames or ()):
            raise ValueError(f"Unexpected columns in {path.name}. Expected {', '.join(columns)}.")
        records = []
        for row in rows:
            if any(row[column] is None for column in columns):
                raise ValueError(f"Incomplete row in {path.name} at line {rows.line_num}.")
            records.append([row[column] for column in columns])
        return records


def read_youtube(watch_later: Path, subscriptions: Path, search: Path, watch: Path) -> dict:
    activities = {}
    for key, path in (("youtube-search", search), ("youtube-watch", watch)):
        parser = YouTubeActivityParser()
        source = path.read_text(encoding="utf-8-sig")
        parser.feed(source)
        parser.close()
        if not parser.records and "outer-cell mdl-cell" in source:
            raise ValueError(f"No activity records could be read in {path.name}.")
        activities[key] = parser.records

    # Match titles only when they came with the same video ID in the supplied archive.
    titles = {}
    for rows in activities.values():
        for title, url, _, action, _ in rows:
            video_id = youtube_video_id(url)
            if action == "Watched" and video_id and title and not title.startswith(("https://", "http://")):
                titles[video_id] = title
    for rows in activities.values():
        for row in rows:
            video_id = youtube_video_id(row[1])
            if video_id and row[0] == row[1]:
                row[0] = titles.get(video_id, video_id)

    playlist = []
    for video_id, timestamp in takeout_csv(watch_later, "Video ID", "Playlist Video Creation Timestamp"):
        video_id = video_id.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise ValueError(f"Invalid video ID in {watch_later.name}.")
        url = "https://www.youtube.com/watch?v=" + video_id
        time = int(datetime.fromisoformat(timestamp).timestamp() * 1000) if timestamp else 0
        playlist.append([titles.get(video_id, video_id), url, time, video_id])
    channels = takeout_csv(subscriptions, "Channel Title", "Channel Url", "Channel Id")
    return {"watch-later": playlist, "subscriptions": channels, **activities}


HTML_TEMPLATE = (Path(__file__).parent / "src" / "viewer.html").read_text(encoding="utf-8")
ICON_NAMES = (
    "clock", "bookmark", "folder", "magnifying-glass", "x-mark",
    "chevron-down", "chevron-left", "chevron-right", "arrow-up-right",
    "arrow-path", "exclamation-triangle",
)


def render_page(payload: str) -> str:
    """Embed the archive and the original Heroicons in one offline page."""
    icon_root = Path(__file__).parent / "assets" / "heroicons"
    symbols = []
    for name in ICON_NAMES:
        svg = (icon_root / (name + ".svg")).read_text(encoding="utf-8").strip()
        contents = re.sub(r"^<svg[^>]*>|</svg>\s*$", "", svg)
        symbols.append(
            '<symbol id="icon-' + name + '" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.5">'
            + contents + '</symbol>'
        )
    favicon = base64.b64encode((icon_root / "bookmark.svg").read_bytes()).decode("ascii")
    return (
        HTML_TEMPLATE.replace("__HEROICONS__", "".join(symbols))
        .replace("__FAVICON__", favicon)
        .replace("__EMBEDDED_LIBRARY_DATA__", payload)
    )


def read_embedded_archive(path: Path) -> tuple[str, dict]:
    """Read the existing payload without reserializing any archive record."""
    match = re.search(r'const embeddedArchive = "([A-Za-z0-9+/=]+)";', path.read_text(encoding="utf-8"))
    if not match:
        raise ValueError("No embedded Cool archive was found in " + str(path))
    payload = match.group(1)
    library = json.loads(gzip.decompress(base64.b64decode(payload, validate=True)))
    if not isinstance(library, dict) or not isinstance(library.get("b"), list) or not isinstance(library.get("h"), list):
        raise ValueError("The embedded archive must contain bookmark and history lists.")
    return payload, library


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bookmarks", type=Path, nargs="?", help="Path to Google Takeout Bookmarks.html")
    parser.add_argument("history", type=Path, nargs="?", help="Path to Google Takeout History.json")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("index.html"), help="Output HTML path")
    parser.add_argument("--refresh", action="store_true", help="Keep the output page's embedded archive and update its design")
    parser.add_argument("--enrich-youtube", action="store_true",
                        help="Fetch all YouTube video details using YOUTUBE_API_KEY from the environment")
    parser.add_argument("--youtube", type=Path, nargs=4, metavar=("WATCH_LATER", "SUBSCRIPTIONS", "SEARCH_HISTORY", "WATCH_HISTORY"),
                        help="Import four YouTube exports. Without Chrome paths, reuse the Chrome records from the output page.")
    args = parser.parse_args()

    if args.refresh and (args.bookmarks or args.history or args.youtube or args.enrich_youtube):
        parser.error("Use --refresh without source export paths or --enrich-youtube.")
    if args.enrich_youtube and not os.environ.get("YOUTUBE_API_KEY", "").strip():
        parser.error("Set YOUTUBE_API_KEY in the environment before using --enrich-youtube.")
    if bool(args.bookmarks) != bool(args.history):
        parser.error("Provide both Chrome export paths together.")
    if args.refresh or ((args.youtube or args.enrich_youtube) and not args.bookmarks):
        try:
            payload, library = read_embedded_archive(args.output)
        except (OSError, ValueError, EOFError) as error:
            parser.error(str(error))
    else:
        if not args.bookmarks or not args.history:
            parser.error("Provide both Chrome export paths, --youtube exports, --enrich-youtube, or --refresh.")
        bookmark_parser = BookmarkParser()
        bookmark_parser.feed(args.bookmarks.read_text(encoding="utf-8", errors="replace"))
        bookmark_parser.close()

        source_history = json.loads(args.history.read_text(encoding="utf-8"))
        history_records = source_history.get("Browser History", [])
        if not isinstance(history_records, list):
            raise SystemExit("History.json does not contain a Browser History list.")
        history = [
            [str(record.get("title") or record.get("url") or "Untitled page"), str(record.get("url") or ""), int(record.get("time_usec") or 0) // 1000]
            for record in history_records
        ]
        library = {"b": bookmark_parser.bookmarks, "h": history}
    if args.youtube:
        try:
            library["y"] = read_youtube(*args.youtube)
        except (OSError, ValueError, csv.Error) as error:
            parser.error(str(error))
    if args.enrich_youtube:
        video_ids = collect_video_ids(library)
        if not video_ids:
            parser.error("The archive has no YouTube video IDs to enrich. Import YouTube exports first.")
        try:
            library["youtube_videos"] = fetch_video_metadata(video_ids, os.environ["YOUTUBE_API_KEY"])
        except ValueError as error:
            parser.error(str(error))
    if args.refresh:
        source_size = len(gzip.decompress(base64.b64decode(payload)))
    else:
        raw = json.dumps(library, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        payload = base64.b64encode(gzip.compress(raw, compresslevel=9, mtime=0)).decode("ascii")
        source_size = len(raw)

    page = render_page(payload)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    target = NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False)
    temporary = Path(target.name)
    try:
        with target:
            target.write(page)
        temporary.replace(args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Built {args.output}")
    print(f"Bookmarks: {len(library['b']):,}")
    print(f"History entries: {len(library['h']):,}")
    for collection, records in library.get("y", {}).items():
        print(f"{collection}: {len(records):,}")
    if "youtube_videos" in library:
        records = library["youtube_videos"]
        available = sum(record.get("status") == "available" for record in records.values())
        print(f"YouTube metadata: {len(records):,} unique videos; {available:,} available; {len(records) - available:,} unavailable")
    print(f"Source data: {source_size:,} bytes -> embedded: {len(payload):,} bytes")
    if len(library["b"]) == 0 or len(library["h"]) == 0:
        raise SystemExit("Warning: one of the source exports produced no records.")


if __name__ == "__main__":
    main()
