import unittest

from twitter_downloader.url_utils import extract_candidate_url, parse_twitter_url, sanitize_filename


class UrlUtilsTests(unittest.TestCase):
    def test_extracts_and_normalizes_x_and_twitter_variants(self) -> None:
        cases = [
            ("https://x.com/nasa/status/184000111222?s=20&t=abc", "https://x.com/nasa/status/184000111222", "nasa", "184000111222"),
            ("https://mobile.twitter.com/OpenAI/status/123456789/video/2", "https://x.com/OpenAI/status/123456789", "OpenAI", "123456789"),
            ("Check this GIF out! vxtwitter.com/dev_user/status/99887766", "https://x.com/dev_user/status/99887766", "dev_user", "99887766"),
            ("https://fxtwitter.com/i/status/555666777", "https://x.com/i/status/555666777", None, "555666777"),
            ("https://twitter.com/i/web/status/1122334455?s=46", "https://x.com/i/status/1122334455", None, "1122334455"),
        ]
        for raw, expected_norm, expected_user, expected_id in cases:
            parsed = parse_twitter_url(raw)
            self.assertEqual(parsed.normalized_url, expected_norm)
            self.assertEqual(parsed.username, expected_user)
            self.assertEqual(parsed.tweet_id, expected_id)
            self.assertFalse(parsed.is_direct_media)

    def test_media_index_hint_extracted(self) -> None:
        parsed = parse_twitter_url("https://x.com/user/status/123/video/2")
        self.assertEqual(parsed.media_index_hint, 1)

    def test_tco_shortlink_resolution(self) -> None:
        parsed = parse_twitter_url(
            "https://t.co/abc123XYZ",
            shortlink_resolver=lambda _: "https://twitter.com/cats/status/424242?s=19",
        )
        self.assertEqual(parsed.normalized_url, "https://x.com/cats/status/424242")
        self.assertEqual(parsed.tweet_id, "424242")

    def test_direct_video_twimg_url(self) -> None:
        url = "https://video.twimg.com/tweet_video/AbCdEf123.mp4"
        parsed = parse_twitter_url(url)
        self.assertTrue(parsed.is_direct_media)
        self.assertEqual(parsed.normalized_url, url)

    def test_rejects_invalid_or_profile_urls(self) -> None:
        with self.assertRaises(ValueError):
            parse_twitter_url("https://youtube.com/watch?v=123")
        with self.assertRaises(ValueError):
            parse_twitter_url("https://x.com/elonmusk")
        with self.assertRaises(ValueError):
            parse_twitter_url("   ")

    def test_extract_candidate_url_strips_trailing_punctuation(self) -> None:
        self.assertEqual(
            extract_candidate_url("Look at (https://x.com/a/status/123)!"),
            "https://x.com/a/status/123",
        )

    def test_sanitize_filename_handles_windows_reserved_and_chars(self) -> None:
        self.assertEqual(sanitize_filename('foo<>:"/\\|?*bar'), "foo_bar")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("   "), "twitter_media")


if __name__ == "__main__":
    unittest.main()
