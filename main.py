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
    # Internal self-test hook so frozen builds can verify Whisper ASR + translation + hard-sub burn-in
    if len(sys.argv) >= 4 and sys.argv[1] == "--self-test-asr":
        import json
        from videdown.options import find_ffmpeg
        from videdown.subtitles import burn_srt_into_video, transcribe_video_to_srt, translate_subtitle_file

        vid_path, out_json = sys.argv[2], sys.argv[3]
        ff = find_ffmpeg()
        asr = transcribe_video_to_srt(vid_path, ffmpeg_bin=ff, model_size="base", context_hint=Path(vid_path).stem)
        tr = translate_subtitle_file(asr["output_path"], target_lang="en", mode="bilingual") if asr.get("ok") else {}
        burned = burn_srt_into_video(vid_path, tr["output_path"], ff) if tr.get("ok") else (False, "skipped")
        Path(out_json).write_text(
            json.dumps({"asr": asr, "translate": tr, "burn_ok": burned[0], "burn_err": burned[1]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return 0 if (asr.get("ok") and tr.get("ok") and burned[0]) else 1

    # Internal self-test hook so frozen builds can verify FFmpeg mirror + aetilius/pHash shift
    if len(sys.argv) >= 4 and sys.argv[1] == "--self-test-phash":
        import json
        from videdown.options import find_ffmpeg
        from videdown.phash_tool import process_media_ffmpeg

        media_path, out_json = sys.argv[2], sys.argv[3]
        ff = find_ffmpeg()
        res = process_media_ffmpeg(
            media_path,
            ff,
            mirror=True,
            phash_shift=True,
            strength="standard",
            in_place=False,
            verify_comparison=True,
        )
        Path(out_json).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        passed = bool(res.get("ok") and (res.get("comparison") or {}).get("passed"))
        return 0 if passed else 1

    # Internal self-test hook so frozen builds can verify sherpa-onnx UVR + ZipVoice voice cloning + media server
    if len(sys.argv) >= 3 and sys.argv[1] == "--self-test-studio":
        import json
        import sherpa_onnx  # noqa: F401
        from videdown.digital_human import get_digital_human_models_catalog
        from videdown.hardware import detect_hardware
        from videdown.media_server import LocalMediaServer
        from videdown.runtime_manager import workers_dir
        from videdown.subtitles import get_whisper_models_catalog
        from videdown.voice_studio import get_studio_model_status, list_voice_profiles

        out_json = sys.argv[2]
        ms = LocalMediaServer()
        ms.start()
        try:
            wdir = workers_dir()
            st = {
                "ok": True,
                "sherpa_version": getattr(sherpa_onnx, "__version__", "ok"),
                "hardware": detect_hardware("auto"),
                "workers_bundled": sorted(p.name for p in wdir.glob("*_worker.py")) if wdir.is_dir() else [],
                "whisper_models_count": len(get_whisper_models_catalog("auto")),
                "dh_models_count": len(get_digital_human_models_catalog("auto")),
                "models": get_studio_model_status(),
                "voices_count": len(list_voice_profiles()),
                "media_port": ms._port,
            }
            Path(out_json).write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        finally:
            ms.shutdown()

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
