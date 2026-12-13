import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from twitter_downloader.config import ConfigStore
from twitter_downloader.downloader import (
    DownloadManager,
    build_gif_filter,
    build_ytdlp_format_selector,
    unique_output_path,
)
from twitter_downloader.platform_utils import find_executable


class DownloaderTests(unittest.TestCase):
    def test_format_selector_and_gif_filter(self) -> None:
        sel = build_ytdlp_format_selector("720p", "mp4")
        self.assertIn("height<=720", sel)
        best = build_ytdlp_format_selector("best", "mp4")
        self.assertNotIn("height<=", best)

        vf = build_gif_filter(fps=20, width=480)
        self.assertIn("fps=20", vf)
        self.assertIn("scale=480:-1", vf)
        self.assertIn("palettegen", vf)

        vf_orig = build_gif_filter(fps=15, width=0)
        self.assertIn("scale=iw:ih", vf_orig)

    def test_unique_output_path_avoids_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "clip.mp4").write_bytes(b"123")
            (d / "clip_1.mp4").write_bytes(b"456")
            next_path = unique_output_path(d, "clip", "mp4")
            self.assertEqual(next_path.name, "clip_2.mp4")

    def test_ffmpeg_real_gif_conversion_end_to_end(self) -> None:
        ffmpeg = find_executable("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dl_dir = tmp_path / "downloads"
            dl_dir.mkdir()
            cfg_store = ConfigStore(tmp_path / "config.json")
            cfg_store.update({"download_dir": str(dl_dir)})

            sample_mp4 = tmp_path / "synthetic.mp4"
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=dodgerblue:s=64x64:d=0.25",
                    "-pix_fmt",
                    "yuv420p",
                    str(sample_mp4),
                ],
                check=True,
                capture_output=True,
            )

            manager = DownloadManager(cfg_store, ffmpeg_path=ffmpeg)
            try:
                def fake_download_mp4(job, destination: Path) -> None:
                    destination.write_bytes(sample_mp4.read_bytes())

                with patch.object(manager, "_download_mp4", side_effect=fake_download_mp4):
                    job = manager.start_download(
                        source_url="https://x.com/tester/status/12345",
                        title="Test GIF",
                        author_handle="tester",
                        tweet_id="12345",
                        media_type="gif",
                        target_format="gif",
                        gif_fps=10,
                        gif_width=64,
                    )

                    deadline = time.monotonic() + 15.0
                    while time.monotonic() < deadline:
                        current = manager.get_job(job.job_id)
                        if current and current.status in ("completed", "failed"):
                            break
                        time.sleep(0.1)

                    final_job = manager.get_job(job.job_id)
                    self.assertIsNotNone(final_job)
                    assert final_job is not None
                    self.assertEqual(final_job.status, "completed", msg=final_job.error)
                    self.assertTrue(Path(final_job.output_path).is_file())
                    self.assertTrue(final_job.output_path.endswith(".gif"))
                    self.assertGreater(final_job.file_size or 0, 0)
                    # Verify GIF magic header
                    header = Path(final_job.output_path).read_bytes()[:6]
                    self.assertIn(header, (b"GIF89a", b"GIF87a"))
                    self.assertEqual(len(cfg_store.get_history()), 1)
            finally:
                manager.shutdown()


if __name__ == "__main__":
    unittest.main()
