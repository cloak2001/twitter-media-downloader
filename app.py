"""Entry point for the Twitter / X Media Downloader desktop web app."""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser

from twitter_downloader.config import ConfigStore
from twitter_downloader.downloader import DownloadManager
from twitter_downloader.platform_utils import find_chromium_app_browser
from twitter_downloader.server import AppContext, create_server


def _is_existing_instance(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=0.8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok") and data.get("app") == "twitter-media-downloader")
    except Exception:
        return False


def _find_free_port(preferred_port: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", preferred_port))
            return preferred_port
        except OSError:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])


def _open_app_window(url: str) -> None:
    browser_exe = find_chromium_app_browser()
    if browser_exe:
        try:
            subprocess.Popen(
                [browser_exe, f"--app={url}", "--window-size=1020,820"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Twitter / X Media Downloader")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Preferred port (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not launch browser window automatically")
    parser.add_argument(
        "--auto-exit",
        action="store_true",
        help="Automatically exit after the app window closes",
    )
    args = parser.parse_args(argv)

    if _is_existing_instance(args.host, args.port):
        url = f"http://{args.host}:{args.port}"
        if not args.no_browser:
            _open_app_window(url)
        return 0

    port = _find_free_port(args.port)
    config_store = ConfigStore()
    download_manager = DownloadManager(config_store)

    lock = threading.Lock()
    state = {
        "last_activity": time.monotonic(),
        "saw_client": False,
        "close_timer": None,
    }
    server_holder: list = []

    def trigger_shutdown() -> None:
        if server_holder:
            threading.Thread(target=server_holder[0].shutdown, daemon=True).start()

    def on_client_activity() -> None:
        with lock:
            state["last_activity"] = time.monotonic()
            state["saw_client"] = True
            timer = state.get("close_timer")
            if timer is not None:
                timer.cancel()
                state["close_timer"] = None

    def on_client_close() -> None:
        if not args.auto_exit:
            return
        with lock:
            timer = state.get("close_timer")
            if timer is not None:
                timer.cancel()
            new_timer = threading.Timer(2.5, trigger_shutdown)
            new_timer.daemon = True
            new_timer.start()
            state["close_timer"] = new_timer

    context = AppContext(
        config_store,
        download_manager,
        on_client_activity=on_client_activity,
        on_client_close=on_client_close,
    )
    server = create_server(args.host, port, context=context)
    server_holder.append(server)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"

    print(f"Twitter / X Media Downloader is running at {url}")
    print(f"Downloads folder: {config_store.get().download_dir}")
    print("Press Ctrl+C or close this window to stop.")

    if not args.no_browser:
        threading.Timer(0.35, _open_app_window, args=(url,)).start()

    if args.auto_exit:
        def _watchdog() -> None:
            while True:
                time.sleep(5.0)
                with lock:
                    if state["saw_client"] and (time.monotonic() - state["last_activity"]) > 600.0:
                        trigger_shutdown()
                        return

        threading.Thread(target=_watchdog, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        with lock:
            timer = state.get("close_timer")
            if timer is not None:
                timer.cancel()
        server.shutdown()
        server.server_close()
        download_manager.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
