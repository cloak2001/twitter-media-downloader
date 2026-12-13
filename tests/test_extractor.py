import unittest

from twitter_downloader.extractor import (
    ExtractionError,
    extract_tweet_media,
    parse_fxtwitter_json,
    parse_vxtwitter_json,
    parse_ytdlp_json,
)
from twitter_downloader.url_utils import parse_twitter_url


class ExtractorTests(unittest.TestCase):
    def test_parse_ytdlp_json_detects_gif_and_deduplicates_qualities(self) -> None:
        parsed = parse_twitter_url("https://x.com/gifbot/status/111222")
        sample = {
            "id": "111222",
            "uploader": "GIF Bot",
            "uploader_id": "gifbot",
            "description": "Funny cat GIF",
            "duration": 3.5,
            "thumbnail": "https://pbs.twimg.com/tweet_video_thumb/abc.jpg",
            "formats": [
                {
                    "format_id": "http-1",
                    "url": "https://video.twimg.com/tweet_video/abc.mp4",
                    "ext": "mp4",
                    "width": 480,
                    "height": 360,
                    "vcodec": "h264",
                    "acodec": "none",
                    "tbr": 800,
                }
            ],
        }
        result = parse_ytdlp_json(sample, parsed)
        self.assertEqual(result.author_handle, "gifbot")
        self.assertEqual(len(result.items), 1)
        item = result.items[0]
        self.assertEqual(item.media_type, "gif")
        self.assertEqual(item.qualities[0].id, "360")
        self.assertEqual(item.preview_url, "https://video.twimg.com/tweet_video/abc.mp4")

    def test_parse_ytdlp_json_multi_video_tweet_sorts_qualities(self) -> None:
        parsed = parse_twitter_url("https://x.com/user/status/999/video/2")
        sample = {
            "uploader": "User",
            "uploader_id": "user",
            "title": "Two clips",
            "entries": [
                {
                    "id": "999",
                    "duration": 10.0,
                    "formats": [
                        {"url": "https://video.twimg.com/ext_tw_video/v1_480.mp4", "ext": "mp4", "height": 480, "vcodec": "h264", "acodec": "aac", "tbr": 900},
                        {"url": "https://video.twimg.com/ext_tw_video/v1_1080.mp4", "ext": "mp4", "height": 1080, "vcodec": "h264", "acodec": "aac", "tbr": 2200},
                    ],
                },
                {
                    "id": "999",
                    "duration": 5.0,
                    "formats": [
                        {"url": "https://video.twimg.com/ext_tw_video/v2_720.mp4", "ext": "mp4", "height": 720, "vcodec": "h264", "acodec": "aac", "tbr": 1500},
                    ],
                },
            ],
        }
        result = parse_ytdlp_json(sample, parsed)
        self.assertEqual(len(result.items), 2)
        # Hint /video/2 moves item index 1 first
        self.assertEqual(result.items[0].index, 1)
        self.assertEqual(result.items[0].media_type, "video")
        self.assertEqual([q.id for q in result.items[1].qualities], ["1080", "480"])

    def test_parse_fxtwitter_json_extracts_variants(self) -> None:
        parsed = parse_twitter_url("https://x.com/nasa/status/777")
        payload = {
            "tweet": {
                "id": "777",
                "text": "Rocket launch!",
                "author": {"name": "NASA", "screen_name": "NASA"},
                "media": {
                    "videos": [
                        {
                            "type": "video",
                            "url": "https://video.twimg.com/ext_tw_video/high.mp4",
                            "thumbnail_url": "https://pbs.twimg.com/thumb.jpg",
                            "duration": 12.0,
                            "width": 1280,
                            "height": 720,
                            "variants": [
                                {"bitrate": 832000, "content_type": "video/mp4", "url": "https://video.twimg.com/ext_tw_video/pu/vid/640x360/med.mp4"},
                                {"bitrate": 2176000, "content_type": "video/mp4", "url": "https://video.twimg.com/ext_tw_video/pu/vid/1280x720/high.mp4"},
                            ],
                        }
                    ]
                },
            }
        }
        result = parse_fxtwitter_json(payload, parsed)
        self.assertEqual(result.extractor_used, "fxtwitter")
        self.assertEqual(result.items[0].media_type, "video")
        self.assertEqual([q.id for q in result.items[0].qualities], ["720", "360"])
        self.assertEqual(result.items[0].direct_download_url, "https://video.twimg.com/ext_tw_video/pu/vid/1280x720/high.mp4")

    def test_parse_fxtwitter_json_falls_back_to_quoted_tweet_gif(self) -> None:
        parsed = parse_twitter_url("https://x.com/reposter/status/888")
        payload = {
            "tweet": {
                "id": "888",
                "text": "Me right now",
                "author": {"name": "Reposter", "screen_name": "reposter"},
                "media": {},
                "quote": {
                    "id": "777",
                    "text": "Original GIF",
                    "author": {"name": "Orig", "screen_name": "orig"},
                    "media": {
                        "all": [
                            {
                                "type": "gif",
                                "url": "https://video.twimg.com/tweet_video/abc123.mp4",
                                "width": 480,
                                "height": 360,
                            }
                        ]
                    },
                },
            }
        }
        result = parse_fxtwitter_json(payload, parsed)
        self.assertEqual(result.items[0].media_type, "gif")
        self.assertEqual(result.items[0].direct_download_url, "https://video.twimg.com/tweet_video/abc123.mp4")

    def test_parse_vxtwitter_json_extracts_gif(self) -> None:
        parsed = parse_twitter_url("https://x.com/gif/status/555")
        payload = {
            "tweetID": "555",
            "user_name": "GIF User",
            "user_screen_name": "gifuser",
            "text": "Loop",
            "media_extended": [
                {
                    "type": "gif",
                    "url": "https://video.twimg.com/tweet_video/xyz.mp4",
                    "thumbnail_url": "https://pbs.twimg.com/tweet_video_thumb/xyz.jpg",
                    "size": {"width": 498, "height": 280},
                    "duration_millis": 2400,
                }
            ],
        }
        result = parse_vxtwitter_json(payload, parsed)
        self.assertEqual(result.extractor_used, "vxtwitter")
        self.assertEqual(result.items[0].media_type, "gif")
        self.assertEqual(result.items[0].duration, 2.4)

    def test_parse_fxtwitter_json_raises_when_no_videos(self) -> None:
        parsed = parse_twitter_url("https://x.com/nasa/status/777")
        with self.assertRaises(ExtractionError):
            parse_fxtwitter_json({"tweet": {"id": "777", "media": {}}}, parsed)

    def test_direct_media_url_extraction(self) -> None:
        result = extract_tweet_media("https://video.twimg.com/tweet_video/test.mp4", allow_fallback=False)
        self.assertEqual(result.extractor_used, "direct")
        self.assertEqual(result.items[0].media_type, "gif")
        self.assertEqual(result.items[0].direct_download_url, "https://video.twimg.com/tweet_video/test.mp4")


if __name__ == "__main__":
    unittest.main()
