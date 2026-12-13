"""Extract Twitter/X video & GIF metadata and quality options via yt-dlp with fxtwitter fallback."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .platform_utils import find_executable
from .url_utils import ParsedTwitterURL, parse_twitter_url


class ExtractionError(RuntimeError):
    """Raised when media metadata cannot be extracted from a Twitter/X URL."""


@dataclass
class QualityOption:
    id: str  # "best" or height string like "1080", "720", or format_id
    label: str
    width: int | None = None
    height: int | None = None
    bitrate_kbps: int | None = None
    filesize_bytes: int | None = None
    direct_url: str | None = None


@dataclass
class MediaItem:
    index: int
    media_type: str  # "gif" or "video"
    title: str
    author_name: str
    author_handle: str
    tweet_id: str | None
    source_url: str
    thumbnail: str | None
    duration: float | None
    preview_url: str | None
    qualities: list[QualityOption] = field(default_factory=list)
    direct_download_url: str | None = None  # Populated for direct URLs or fxtwitter fallback

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass
class TweetMediaResult:
    normalized_url: str
    tweet_id: str | None
    author_name: str
    author_handle: str
    text: str
    items: list[MediaItem]
    extractor_used: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "normalized_url": self.normalized_url,
            "tweet_id": self.tweet_id,
            "author_name": self.author_name,
            "author_handle": self.author_handle,
            "text": self.text,
            "extractor_used": self.extractor_used,
            "items": [item.to_dict() for item in self.items],
        }


def _safe_int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_twitter_gif(formats: list[dict[str, Any]], duration: float | None) -> bool:
    """Detect whether a Twitter media entry is a looping Twitter GIF."""
    if not formats:
        return False
    urls = [str(fmt.get("url") or "") for fmt in formats]
    if any("/tweet_video/" in u for u in urls):
        return True
    has_audio = any(
        fmt.get("acodec") not in (None, "", "none")
        for fmt in formats
    )
    if not has_audio and (duration is None or duration <= 60):
        return True
    return False


def _build_quality_options(formats: list[dict[str, Any]]) -> tuple[list[QualityOption], str | None]:
    """Build deduplicated, sorted quality choices and pick a direct preview URL."""
    video_formats = [
        fmt for fmt in formats
        if fmt.get("vcodec") not in (None, "", "none") or fmt.get("height")
    ]
    if not video_formats:
        video_formats = list(formats)

    by_height: dict[int, dict[str, Any]] = {}
    best_preview_url: str | None = None
    best_preview_score = (-1, -1.0)

    for fmt in video_formats:
        url = fmt.get("url")
        ext = str(fmt.get("ext") or "").lower()
        protocol = str(fmt.get("protocol") or "").lower()
        height = _safe_int(fmt.get("height")) or 0
        tbr = _safe_float(fmt.get("tbr")) or _safe_float(fmt.get("vbr")) or 0.0

        # Prefer progressive MP4 for browser <video> preview
        if url and (ext == "mp4" or "mp4" in url) and "m3u8" not in protocol:
            score = (height, tbr)
            if score > best_preview_score:
                best_preview_score = score
                best_preview_url = str(url)

        if height <= 0:
            continue

        existing = by_height.get(height)
        is_mp4 = 1 if ext == "mp4" else 0
        existing_is_mp4 = 1 if (existing and str(existing.get("ext") or "").lower() == "mp4") else 0
        existing_tbr = _safe_float(existing.get("tbr")) or 0.0 if existing else -1.0

        if existing is None or (is_mp4, tbr) > (existing_is_mp4, existing_tbr):
            by_height[height] = fmt

    options: list[QualityOption] = []
    for height in sorted(by_height.keys(), reverse=True):
        fmt = by_height[height]
        tbr = _safe_int(fmt.get("tbr") or fmt.get("vbr"))
        size = _safe_int(fmt.get("filesize") or fmt.get("filesize_approx"))
        options.append(
            QualityOption(
                id=str(height),
                label=f"{height}p",
                width=_safe_int(fmt.get("width")),
                height=height,
                bitrate_kbps=tbr,
                filesize_bytes=size,
                direct_url=str(fmt.get("url")) if fmt.get("url") else None,
            )
        )

    if not options:
        options.append(
            QualityOption(
                id="best",
                label="Best Available",
                direct_url=best_preview_url,
            )
        )

    return options, best_preview_url


def parse_ytdlp_json(
    data: dict[str, Any],
    parsed_url: ParsedTwitterURL,
) -> TweetMediaResult:
    """Convert raw yt-dlp JSON output into a normalized TweetMediaResult."""
    raw_entries = data.get("entries")
    entries: list[dict[str, Any]]
    if isinstance(raw_entries, list) and raw_entries:
        entries = [entry for entry in raw_entries if isinstance(entry, dict)]
    else:
        entries = [data]

    items: list[MediaItem] = []
    default_author_name = str(data.get("uploader") or parsed_url.username or "Twitter User")
    default_author_handle = str(
        data.get("uploader_id") or parsed_url.username or "twitter"
    ).lstrip("@")
    default_title = str(data.get("description") or data.get("title") or "Twitter Media").strip()

    for idx, entry in enumerate(entries):
        formats = [f for f in (entry.get("formats") or []) if isinstance(f, dict)]
        if not formats and entry.get("url"):
            formats = [
                {
                    "url": entry.get("url"),
                    "ext": entry.get("ext") or "mp4",
                    "width": entry.get("width"),
                    "height": entry.get("height"),
                    "vcodec": entry.get("vcodec") or "h264",
                    "acodec": entry.get("acodec"),
                    "tbr": entry.get("tbr"),
                    "filesize": entry.get("filesize"),
                }
            ]

        duration = _safe_float(entry.get("duration"))
        is_gif = _is_twitter_gif(formats, duration)
        qualities, preview_url = _build_quality_options(formats)

        title = str(entry.get("description") or entry.get("title") or default_title).strip()
        author_name = str(entry.get("uploader") or default_author_name)
        author_handle = str(entry.get("uploader_id") or default_author_handle).lstrip("@")
        thumbnail = entry.get("thumbnail")
        if not thumbnail and isinstance(entry.get("thumbnails"), list) and entry["thumbnails"]:
            thumbnail = entry["thumbnails"][-1].get("url")

        items.append(
            MediaItem(
                index=idx,
                media_type="gif" if is_gif else "video",
                title=title,
                author_name=author_name,
                author_handle=author_handle,
                tweet_id=str(entry.get("id") or parsed_url.tweet_id or ""),
                source_url=parsed_url.normalized_url,
                thumbnail=str(thumbnail) if thumbnail else None,
                duration=duration,
                preview_url=preview_url,
                qualities=qualities,
            )
        )

    if parsed_url.media_index_hint is not None and len(items) > 1:
        hint = parsed_url.media_index_hint
        if 0 <= hint < len(items):
            # Move hinted item first while preserving original index
            items = [items[hint]] + [it for i, it in enumerate(items) if i != hint]

    return TweetMediaResult(
        normalized_url=parsed_url.normalized_url,
        tweet_id=parsed_url.tweet_id,
        author_name=default_author_name,
        author_handle=default_author_handle,
        text=default_title,
        items=items,
        extractor_used="yt-dlp",
    )


def _fetch_via_ytdlp(
    parsed_url: ParsedTwitterURL,
    *,
    cookies_browser: str = "",
    ytdlp_path: str | None = None,
    timeout: float = 30.0,
) -> TweetMediaResult:
    exe = ytdlp_path or find_executable("yt-dlp")
    if not exe:
        raise ExtractionError("yt-dlp executable not found on PATH.")

    cmd = [
        exe,
        "--dump-single-json",
        "--no-warnings",
        "--ignore-config",
        "--socket-timeout",
        "15",
    ]
    if cookies_browser:
        cmd.extend(["--cookies-from-browser", cookies_browser])
    cmd.append(parsed_url.normalized_url)

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ExtractionError(_friendly_ytdlp_error(err))

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ExtractionError("yt-dlp returned invalid JSON metadata.") from exc

    return parse_ytdlp_json(data, parsed_url)


def _friendly_ytdlp_error(raw_err: str) -> str:
    lower = raw_err.lower()
    if "no video could be found" in lower or "there's no video" in lower:
        return "No video or GIF was found in this post (it may contain only text or images)."
    if "nsfw" in lower or "login" in lower or "sign in" in lower or "registered users" in lower:
        return "This tweet requires authentication (age-restricted or protected). Try selecting your browser under Settings -> Browser Cookies."
    if "not exist" in lower or "404" in lower or "deleted" in lower:
        return "This post could not be found (it may have been deleted or the account is private)."
    if "rate limit" in lower or "429" in lower:
        return "Twitter/X rate-limited the request. Please wait a moment and try again."
    first_line = raw_err.splitlines()[-1] if raw_err else "Unknown extraction error"
    return f"Could not extract media: {first_line}"


_URL_DIMS_RE = re.compile(r"/(\d{2,4})x(\d{2,4})/")


def _extract_dims_from_url(url: str | None) -> tuple[int | None, int | None]:
    if not url:
        return None, None
    match = _URL_DIMS_RE.search(str(url))
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


def parse_fxtwitter_json(
    payload: dict[str, Any],
    parsed_url: ParsedTwitterURL,
) -> TweetMediaResult:
    """Parse api.fxtwitter.com JSON response into a TweetMediaResult."""
    tweet = payload.get("tweet")
    if not isinstance(tweet, dict):
        raise ExtractionError("Tweet metadata unavailable from fxtwitter API.")

    def _collect_videos(t: dict[str, Any]) -> list[dict[str, Any]]:
        m = t.get("media") or {}
        vids = m.get("videos") or []
        if not vids and isinstance(m.get("all"), list):
            vids = [item for item in m["all"] if item.get("type") in ("video", "gif")]
        return [v for v in vids if isinstance(v, dict)]

    source_tweet = tweet
    videos = _collect_videos(tweet)
    if not videos and isinstance(tweet.get("quote"), dict):
        quoted_videos = _collect_videos(tweet["quote"])
        if quoted_videos:
            videos = quoted_videos
            source_tweet = tweet["quote"]

    if not videos:
        raise ExtractionError("No video or GIF was found in this post.")

    author = source_tweet.get("author") or tweet.get("author") or {}
    author_name = str(author.get("name") or parsed_url.username or "Twitter User")
    author_handle = str(author.get("screen_name") or parsed_url.username or "twitter").lstrip("@")
    text = str(source_tweet.get("text") or tweet.get("text") or "Twitter Media").strip()
    tweet_id = str(source_tweet.get("id") or tweet.get("id") or parsed_url.tweet_id or "")

    items: list[MediaItem] = []
    for idx, vid in enumerate(videos):
        main_url = str(vid.get("url") or "")
        vid_type = (
            "gif"
            if (str(vid.get("type") or "").lower() == "gif" or "/tweet_video/" in main_url)
            else "video"
        )
        variants = vid.get("variants") or []
        formats: list[dict[str, Any]] = []
        for v in variants:
            if not isinstance(v, dict) or not v.get("url"):
                continue
            ct = str(v.get("content_type") or "")
            if ct and "mp4" not in ct:
                continue
            v_url = str(v.get("url"))
            uw, uh = _extract_dims_from_url(v_url)
            formats.append(
                {
                    "url": v_url,
                    "ext": "mp4",
                    "width": uw or vid.get("width"),
                    "height": uh or vid.get("height"),
                    "vcodec": "h264",
                    "acodec": "none" if vid_type == "gif" else "aac",
                    "tbr": (_safe_float(v.get("bitrate")) or 0) / 1000.0 or None,
                }
            )

        if main_url and not formats:
            uw, uh = _extract_dims_from_url(main_url)
            formats.append(
                {
                    "url": main_url,
                    "ext": "mp4",
                    "width": uw or vid.get("width"),
                    "height": uh or vid.get("height"),
                    "vcodec": "h264",
                    "acodec": "none" if vid_type == "gif" else "aac",
                }
            )

        qualities, preview_url = _build_quality_options(formats)
        best_direct = str(qualities[0].direct_url if qualities and qualities[0].direct_url else (main_url or preview_url or ""))

        items.append(
            MediaItem(
                index=idx,
                media_type=vid_type,
                title=text or "Twitter Media",
                author_name=author_name,
                author_handle=author_handle,
                tweet_id=tweet_id,
                source_url=parsed_url.normalized_url,
                thumbnail=vid.get("thumbnail_url"),
                duration=_safe_float(vid.get("duration")),
                preview_url=preview_url or best_direct or None,
                qualities=qualities,
                direct_download_url=best_direct or None,
            )
        )

    return TweetMediaResult(
        normalized_url=parsed_url.normalized_url,
        tweet_id=tweet_id or parsed_url.tweet_id,
        author_name=author_name,
        author_handle=author_handle,
        text=text,
        items=items,
        extractor_used="fxtwitter",
    )


def parse_vxtwitter_json(
    payload: dict[str, Any],
    parsed_url: ParsedTwitterURL,
) -> TweetMediaResult:
    """Parse api.vxtwitter.com JSON response into a TweetMediaResult."""
    media_ext = payload.get("media_extended") or []
    videos = [
        m for m in media_ext
        if isinstance(m, dict) and str(m.get("type") or "").lower() in ("video", "gif")
    ]
    if not videos:
        raise ExtractionError("No video or GIF was found in this post.")

    author_name = str(payload.get("user_name") or parsed_url.username or "Twitter User")
    author_handle = str(payload.get("user_screen_name") or parsed_url.username or "twitter").lstrip("@")
    text = str(payload.get("text") or "Twitter Media").strip()
    tweet_id = str(payload.get("tweetID") or parsed_url.tweet_id or "")

    items: list[MediaItem] = []
    for idx, vid in enumerate(videos):
        v_url = str(vid.get("url") or "")
        if not v_url:
            continue
        vid_type = (
            "gif"
            if (str(vid.get("type") or "").lower() == "gif" or "/tweet_video/" in v_url)
            else "video"
        )
        size = vid.get("size") or {}
        uw, uh = _extract_dims_from_url(v_url)
        formats = [
            {
                "url": v_url,
                "ext": "mp4",
                "width": uw or size.get("width"),
                "height": uh or size.get("height"),
                "vcodec": "h264",
                "acodec": "none" if vid_type == "gif" else "aac",
            }
        ]
        qualities, preview_url = _build_quality_options(formats)
        dur_ms = _safe_float(vid.get("duration_millis"))
        items.append(
            MediaItem(
                index=idx,
                media_type=vid_type,
                title=text or "Twitter Media",
                author_name=author_name,
                author_handle=author_handle,
                tweet_id=tweet_id,
                source_url=parsed_url.normalized_url,
                thumbnail=vid.get("thumbnail_url"),
                duration=(dur_ms / 1000.0) if dur_ms else None,
                preview_url=preview_url or v_url,
                qualities=qualities,
                direct_download_url=v_url,
            )
        )

    if not items:
        raise ExtractionError("No video or GIF was found in this post.")

    return TweetMediaResult(
        normalized_url=parsed_url.normalized_url,
        tweet_id=tweet_id or parsed_url.tweet_id,
        author_name=author_name,
        author_handle=author_handle,
        text=text,
        items=items,
        extractor_used="vxtwitter",
    )


def _fetch_via_fxtwitter(parsed_url: ParsedTwitterURL, timeout: float = 12.0) -> TweetMediaResult:
    if not parsed_url.tweet_id:
        raise ExtractionError("Missing tweet ID for fxtwitter extractor.")
    user = parsed_url.username or "i"
    api_url = f"https://api.fxtwitter.com/{user}/status/{parsed_url.tweet_id}"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "TwitterMediaDownloader/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ExtractionError(f"fxtwitter API returned HTTP {exc.code}.") from exc
    except Exception as exc:
        raise ExtractionError(f"fxtwitter API request failed: {exc}") from exc

    return parse_fxtwitter_json(payload, parsed_url)


def _fetch_via_vxtwitter(parsed_url: ParsedTwitterURL, timeout: float = 12.0) -> TweetMediaResult:
    if not parsed_url.tweet_id:
        raise ExtractionError("Missing tweet ID for vxtwitter extractor.")
    user = parsed_url.username or "i"
    api_url = f"https://api.vxtwitter.com/{user}/status/{parsed_url.tweet_id}"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "TwitterMediaDownloader/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ExtractionError(f"vxtwitter API returned HTTP {exc.code}.") from exc
    except Exception as exc:
        raise ExtractionError(f"vxtwitter API request failed: {exc}") from exc

    return parse_vxtwitter_json(payload, parsed_url)


def extract_tweet_media(
    raw_url_text: str,
    *,
    cookies_browser: str = "",
    ytdlp_path: str | None = None,
    shortlink_resolver: Callable[[str], str] | None = None,
    allow_fallback: bool = True,
) -> TweetMediaResult:
    """Validate a pasted Twitter/X link and extract video/GIF items and quality options."""
    parsed = parse_twitter_url(raw_url_text, shortlink_resolver=shortlink_resolver)

    if parsed.is_direct_media:
        is_gif = "/tweet_video/" in parsed.normalized_url
        item = MediaItem(
            index=0,
            media_type="gif" if is_gif else "video",
            title="Direct Twitter Media",
            author_name="Twitter",
            author_handle="twitter",
            tweet_id=None,
            source_url=parsed.normalized_url,
            thumbnail=None,
            duration=None,
            preview_url=parsed.normalized_url,
            qualities=[QualityOption(id="best", label="Original", direct_url=parsed.normalized_url)],
            direct_download_url=parsed.normalized_url,
        )
        return TweetMediaResult(
            normalized_url=parsed.normalized_url,
            tweet_id=None,
            author_name="Twitter",
            author_handle="twitter",
            text="Direct Twitter Media",
            items=[item],
            extractor_used="direct",
        )

    attempts: list[Callable[[], TweetMediaResult]]
    if cookies_browser:
        attempts = [
            lambda: _fetch_via_ytdlp(parsed, cookies_browser=cookies_browser, ytdlp_path=ytdlp_path),
            lambda: _fetch_via_fxtwitter(parsed),
            lambda: _fetch_via_vxtwitter(parsed),
        ]
    else:
        attempts = [
            lambda: _fetch_via_fxtwitter(parsed),
            lambda: _fetch_via_vxtwitter(parsed),
            lambda: _fetch_via_ytdlp(parsed, cookies_browser="", ytdlp_path=ytdlp_path),
        ]

    if not allow_fallback:
        attempts = attempts[:1]

    last_err: ExtractionError | None = None
    for fn in attempts:
        try:
            return fn()
        except ExtractionError as exc:
            last_err = exc

    assert last_err is not None
    raise last_err
