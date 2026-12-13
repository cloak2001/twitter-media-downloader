# Twitter / X Media Downloader

A fast, zero-pip-dependency local Windows application for downloading Twitter / X videos and GIFs simply by copying and pasting a post link.

## Features

- **Instant Paste & Fetch**: Paste any `x.com`, `twitter.com`, `mobile.twitter.com`, `fxtwitter.com`, `vxtwitter.com`, `t.co`, or direct `video.twimg.com` link and it automatically loads a live preview and quality choices.
- **One-Click Clipboard Paste & Optional Clipboard Watch**: Click **Paste Link** or enable **Watch clipboard** to automatically pick up copied X/Twitter links when switching back to the app.
- **Auto-Download Mode**: Toggle **Auto-download immediately when pasted** for one-step downloading.
- **Videos & GIFs**:
  - Choose MP4 quality (`1080p`, `720p`, `480p`, etc.) for videos.
  - Download Twitter GIFs as either lossless native **MP4** or convert them into a true looping **`.gif`** using `ffmpeg` two-pass palette generation.
- **Multi-Media Tweet Support**: Detects and previews multiple videos/GIFs in the same tweet.
- **Resilient Extraction**: Uses `yt-dlp` as primary extractor with automatic `api.fxtwitter.com` fallback, plus optional browser cookie support (`Edge`, `Chrome`, `Firefox`, `Brave`) in Settings for age-restricted posts.
- **Native App Window**: Launches in a standalone Microsoft Edge / Chrome app window (or falls back to your default browser).

## Requirements

- Python 3.10+ (uses Python standard library only — no `pip install` needed)
- `yt-dlp` on PATH (or WinGet Links)
- `ffmpeg` on PATH (or WinGet Links / `C:\FFmpeg\bin`)

## Quick Start

Double-click `Launch Twitter Downloader.bat`, or run:

```powershell
python app.py
```

By default, downloads are saved to `%USERPROFILE%\Downloads\TwitterMedia` (customizable in **Settings**).

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
