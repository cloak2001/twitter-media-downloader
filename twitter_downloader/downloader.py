"""Async download manager with yt-dlp progress tracking and ffmpeg GIF conversion."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ConfigStore
from .platform_utils import find_executable
from .url_utils import sanitize_filename


class DownloadError(RuntimeError):
    """Raised when a download or conversion fails."""


@dataclass
class DownloadJob:
    job_id: str
    source_url: str
    title: str
    author_handle: str
    media_index: int
    media_type: str  # "gif" or "video"
    target_format: str  # "mp4" or "gif"
    quality: str  # "best" or height like "1080", "720"
    gif_fps: int
    gif_width: int
    status: str  # "queued", "downloading", "converting", "completed", "failed", "cancelled"
    progress: float
    speed: str
    eta: str
    output_path: str | None
    filename: str | None
    file_size: int | None
    thumbnail: str | None
    error: str | None
    created_at: str
    direct_url: str | None = None
    cookies_browser: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("direct_url", None)
        data.pop("cookies_browser", None)
        return data


def build_ytdlp_format_selector(quality: str, target_format: str) -> str:
    """Return a yt-dlp -f format selector string for the requested quality."""
    q = (quality or "best").strip().lower()
    if q.endswith("p") and q[:-1].isdigit():
        q = q[:-1]

    if q.isdigit():
        h = int(q)
        return (
            f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/"
            f"b[height<={h}][ext=mp4]/"
            f"bv*[height<={h}]+ba/"
            f"b[height<={h}]/b"
        )

    return "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"


def build_gif_filter(fps: int = 15, width: int = 480) -> str:
    """Build a high-quality two-pass palette ffmpeg filter string for GIF conversion."""
    safe_fps = max(5, min(30, int(fps)))
    safe_width = max(0, min(1920, int(width)))
    scale_expr = f"{safe_width}:-1" if safe_width > 0 else "iw:ih"
    return (
        f"fps={safe_fps},scale={scale_expr}:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    )


def unique_output_path(directory: Path, stem: str, ext: str) -> Path:
    """Generate a non-colliding output file path inside directory."""
    safe_stem = sanitize_filename(stem)
    clean_ext = ext.lstrip(".").lower()
    candidate = directory / f"{safe_stem}.{clean_ext}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{safe_stem}_{counter}.{clean_ext}"
        counter += 1
    return candidate


def _format_speed(bytes_per_sec: float | None) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return ""
    units = ["B/s", "KB/s", "MB/s", "GB/s"]
    val = float(bytes_per_sec)
    for unit in units:
        if val < 1024 or unit == units[-1]:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return ""


def _format_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    secs = int(round(seconds))
    if secs < 60:
        return f"{secs}s"
    mins, rem = divmod(secs, 60)
    return f"{mins}m {rem}s"


class DownloadManager:
    """Manages queued and active Twitter/X video & GIF downloads."""

    def __init__(
        self,
        config_store: ConfigStore,
        *,
        ytdlp_path: str | None = None,
        ffmpeg_path: str | None = None,
        max_workers: int = 3,
    ) -> None:
        self.config_store = config_store
        self._ytdlp_path = ytdlp_path
        self._ffmpeg_path = ffmpeg_path
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tmd-dl")
        self._lock = threading.RLock()
        self._jobs: dict[str, DownloadJob] = {}
        self._active_procs: dict[str, subprocess.Popen[str]] = {}
        self._cancelled_ids: set[str] = set()

    def start_download(
        self,
        *,
        source_url: str,
        title: str = "Twitter Media",
        author_handle: str = "twitter",
        tweet_id: str | None = None,
        media_index: int = 0,
        media_type: str = "video",
        target_format: str = "mp4",
        quality: str = "best",
        gif_fps: int | None = None,
        gif_width: int | None = None,
        thumbnail: str | None = None,
        direct_url: str | None = None,
    ) -> DownloadJob:
        cfg = self.config_store.get()
        clean_format = "gif" if str(target_format).lower() == "gif" else "mp4"
        fps = max(5, min(30, int(gif_fps if gif_fps is not None else cfg.gif_fps)))
        width = max(0, min(1920, int(gif_width if gif_width is not None else cfg.gif_width)))

        handle_part = sanitize_filename(author_handle.lstrip("@") or "twitter", max_length=40)
        id_part = sanitize_filename(tweet_id or str(int(time.time())), max_length=32)
        idx_part = f"_{media_index + 1}" if media_index > 0 else ""
        q_clean = str(quality or "best").strip().lower()
        q_part = f"_{q_clean}p" if q_clean.isdigit() and clean_format == "mp4" else ""
        stem = f"{handle_part}_{id_part}{idx_part}{q_part}"

        job_id = uuid.uuid4().hex[:12]
        job = DownloadJob(
            job_id=job_id,
            source_url=source_url,
            title=title or "Twitter Media",
            author_handle=author_handle.lstrip("@") or "twitter",
            media_index=media_index,
            media_type=media_type,
            target_format=clean_format,
            quality=q_clean or "best",
            gif_fps=fps,
            gif_width=width,
            status="queued",
            progress=0.0,
            speed="",
            eta="",
            output_path=None,
            filename=f"{stem}.{clean_format}",
            file_size=None,
            thumbnail=thumbnail,
            error=None,
            created_at=datetime.now(timezone.utc).isoformat(),
            direct_url=direct_url,
            cookies_browser=cfg.cookies_browser,
        )

        with self._lock:
            self._jobs[job_id] = job

        self._executor.submit(self._run_job, job_id, stem)
        return job

    def get_job(self, job_id: str) -> DownloadJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return [j.to_dict() for j in jobs]

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status in ("completed", "failed", "cancelled"):
                return False
            self._cancelled_ids.add(job_id)
            proc = self._active_procs.get(job_id)
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            job.status = "cancelled"
            job.error = "Cancelled by user."
            return True

    def _is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled_ids

    def _update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            for key, value in fields.items():
                setattr(job, key, value)

    def _run_job(self, job_id: str, stem: str) -> None:
        job = self.get_job(job_id)
        if not job or self._is_cancelled(job_id):
            return

        try:
            download_dir = self.config_store.ensure_download_dir()
            final_path = unique_output_path(download_dir, stem, job.target_format)
            self._update_job(
                job_id,
                status="downloading",
                filename=final_path.name,
                output_path=str(final_path),
            )

            with tempfile.TemporaryDirectory(prefix="tmd_") as tmp_dir_str:
                tmp_dir = Path(tmp_dir_str)
                if job.target_format == "gif":
                    temp_mp4 = tmp_dir / "source.mp4"
                    self._download_mp4(job, temp_mp4)
                    if self._is_cancelled(job_id):
                        return
                    self._update_job(
                        job_id,
                        status="converting",
                        progress=92.0,
                        speed="",
                        eta="Converting to GIF...",
                    )
                    self._convert_mp4_to_gif(job_id, temp_mp4, final_path, job.gif_fps, job.gif_width)
                else:
                    temp_mp4 = tmp_dir / f"{stem}.mp4"
                    self._download_mp4(job, temp_mp4)
                    if self._is_cancelled(job_id):
                        return
                    shutil.move(str(temp_mp4), str(final_path))

            if self._is_cancelled(job_id):
                if final_path.exists():
                    final_path.unlink(missing_ok=True)
                return

            if not final_path.is_file() or final_path.stat().st_size == 0:
                raise DownloadError("Output file was not created or is empty.")

            size = final_path.stat().st_size
            self._update_job(
                job_id,
                status="completed",
                progress=100.0,
                speed="",
                eta="",
                file_size=size,
                output_path=str(final_path),
                filename=final_path.name,
            )
            completed = self.get_job(job_id)
            if completed:
                self.config_store.add_history(completed.to_dict())

        except Exception as exc:
            if self._is_cancelled(job_id):
                return
            self._update_job(
                job_id,
                status="failed",
                speed="",
                eta="",
                error=str(exc),
            )
        finally:
            with self._lock:
                self._active_procs.pop(job_id, None)

    def _download_mp4(self, job: DownloadJob, destination: Path) -> None:
        ytdlp = self._ytdlp_path or find_executable("yt-dlp")
        # Prefer direct video.twimg.com MP4 stream when extracted directly
        if job.direct_url:
            try:
                self._download_direct_http(job.job_id, job.direct_url, destination)
                if destination.is_file() and destination.stat().st_size > 0:
                    return
            except Exception:
                if job.source_url == job.direct_url or not ytdlp:
                    raise

        if not ytdlp:
            raise DownloadError("yt-dlp executable was not found.")

        fmt_selector = build_ytdlp_format_selector(job.quality, job.target_format)
        out_template = str(destination.with_suffix(".%(ext)s"))

        cmd = [
            ytdlp,
            "--no-warnings",
            "--ignore-config",
            "--newline",
            "--no-part",
            "--force-overwrites",
            "--socket-timeout",
            "15",
            "--progress-template",
            "download:TMD_PROG|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s",
            "-f",
            fmt_selector,
            "--merge-output-format",
            "mp4",
            "-o",
            out_template,
        ]

        ffmpeg = self._ffmpeg_path or find_executable("ffmpeg")
        if ffmpeg:
            cmd.extend(["--ffmpeg-location", str(Path(ffmpeg).parent)])
        if job.cookies_browser:
            cmd.extend(["--cookies-from-browser", job.cookies_browser])
        if job.media_index > 0:
            cmd.extend(["--playlist-items", str(job.media_index + 1)])
        else:
            cmd.extend(["--playlist-items", "1"])

        cmd.append(job.source_url)

        output_lines: list[str] = []
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as proc:
            with self._lock:
                self._active_procs[job.job_id] = proc

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if self._is_cancelled(job.job_id):
                    proc.terminate()
                    break
                if line.startswith("TMD_PROG|"):
                    self._parse_progress_line(job, line)
                elif line:
                    output_lines.append(line)

            return_code = proc.wait()
        if self._is_cancelled(job.job_id):
            return
        if return_code != 0:
            if job.direct_url:
                # Fallback to direct media stream if yt-dlp fails mid-download
                self._download_direct_http(job.job_id, job.direct_url, destination)
                return
            tail = output_lines[-1] if output_lines else f"yt-dlp exited with code {return_code}"
            raise DownloadError(tail)

        if not destination.exists():
            # yt-dlp may write with another extension if merge didn't trigger; locate produced file
            produced = [p for p in destination.parent.glob(f"{destination.stem}.*") if p.is_file()]
            if not produced:
                raise DownloadError("Download finished but no output file was found.")
            if produced[0] != destination:
                shutil.move(str(produced[0]), str(destination))

    def _parse_progress_line(self, job: DownloadJob, line: str) -> None:
        parts = line.split("|")
        if len(parts) < 7:
            return
        _, status, dl_s, tot_s, est_s, speed_s, eta_s = parts[:7]

        def _num(s: str) -> float | None:
            if not s or s == "NA" or s == "None":
                return None
            try:
                return float(s)
            except ValueError:
                return None

        dl = _num(dl_s) or 0.0
        total = _num(tot_s) or _num(est_s)
        speed = _num(speed_s)
        eta = _num(eta_s)

        cap = 90.0 if job.target_format == "gif" else 98.0
        pct = job.progress
        if total and total > 0:
            pct = min(cap, max(0.0, (dl / total) * cap))
        elif status == "finished":
            pct = cap

        self._update_job(
            job.job_id,
            progress=round(pct, 1),
            speed=_format_speed(speed),
            eta=_format_eta(eta),
        )

    def _download_direct_http(self, job_id: str, url: str, destination: Path) -> None:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        job = self.get_job(job_id)
        cap = 90.0 if (job and job.target_format == "gif") else 98.0
        with urllib.request.urlopen(req, timeout=30) as resp:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            downloaded = 0
            start_t = time.monotonic()
            with open(destination, "wb") as fh:
                while True:
                    if self._is_cancelled(job_id):
                        return
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    elapsed = max(0.001, time.monotonic() - start_t)
                    speed = downloaded / elapsed
                    pct = min(cap, (downloaded / total) * cap) if total > 0 else 50.0
                    eta = ((total - downloaded) / speed) if total > 0 and speed > 0 else None
                    self._update_job(
                        job_id,
                        progress=round(pct, 1),
                        speed=_format_speed(speed),
                        eta=_format_eta(eta),
                    )

    def _convert_mp4_to_gif(
        self,
        job_id: str,
        source_mp4: Path,
        target_gif: Path,
        fps: int,
        width: int,
    ) -> None:
        ffmpeg = self._ffmpeg_path or find_executable("ffmpeg")
        if not ffmpeg:
            raise DownloadError("ffmpeg is required to convert Twitter media to .gif, but was not found.")

        vf = build_gif_filter(fps=fps, width=width)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(source_mp4),
            "-vf",
            vf,
            "-loop",
            "0",
            str(target_gif),
        ]
        output_lines: list[str] = []
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as proc:
            with self._lock:
                self._active_procs[job_id] = proc

            if proc.stdout:
                for line in proc.stdout:
                    if self._is_cancelled(job_id):
                        proc.terminate()
                        break
                    if line.strip():
                        output_lines.append(line.strip())

            rc = proc.wait()
        if self._is_cancelled(job_id):
            return
        if rc != 0:
            tail = output_lines[-1] if output_lines else f"ffmpeg exited with code {rc}"
            raise DownloadError(f"GIF conversion failed: {tail}")

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
