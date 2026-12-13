"""Local HTTP server for the Twitter/X Media Downloader web UI and REST API."""

from __future__ import annotations

import json
import mimetypes
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .config import ConfigStore
from .downloader import DownloadManager
from .extractor import ExtractionError, extract_tweet_media
from .platform_utils import (
    find_executable,
    open_file,
    open_folder,
    pick_folder_dialog,
    read_clipboard_text,
    reveal_file,
)


DEFAULT_WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class AppContext:
    """Shared dependencies for HTTP request handlers."""

    def __init__(
        self,
        config_store: ConfigStore,
        download_manager: DownloadManager,
        *,
        web_dir: Path | None = None,
        extractor_fn: Callable[..., Any] | None = None,
        on_client_activity: Callable[[], None] | None = None,
        on_client_close: Callable[[], None] | None = None,
    ) -> None:
        self.config_store = config_store
        self.download_manager = download_manager
        self.web_dir = (web_dir or DEFAULT_WEB_DIR).resolve()
        self.extractor_fn = extractor_fn or extract_tweet_media
        self.on_client_activity = on_client_activity
        self.on_client_close = on_client_close


def create_server(
    host: str = "127.0.0.1",
    port: int = 0,
    context: AppContext | None = None,
) -> ThreadingHTTPServer:
    """Create and bind the ThreadingHTTPServer."""
    ctx = context or AppContext(ConfigStore(), DownloadManager(ConfigStore()))

    class RequestHandler(BaseHTTPRequestHandler):
        server_version = "TwitterMediaDownloader/1.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep console output clean unless debugging
            pass

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length_hdr = self.headers.get("Content-Length") or "0"
            try:
                length = int(length_hdr)
            except ValueError:
                return {}
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {}

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            if clean == "":
                clean = "index.html"
            candidate = (ctx.web_dir / clean).resolve()
            if not str(candidate).startswith(str(ctx.web_dir)) or not candidate.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            mime, _ = mimetypes.guess_type(str(candidate))
            data = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if ctx.on_client_activity:
                ctx.on_client_activity()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "app": "twitter-media-downloader",
                        "yt_dlp_available": bool(find_executable("yt-dlp")),
                        "ffmpeg_available": bool(find_executable("ffmpeg")),
                        "settings": ctx.config_store.to_public_dict(),
                    },
                )
                return

            if path == "/api/settings":
                self._send_json(HTTPStatus.OK, ctx.config_store.to_public_dict())
                return

            if path == "/api/clipboard":
                self._send_json(HTTPStatus.OK, {"text": read_clipboard_text()})
                return

            if path == "/api/jobs":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "jobs": ctx.download_manager.list_jobs(),
                        "history": ctx.config_store.get_history(),
                    },
                )
                return

            if path.startswith("/api/jobs/"):
                job_id = path[len("/api/jobs/"):].strip("/")
                job = ctx.download_manager.get_job(job_id)
                if not job:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job not found"})
                    return
                self._send_json(HTTPStatus.OK, job.to_dict())
                return

            if path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
                return

            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/inspect":
                raw_url = str(body.get("url") or "").strip()
                if not raw_url:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Please paste a Twitter / X link."})
                    return
                cfg = ctx.config_store.get()
                try:
                    result = ctx.extractor_fn(raw_url, cookies_browser=cfg.cookies_browser)
                except (ValueError, ExtractionError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Unexpected error: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, result.to_dict())
                return

            if path == "/api/download":
                source_url = str(body.get("source_url") or "").strip()
                if not source_url:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing source_url."})
                    return
                try:
                    media_index = int(body.get("media_index", 0) or 0)
                except (TypeError, ValueError):
                    media_index = 0
                gif_fps = body.get("gif_fps")
                gif_width = body.get("gif_width")
                job = ctx.download_manager.start_download(
                    source_url=source_url,
                    title=str(body.get("title") or "Twitter Media"),
                    author_handle=str(body.get("author_handle") or "twitter"),
                    tweet_id=body.get("tweet_id"),
                    media_index=media_index,
                    media_type=str(body.get("media_type") or "video"),
                    target_format=str(body.get("target_format") or "mp4"),
                    quality=str(body.get("quality") or "best"),
                    gif_fps=int(gif_fps) if gif_fps is not None else None,
                    gif_width=int(gif_width) if gif_width is not None else None,
                    thumbnail=body.get("thumbnail"),
                    direct_url=body.get("direct_url"),
                )
                self._send_json(HTTPStatus.ACCEPTED, job.to_dict())
                return

            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/jobs/"):-len("/cancel")].strip("/")
                ok = ctx.download_manager.cancel_job(job_id)
                if not ok:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Active job not found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/ping":
                if ctx.on_client_activity:
                    ctx.on_client_activity()
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/shutdown":
                if ctx.on_client_close:
                    ctx.on_client_close()
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/settings":
                try:
                    updated = ctx.config_store.update(body)
                except (OSError, ValueError, TypeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Could not save settings: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, updated)
                return

            if path == "/api/settings/browse-folder":
                current_dir = ctx.config_store.get().download_dir
                chosen = pick_folder_dialog(current_dir)
                if chosen:
                    try:
                        updated = ctx.config_store.update({"download_dir": chosen})
                    except (OSError, ValueError, TypeError) as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Could not set folder: {exc}"})
                        return
                    self._send_json(HTTPStatus.OK, {"cancelled": False, "settings": updated})
                else:
                    self._send_json(HTTPStatus.OK, {"cancelled": True, "settings": ctx.config_store.to_public_dict()})
                return

            if path == "/api/open-folder":
                target = str(body.get("path") or "").strip()
                if target:
                    ok = reveal_file(target)
                else:
                    ok = open_folder(str(ctx.config_store.ensure_download_dir()))
                self._send_json(HTTPStatus.OK, {"ok": ok})
                return

            if path == "/api/open-file":
                target = str(body.get("path") or "").strip()
                ok = open_file(target) if target else False
                self._send_json(HTTPStatus.OK, {"ok": ok})
                return

            if path == "/api/history/clear":
                ctx.config_store.clear_history()
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/history/"):
                job_id = path[len("/api/history/"):].strip("/")
                ctx.config_store.remove_history_item(job_id)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    return ThreadingHTTPServer((host, port), RequestHandler)
