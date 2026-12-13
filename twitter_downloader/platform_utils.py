"""Windows and cross-platform OS helpers for binaries, clipboard, and dialogs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_executable(name: str) -> str | None:
    """Locate yt-dlp or ffmpeg on PATH or common Windows install locations."""
    found = shutil.which(name)
    if found:
        return found

    if os.name == "nt":
        exe_name = name if name.lower().endswith(".exe") else f"{name}.exe"
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / exe_name,
            Path("C:/FFmpeg/bin") / exe_name,
            Path("C:/ProgramData/chocolatey/bin") / exe_name,
            Path.home() / "scoop" / "shims" / exe_name,
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


def read_clipboard_text() -> str:
    """Read plain text from the OS clipboard."""
    if os.name == "nt":
        try:
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            try:
                text = root.clipboard_get()
            finally:
                root.destroy()
            return str(text)
        except Exception:
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout or ""
            except Exception:
                return ""
    return ""


def _existing_ancestor(path_str: str | None) -> str | None:
    if not path_str:
        return None
    candidate = Path(path_str)
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            return None
        candidate = parent
    return str(candidate)


def pick_folder_dialog(initial_dir: str | None = None) -> str | None:
    """Open a native folder selection dialog in the foreground and return the chosen path or None."""
    start_dir = _existing_ancestor(initial_dir)

    if os.name == "nt":
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms\n"
            "Add-Type -AssemblyName System.Drawing\n"
            "[System.Windows.Forms.Application]::EnableVisualStyles()\n"
            "$owner = New-Object System.Windows.Forms.Form\n"
            "$owner.TopMost = $true\n"
            "$owner.ShowInTaskbar = $false\n"
            "$owner.FormBorderStyle = 'FixedToolWindow'\n"
            "$owner.Opacity = 0\n"
            "$owner.Size = New-Object System.Drawing.Size(1, 1)\n"
            "$owner.StartPosition = 'CenterScreen'\n"
            "$owner.Show()\n"
            "$owner.Activate()\n"
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog\n"
            "$dlg.Description = 'Select Download Folder'\n"
            "$dlg.ShowNewFolderButton = $true\n"
            "if ($args.Count -gt 0 -and $args[0] -and (Test-Path -LiteralPath $args[0])) {\n"
            "    $dlg.SelectedPath = $args[0]\n"
            "}\n"
            "$result = $dlg.ShowDialog($owner)\n"
            "$owner.Dispose()\n"
            "if ($result -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) {\n"
            "    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
            "    Write-Output $dlg.SelectedPath\n"
            "}\n"
        )
        args = ["powershell", "-NoProfile", "-STA", "-Command", ps_script]
        if start_dir:
            args.append(start_dir)
        try:
            proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
            chosen = (proc.stdout or "").strip()
            if chosen:
                return chosen
            if proc.returncode == 0:
                return None
        except Exception:
            pass

    script = (
        "import tkinter as tk\n"
        "from tkinter import filedialog\n"
        "import sys\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "root.update()\n"
        "path = filedialog.askdirectory(initialdir=sys.argv[1] if len(sys.argv) > 1 else None, title='Select Download Folder')\n"
        "root.destroy()\n"
        "if path:\n"
        "    print(path)\n"
    )
    args = [sys.executable, "-c", script]
    if start_dir:
        args.append(start_dir)
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=120, check=False)
        chosen = (proc.stdout or "").strip()
        return chosen or None
    except Exception:
        return None


def open_folder(path: str) -> bool:
    """Open a folder in the OS file manager."""
    target = Path(path)
    if not target.exists():
        return False
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
    except Exception:
        return False


def reveal_file(path: str) -> bool:
    """Reveal a downloaded file in Windows Explorer / file manager."""
    target = Path(path)
    if not target.exists():
        return open_folder(str(target.parent))
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", f'/select,"{target}"'])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])
        return True
    except Exception:
        return False


def open_file(path: str) -> bool:
    """Open a downloaded file with the default OS media player/viewer."""
    target = Path(path)
    if not target.is_file():
        return False
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
    except Exception:
        return False


def find_chromium_app_browser() -> str | None:
    """Find Edge or Chrome on Windows to launch the UI as a standalone app window."""
    if os.name != "nt":
        return None
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app_data = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        Path(program_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(program_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(program_files) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(program_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None
