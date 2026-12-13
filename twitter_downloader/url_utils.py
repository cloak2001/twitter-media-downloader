"""Twitter/X URL parsing, validation, normalization, and filename helpers."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable


TWITTER_HOSTS = {
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "m.x.com",
    "fxtwitter.com",
    "www.fxtwitter.com",
    "vxtwitter.com",
    "www.vxtwitter.com",
    "fixupx.com",
    "www.fixupx.com",
    "fixvx.com",
    "www.fixvx.com",
    "twittpr.com",
    "www.twittpr.com",
}

DIRECT_MEDIA_HOSTS = {
    "video.twimg.com",
    "pbs.twimg.com",
}

SHORTLINK_HOSTS = {
    "t.co",
}

_URL_PATTERN = re.compile(
    r"(?:https?://)?(?:[a-zA-Z0-9-]+\.)*(?:twitter\.com|x\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|fixvx\.com|twittpr\.com|t\.co|video\.twimg\.com)[^\s<>\"'\]\)]*",
    re.IGNORECASE,
)

_STATUS_PATH_RE = re.compile(
    r"^/(?:(?P<user>[A-Za-z0-9_]{1,50})(?:/web)?/)?(?:status|statuses)/(?P<tweet_id>\d+)(?:/(?P<media_kind>video|photo)/(?P<media_num>\d+))?",
    re.IGNORECASE,
)

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class ParsedTwitterURL:
    """Normalized representation of a pasted Twitter/X URL."""

    original_url: str
    normalized_url: str
    tweet_id: str | None
    username: str | None
    is_direct_media: bool = False
    media_index_hint: int | None = None


def extract_candidate_url(raw_text: str) -> str | None:
    """Extract the first Twitter/X URL from arbitrary pasted text."""
    if not raw_text or not raw_text.strip():
        return None
    match = _URL_PATTERN.search(raw_text.strip())
    if not match:
        return None
    candidate = match.group(0).rstrip(".,;:!?)'\"")
    if not candidate.lower().startswith(("http://", "https://")):
        candidate = "https://" + candidate
    return candidate


def resolve_shortlink(url: str, timeout: float = 8.0) -> str:
    """Resolve a t.co shortlink to its destination URL."""
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.geturl()
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 405):
            get_req = urllib.request.Request(
                url,
                method="GET",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(get_req, timeout=timeout) as resp:
                return resp.geturl()
        raise


def parse_twitter_url(
    raw_text: str,
    *,
    shortlink_resolver: Callable[[str], str] | None = None,
) -> ParsedTwitterURL:
    """Parse and normalize a Twitter/X tweet or direct media URL.

    Raises ValueError if the input does not contain a supported Twitter/X link.
    """
    candidate = extract_candidate_url(raw_text)
    if not candidate:
        raise ValueError(
            "Please paste a valid Twitter / X link (for example: https://x.com/user/status/1234567890)."
        )

    parsed = urllib.parse.urlparse(candidate)
    host = parsed.netloc.lower().split(":")[0]

    if host in SHORTLINK_HOSTS:
        resolver = shortlink_resolver or resolve_shortlink
        try:
            resolved = resolver(candidate)
        except Exception as exc:
            raise ValueError(f"Could not resolve t.co shortlink: {exc}") from exc
        return parse_twitter_url(resolved, shortlink_resolver=lambda u: u)

    if host in DIRECT_MEDIA_HOSTS:
        if not parsed.path or parsed.path == "/":
            raise ValueError("Direct Twitter media URL is missing a media path.")
        return ParsedTwitterURL(
            original_url=candidate,
            normalized_url=candidate,
            tweet_id=None,
            username=None,
            is_direct_media=True,
        )

    if host not in TWITTER_HOSTS:
        raise ValueError(f"Unsupported domain '{host}'. Only Twitter / X links are supported.")

    match = _STATUS_PATH_RE.match(parsed.path)
    if not match:
        raise ValueError(
            "That looks like a Twitter/X link, but not a specific post/tweet URL (missing /status/<id>)."
        )

    username = match.group("user") or "i"
    tweet_id = match.group("tweet_id")
    media_num = match.group("media_num")
    media_index_hint = max(0, int(media_num) - 1) if media_num else None

    normalized = f"https://x.com/{username}/status/{tweet_id}"
    return ParsedTwitterURL(
        original_url=candidate,
        normalized_url=normalized,
        tweet_id=tweet_id,
        username=None if username.lower() == "i" else username,
        is_direct_media=False,
        media_index_hint=media_index_hint,
    )


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Make a string safe for Windows and POSIX filenames."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", name or "").strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = "twitter_media"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ._")
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if cleaned.upper() in reserved:
        cleaned = f"_{cleaned}"
    return cleaned or "twitter_media"
