"""Persistent configuration and download history management."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


MAX_HISTORY_ITEMS = 100


def get_default_download_dir() -> Path:
    """Return the default Downloads/TwitterMedia folder for the current user."""
    home = Path.home()
    downloads = home / "Downloads"
    if downloads.exists():
        return downloads / "TwitterMedia"
    return home / "TwitterMedia"


def get_data_dir() -> Path:
    """Return the directory where app settings and history are stored."""
    override = os.environ.get("TMD_DATA_DIR")
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "TwitterMediaDownloader"
    return Path.home() / ".twitter-media-downloader"


@dataclass
class AppConfig:
    download_dir: str = field(default_factory=lambda: str(get_default_download_dir()))
    default_gif_output: str = "mp4"  # "mp4" (Twitter native MP4) or "gif" (converted .gif)
    gif_fps: int = 15
    gif_width: int = 480  # 0 = original width
    auto_download_on_paste: bool = False
    clipboard_watch: bool = False
    cookies_browser: str = ""  # "", "chrome", "edge", "firefox", "brave"
    history: list[dict[str, Any]] = field(default_factory=list)


class ConfigStore:
    """Thread-safe JSON config and download history store."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or (get_data_dir() / "config.json")
        self._lock = threading.RLock()
        self._config = self._load()

    def _load(self) -> AppConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                defaults = AppConfig()
                return AppConfig(
                    download_dir=str(raw.get("download_dir") or defaults.download_dir),
                    default_gif_output=raw.get("default_gif_output")
                    if raw.get("default_gif_output") in ("mp4", "gif")
                    else defaults.default_gif_output,
                    gif_fps=max(5, min(30, int(raw.get("gif_fps", defaults.gif_fps)))),
                    gif_width=max(0, min(1920, int(raw.get("gif_width", defaults.gif_width)))),
                    auto_download_on_paste=bool(raw.get("auto_download_on_paste", False)),
                    clipboard_watch=bool(raw.get("clipboard_watch", False)),
                    cookies_browser=str(raw.get("cookies_browser", "") or ""),
                    history=list(raw.get("history") or [])[:MAX_HISTORY_ITEMS],
                )
            except (OSError, ValueError, TypeError):
                pass
        return AppConfig()

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(self._config)
        self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def get(self) -> AppConfig:
        with self._lock:
            return AppConfig(
                download_dir=self._config.download_dir,
                default_gif_output=self._config.default_gif_output,
                gif_fps=self._config.gif_fps,
                gif_width=self._config.gif_width,
                auto_download_on_paste=self._config.auto_download_on_paste,
                clipboard_watch=self._config.clipboard_watch,
                cookies_browser=self._config.cookies_browser,
                history=list(self._config.history),
            )

    def to_public_dict(self) -> dict[str, Any]:
        cfg = self.get()
        return {
            "download_dir": cfg.download_dir,
            "default_gif_output": cfg.default_gif_output,
            "gif_fps": cfg.gif_fps,
            "gif_width": cfg.gif_width,
            "auto_download_on_paste": cfg.auto_download_on_paste,
            "clipboard_watch": cfg.clipboard_watch,
            "cookies_browser": cfg.cookies_browser,
        }

    def update(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "download_dir" in updates and isinstance(updates["download_dir"], str):
                candidate = updates["download_dir"].strip()
                if candidate:
                    Path(candidate).mkdir(parents=True, exist_ok=True)
                    self._config.download_dir = str(Path(candidate))
            if "default_gif_output" in updates and updates["default_gif_output"] in ("mp4", "gif"):
                self._config.default_gif_output = updates["default_gif_output"]
            if "gif_fps" in updates:
                try:
                    self._config.gif_fps = max(5, min(30, int(updates["gif_fps"])))
                except (TypeError, ValueError):
                    pass
            if "gif_width" in updates:
                try:
                    self._config.gif_width = max(0, min(1920, int(updates["gif_width"])))
                except (TypeError, ValueError):
                    pass
            if "auto_download_on_paste" in updates:
                self._config.auto_download_on_paste = bool(updates["auto_download_on_paste"])
            if "clipboard_watch" in updates:
                self._config.clipboard_watch = bool(updates["clipboard_watch"])
            if "cookies_browser" in updates and isinstance(updates["cookies_browser"], str):
                allowed = {"", "chrome", "edge", "firefox", "brave", "opera", "vivaldi"}
                val = updates["cookies_browser"].strip().lower()
                if val in allowed:
                    self._config.cookies_browser = val
            self._save()
            return self.to_public_dict()

    def ensure_download_dir(self) -> Path:
        with self._lock:
            target = Path(self._config.download_dir)
            target.mkdir(parents=True, exist_ok=True)
            return target

    def add_history(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self._config.history.insert(0, entry)
            self._config.history = self._config.history[:MAX_HISTORY_ITEMS]
            self._save()

    def get_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._config.history)

    def remove_history_item(self, job_id: str) -> None:
        with self._lock:
            self._config.history = [item for item in self._config.history if item.get("job_id") != job_id]
            self._save()

    def clear_history(self) -> None:
        with self._lock:
            self._config.history = []
            self._save()
