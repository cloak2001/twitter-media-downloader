import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from twitter_downloader.config import ConfigStore
from twitter_downloader.downloader import DownloadManager
from twitter_downloader.extractor import MediaItem, QualityOption, TweetMediaResult
from twitter_downloader.server import AppContext, create_server


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp.name)
        dl_dir = tmp_path / "downloads"
        dl_dir.mkdir()
        self.cfg = ConfigStore(tmp_path / "config.json")
        self.cfg.update({"download_dir": str(dl_dir)})
        self.manager = DownloadManager(self.cfg)

        def fake_extractor(url: str, cookies_browser: str = "") -> TweetMediaResult:
            return TweetMediaResult(
                normalized_url="https://x.com/demo/status/42",
                tweet_id="42",
                author_name="Demo",
                author_handle="demo",
                text="Demo GIF tweet",
                extractor_used="mock",
                items=[
                    MediaItem(
                        index=0,
                        media_type="gif",
                        title="Demo GIF tweet",
                        author_name="Demo",
                        author_handle="demo",
                        tweet_id="42",
                        source_url="https://x.com/demo/status/42",
                        thumbnail=None,
                        duration=3.0,
                        preview_url="https://video.twimg.com/tweet_video/demo.mp4",
                        qualities=[QualityOption(id="480", label="480p")],
                    )
                ],
            )

        ctx = AppContext(self.cfg, self.manager, extractor_fn=fake_extractor)
        self.server = create_server("127.0.0.1", 0, context=ctx)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.manager.shutdown()
        self._tmp.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw)

    def test_static_ui_and_health_endpoint(self) -> None:
        status, html = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Twitter / X Media Downloader", html)

        status, health = self._request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertIn("settings", health)

    def test_inspect_and_settings_endpoints(self) -> None:
        status, data = self._request("POST", "/api/inspect", {"url": "https://x.com/demo/status/42"})
        self.assertEqual(status, 200)
        self.assertEqual(data["tweet_id"], "42")
        self.assertEqual(data["items"][0]["media_type"], "gif")

        status, err = self._request("POST", "/api/inspect", {"url": ""})
        self.assertEqual(status, 400)
        self.assertIn("error", err)

        status, updated = self._request(
            "POST",
            "/api/settings",
            {"default_gif_output": "gif", "gif_fps": 20, "auto_download_on_paste": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["default_gif_output"], "gif")
        self.assertEqual(updated["gif_fps"], 20)
        self.assertTrue(updated["auto_download_on_paste"])

    def test_jobs_endpoint(self) -> None:
        status, jobs = self._request("GET", "/api/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(jobs["jobs"], [])
        self.assertEqual(jobs["history"], [])


if __name__ == "__main__":
    unittest.main()
