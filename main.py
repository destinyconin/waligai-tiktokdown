"""TikTok Down Desktop Application Entry Point."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path

# IMPORTANT: Install dynamic yt-dlp override BEFORE importing yt_dlp or videdown.bridge!
from videdown.updater import install_ytdlp_override

install_ytdlp_override()

import webview  # noqa: E402

from videdown import APP_NAME  # noqa: E402
from videdown.bridge import AppBridge  # noqa: E402
from videdown.storage import app_data_dir  # noqa: E402


def resource_path(*parts: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).joinpath(*parts)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.joinpath(*parts)


def _setup_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TikTokDown.Desktop.App.1")
    except Exception:
        pass


def _style_windows_frame(window_title: str, icon_path: Path) -> None:
    """Blend the native Windows 11 titlebar with our #E6E8EC matte canvas and apply custom icon."""
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    hwnd = 0
    for _ in range(40):
        hwnd = user32.FindWindowW(None, window_title)
        if hwnd:
            break
        time.sleep(0.08)
    if not hwnd:
        return

    caption_color = ctypes.c_uint(0x00ECE8E6)
    text_color = ctypes.c_uint(0x00241E1C)
    try:
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_color), ctypes.sizeof(text_color))
    except Exception:
        pass

    if icon_path.is_file():
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        try:
            h_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            h_small = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
        except Exception:
            pass


def main() -> int:
    # Guard against None stdio in PyInstaller --windowed mode on Windows
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    _setup_windows_app_id()
    title = f"{APP_NAME} — 全平台视频下载"
    index_html = resource_path("videdown", "web", "index.html")
    icon_ico = resource_path("assets", "app_icon.ico")

    bridge = AppBridge()
    window = webview.create_window(
        title=title,
        url=index_html.as_uri(),
        js_api=bridge,
        width=1260,
        height=860,
        min_size=(1000, 720),
        background_color="#E6E8EC",
        text_select=False,
    )
    bridge.bind_window(window)

    def on_shown() -> None:
        threading.Thread(target=_style_windows_frame, args=(title, icon_ico), daemon=True).start()

    def on_closing() -> None:
        bridge.shutdown()

    window.events.shown += on_shown
    window.events.closing += on_closing

    storage_path = str(app_data_dir() / "webview_cache")
    os.makedirs(storage_path, exist_ok=True)
    webview.start(
        gui="edgechromium",
        storage_path=storage_path,
        private_mode=False,
        debug=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
