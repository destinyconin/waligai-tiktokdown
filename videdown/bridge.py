"""Python <-> WebView2 JS API bridge for VideDown."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

import webview
import yt_dlp

from . import APP_NAME, __version__
from .edge_cookies import (
    clear_synced_cookies,
    compute_cookie_summary,
    import_netscape_file,
    sync_from_system_edge,
    sync_from_webview2,
)
from .engine import DownloadEngine, extract_urls, load_thumb_data_uri
from .options import (
    BROWSERS,
    CONTAINERS,
    TEMPLATES,
    build_download_args,
    command_preview,
    default_format_options,
    find_ffmpeg,
    js_runtime_args,
)
from .phash_tool import compare_media_phash, compute_media_phash, process_media_ffmpeg
from .storage import JsonListStore, Settings, app_data_dir, default_download_dir, disk_space_info
from .subtitles import (
    SUBTITLE_FONTS,
    TRANSLATE_TARGETS,
    WHISPER_MODELS,
    burn_srt_into_video,
    embed_srt_into_video,
    transcribe_video_to_srt,
    translate_subtitle_file,
)
from .updater import check_ytdlp_update as _check_ytdlp_update
from .updater import install_ytdlp_update as _install_ytdlp_update


def _read_windows_clipboard() -> str:
    if sys.platform != "win32":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_bool
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _write_windows_clipboard(text: str) -> bool:
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    data = (text + "\x00").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            kernel32.GlobalFree(h)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        return True
    finally:
        user32.CloseClipboard()


class AppBridge:
    """Exposed as `window.pywebview.api` in the frontend."""

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._sync_window: webview.Window | None = None
        self._sync_stop = threading.Event()
        self._sync_retry_url = ""
        self._sync_lock = threading.Lock()
        self._js_lock = threading.Lock()
        self._update_lock = threading.Lock()
        self._updating_ytdlp = False
        self._startup_check_done = False
        self.settings = Settings.load()
        self.history = JsonListStore("history.json", max_items=300)
        self.favorites = JsonListStore("favorites.json", max_items=300)
        self.engine = DownloadEngine(self.settings, self.history, self._push_event)
        self.engine.log(
            "app",
            f"{APP_NAME} {__version__} 启动 · yt-dlp {yt_dlp.version.__version__} · 数据目录 {app_data_dir()}",
        )
        if not find_ffmpeg(self.settings):
            self.engine.log(
                "warning",
                "未检测到 FFmpeg：高清音视频合并、提取 MP3/FLAC、嵌入封面功能需要 FFmpeg。可在设置中手动指定路径。",
            )

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    def _push_event(self, event_name: str, payload: dict[str, Any]) -> None:
        win = self._window
        if not win:
            return
        try:
            script = f"window.__onAppEvent && window.__onAppEvent({json.dumps(event_name)}, {json.dumps(payload, ensure_ascii=False)});"
            with self._js_lock:
                win.evaluate_js(script)
        except Exception:
            pass

    def _hydrate_thumbs(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in records:
            item = dict(r)
            if not item.get("thumb_data") and item.get("thumb_path"):
                item["thumb_data"] = load_thumb_data_uri(item["thumb_path"])
            if item.get("filepath"):
                item["file_exists"] = os.path.exists(item["filepath"])
            out.append(item)
        return out

    # --------------------------------------------------------------- init & env
    def _silent_refresh_edge_cookies(self) -> dict[str, Any]:
        if self.settings.auto_sync_edge_cookies and self._window is not None:
            try:
                summary = sync_from_webview2(self._window)
                return summary
            except Exception:
                pass
        return compute_cookie_summary()

    def get_init_state(self) -> dict[str, Any]:
        ff = find_ffmpeg(self.settings)
        js_rt = js_runtime_args()
        edge_summary = self._silent_refresh_edge_cookies()
        return {
            "app_name": APP_NAME,
            "version": __version__,
            "ytdlp_version": yt_dlp.version.__version__,
            "ffmpeg_path": ff,
            "ffmpeg_ok": bool(ff),
            "js_runtime": js_rt[1] if len(js_rt) > 1 else ("deno" if ff else "auto"),
            "settings": self.settings.to_dict(),
            "browsers": BROWSERS,
            "containers": CONTAINERS,
            "templates": TEMPLATES,
            "default_formats": default_format_options(self.settings.container),
            "disk": disk_space_info(self.settings.output_dir),
            "tasks": self.engine.list_tasks(),
            "history": self._hydrate_thumbs(self.history.all()),
            "favorites": self._hydrate_thumbs(self.favorites.all()),
            "logs": self.engine.get_logs(),
            "edge_cookies": edge_summary,
            "translate_targets": TRANSLATE_TARGETS,
            "whisper_models": WHISPER_MODELS,
            "subtitle_fonts": SUBTITLE_FONTS,
        }

    def trigger_startup_update_check(self) -> dict[str, Any]:
        if self._startup_check_done or not self.settings.auto_check_ytdlp_update:
            return {"ok": True, "skipped": True}
        self._startup_check_done = True

        def worker() -> None:
            time.sleep(1.2)
            info = _check_ytdlp_update(proxy=self.settings.proxy)
            if not info.get("ok"):
                self.engine.log("debug", info.get("error", ""), "[更新] ")
                return
            self._push_event("ytdlp_update_status", info)
            if info.get("has_update"):
                self.engine.log(
                    "app",
                    f"检测到 yt-dlp 新版本：{info['latest_version']}（当前 {info['current_version']}）",
                    "[更新] ",
                )
                if self.settings.auto_install_ytdlp_update:
                    self._run_ytdlp_update(force=False)
            else:
                self.engine.log("info", f"yt-dlp ({info['current_version']}) 已是最新版本", "[更新] ")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def check_ytdlp_update(self) -> dict[str, Any]:
        info = _check_ytdlp_update(proxy=self.settings.proxy)
        if info.get("ok"):
            self._push_event("ytdlp_update_status", info)
        return info

    def _run_ytdlp_update(self, force: bool = False) -> dict[str, Any]:
        with self._update_lock:
            if self._updating_ytdlp:
                return {"ok": False, "error": "正在更新 yt-dlp，请稍候..."}
            self._updating_ytdlp = True

        try:
            def on_prog(pct: int, msg: str) -> None:
                self._push_event("ytdlp_update_progress", {"percent": pct, "message": msg})

            res = _install_ytdlp_update(proxy=self.settings.proxy, force=force, on_progress=on_prog)
            if res.get("ok"):
                if res.get("updated"):
                    self.engine.log("app", res.get("message", "yt-dlp 更新成功"), "[更新] ")
                else:
                    self.engine.log("info", res.get("message", "yt-dlp 已是最新"), "[更新] ")
            else:
                self.engine.log("error", res.get("error", "更新失败"), "[更新] ")
            self._push_event("ytdlp_update_done", res)
            return res
        finally:
            with self._update_lock:
                self._updating_ytdlp = False

    def install_ytdlp_update(self, force: bool = False) -> dict[str, Any]:
        threading.Thread(target=self._run_ytdlp_update, args=(bool(force),), daemon=True).start()
        return {"ok": True, "started": True}

    def restart_app(self) -> dict[str, Any]:
        try:
            if getattr(sys, "frozen", False):
                subprocess.Popen([sys.executable], cwd=os.path.dirname(sys.executable))
            else:
                subprocess.Popen([sys.executable, *sys.argv], cwd=os.getcwd())
        except Exception as e:
            return {"ok": False, "error": f"重启失败：{e}"}
        if self._window:
            threading.Timer(0.25, self._window.destroy).start()
        return {"ok": True}

    def translate_local_subtitle(
        self,
        target_lang: str = "zh-CN",
        mode: str = "bilingual",
        embed_mode: str = "hard",
        do_translate: bool = True,
    ) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=("视频或字幕文件 (*.mp4;*.mkv;*.mov;*.webm;*.srt;*.vtt)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        src_path = os.path.normpath(res[0])
        ext = os.path.splitext(src_path)[1].lower()
        is_video = ext in (".mp4", ".mkv", ".mov", ".m4v", ".webm")

        def worker() -> None:
            lang = target_lang or self.settings.translate_target_lang
            m = mode or self.settings.translate_mode
            em = embed_mode or self.settings.sub_embed_mode or "hard"
            ff = find_ffmpeg(self.settings)

            if is_video:
                import shutil
                from pathlib import Path as _P

                vp = _P(src_path)
                self.engine.log("app", f"开始为本地视频生成字幕：{vp.name}", "[字幕] ")
                self._push_event("sub_translate_progress", {"percent": 4, "message": "正在加载本地 AI 语音模型..."})
                asr = transcribe_video_to_srt(
                    vp,
                    ffmpeg_bin=ff,
                    model_size=self.settings.whisper_model or "base",
                    proxy=self.settings.proxy,
                    context_hint=vp.stem,
                    on_progress=lambda pct, msg: self._push_event(
                        "sub_translate_progress", {"percent": int(pct * 0.5), "message": msg}
                    ),
                )
                if not asr.get("ok"):
                    self.engine.log("error", asr.get("error", "语音识别失败"), "[字幕] ")
                    self._push_event("sub_translate_done", asr)
                    return

                final_srt = asr["output_path"]
                cue_count = asr["cue_count"]

                if do_translate:
                    self._push_event("sub_translate_progress", {"percent": 55, "message": f"正在翻译 {cue_count} 条字幕 → {lang}..."})
                    tr = translate_subtitle_file(
                        final_srt,
                        target_lang=lang,
                        mode=m,
                        proxy=self.settings.proxy,
                        on_progress=lambda pct, msg: self._push_event(
                            "sub_translate_progress", {"percent": 55 + int(pct * 0.25), "message": msg}
                        ),
                    )
                    if tr.get("ok"):
                        final_srt = tr["output_path"]
                        cue_count = tr["cue_count"]
                    else:
                        self.engine.log("warning", f"翻译失败，将使用原识别字幕：{tr.get('error')}", "[字幕] ")

                output_final = final_srt
                if em in ("hard", "soft") and ff:
                    out_video = vp.with_name(f"{vp.stem}_字幕版{vp.suffix}")
                    shutil.copy2(vp, out_video)
                    if em == "hard":
                        self._push_event("sub_translate_progress", {"percent": 86, "message": "正在将字幕烧录到视频画面..."})
                        style = {
                            "font_name": self.settings.sub_font_name,
                            "font_size": self.settings.sub_font_size,
                            "position": self.settings.sub_position,
                            "margin_v": self.settings.sub_margin_v,
                            "color": self.settings.sub_color,
                            "secondary_color": self.settings.sub_secondary_color,
                            "outline_color": self.settings.sub_outline_color,
                            "outline_width": self.settings.sub_outline_width,
                            "bg_box": self.settings.sub_bg_box,
                        }
                        ok, err = burn_srt_into_video(str(out_video), final_srt, ff, style=style)
                        if ok:
                            output_final = str(out_video)
                        else:
                            out_video.unlink(missing_ok=True)
                            self.engine.log("warning", f"硬字幕烧录失败：{err}", "[字幕] ")
                    else:
                        self._push_event("sub_translate_progress", {"percent": 86, "message": "正在嵌入软字幕轨..."})
                        if embed_srt_into_video(str(out_video), final_srt, ff, target_lang=lang):
                            output_final = str(out_video)
                        else:
                            out_video.unlink(missing_ok=True)

                self.engine.log("app", f"本地视频字幕处理完成：{output_final}", "[字幕] ")
                self._push_event("sub_translate_done", {
                    "ok": True,
                    "output_path": output_final,
                    "subtitle_path": final_srt,
                    "cue_count": cue_count,
                    "is_video": True,
                })
                return

            self.engine.log("app", f"开始翻译本地字幕：{src_path} → {lang}", "[字幕] ")
            self._push_event("sub_translate_progress", {"percent": 5, "message": "正在解析字幕文件..."})
            out = translate_subtitle_file(
                src_path,
                target_lang=lang,
                mode=m,
                proxy=self.settings.proxy,
                on_progress=lambda pct, msg: self._push_event(
                    "sub_translate_progress", {"percent": pct, "message": msg}
                ),
            )
            if out.get("ok"):
                self.engine.log(
                    "app",
                    f"本地字幕翻译完成（{out['cue_count']} 条）：{out['output_path']}",
                    "[字幕] ",
                )
            else:
                self.engine.log("error", out.get("error", "字幕翻译失败"), "[字幕] ")
            self._push_event("sub_translate_done", out)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True, "source": src_path, "is_video": is_video}

    # --------------------------------------------------------------- local pHash & Mirror tool
    def pick_media_for_phash(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=(
                "媒体文件 (*.mp4;*.mkv;*.mov;*.webm;*.jpg;*.jpeg;*.png;*.webp;*.mp3;*.m4a;*.wav;*.flac)",
                "所有文件 (*.*)",
            ),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        path = os.path.normpath(res[0])
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg，请先配置 FFmpeg 路径"}
        ph = compute_media_phash(path, ff)
        if not ph.get("ok"):
            return ph
        return {
            "ok": True,
            "path": path,
            "name": os.path.basename(path),
            "kind": ph["kind"],
            "duration": round(float(ph.get("duration") or 0), 1),
            "width": ph.get("width", 0),
            "height": ph.get("height", 0),
            "video_hex": ph.get("video_hex", ""),
            "audio_hex": ph.get("audio_hex", ""),
            "sha256": ph.get("sha256", ""),
            "has_video": ph.get("has_video", False),
            "has_audio": ph.get("has_audio", False),
        }

    def run_local_phash_transform(self, payload: dict[str, Any]) -> dict[str, Any]:
        path = str((payload or {}).get("path") or "").strip()
        if not path or not os.path.isfile(path):
            return {"ok": False, "error": "请先选择要处理的图像、视频或音频文件"}
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg"}
        mirror = bool(payload.get("mirror", False))
        phash_shift = bool(payload.get("phash_shift", True))
        strength = str(payload.get("strength") or self.settings.phash_strength or "standard")
        v_th = int(payload.get("video_threshold") or self.settings.phash_video_threshold or 20)
        a_th = int(payload.get("audio_threshold") or self.settings.phash_audio_threshold or 35)

        def worker() -> None:
            self.engine.log("app", f"开始本地媒体镜像/pHash处理：{os.path.basename(path)}", "[pHash] ")
            self._push_event("phash_progress", {"message": "正在计算原始感知哈希并调用 FFmpeg 处理..."})
            out = process_media_ffmpeg(
                path,
                ff,
                mirror=mirror,
                phash_shift=phash_shift,
                strength=strength,
                video_threshold=v_th,
                audio_threshold=a_th / 100.0,
                in_place=False,
                verify_comparison=True,
                on_progress=lambda m: self._push_event("phash_progress", {"message": m}),
            )
            if out.get("ok"):
                cmp_res = out.get("comparison") or {}
                self.engine.log(
                    "app",
                    f"本地 pHash 处理完成：{out['output_path']} | 视频距离={cmp_res.get('video_hamming')}/64 | 音频BER={cmp_res.get('audio_ber')}",
                    "[pHash] ",
                )
            else:
                self.engine.log("error", out.get("error", "处理失败"), "[pHash] ")
            self._push_event("phash_done", out)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def compare_local_phash_files(
        self,
        path_a: str,
        path_b: str,
        video_threshold: int | None = None,
        audio_threshold: int | None = None,
    ) -> dict[str, Any]:
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg"}
        if not (path_a and os.path.isfile(path_a) and path_b and os.path.isfile(path_b)):
            return {"ok": False, "error": "请先选择两个有效文件进行对比"}
        ph_a = compute_media_phash(path_a, ff)
        ph_b = compute_media_phash(path_b, ff)
        if not (ph_a.get("ok") and ph_b.get("ok")):
            return {"ok": False, "error": "无法计算文件感知哈希"}
        v_th = int(video_threshold) if video_threshold else self.settings.phash_video_threshold
        a_th = int(audio_threshold) if audio_threshold else self.settings.phash_audio_threshold
        cmp_res = compare_media_phash(
            ph_a,
            ph_b,
            video_threshold=v_th,
            audio_threshold=a_th / 100.0,
        )
        return {"ok": True, "comparison": cmp_res}

    # --------------------------------------------------------------- edge cookies sync
    def get_edge_cookie_status(self) -> dict[str, Any]:
        return compute_cookie_summary()

    def sync_edge_cookies(self, mode: str = "webview") -> dict[str, Any]:
        if mode == "system":
            res = sync_from_system_edge()
            if res.get("ok"):
                self.engine.log("app", f"已从系统 Edge 同步保存 Cookies（共 {res.get('total', 0)} 条）", "[Cookies] ")
                self._push_event("edge_cookies_updated", res)
            else:
                self.engine.log("warning", res.get("error", "同步系统 Edge 失败"), "[Cookies] ")
            return res

        res = sync_from_webview2(self._window)
        self.engine.log("app", f"已从内置 Edge 同步保存 Cookies（共 {res.get('total', 0)} 条）", "[Cookies] ")
        self._push_event("edge_cookies_updated", res)
        return res

    def open_edge_sync_window(self, url: str = "https://www.douyin.com/", auto_retry_url: str = "") -> dict[str, Any]:
        target_url = (url or "https://www.douyin.com/").strip()
        if not target_url.lower().startswith(("http://", "https://")):
            target_url = "https://www.douyin.com/"

        # Auto-enable using synced Edge cookies so the next parse uses them immediately
        if not self.settings.auto_sync_edge_cookies:
            self.settings.auto_sync_edge_cookies = True
            self.settings.save()

        with self._sync_lock:
            self._sync_retry_url = auto_retry_url.strip()
            if self._sync_window is not None:
                try:
                    self._sync_window.load_url(target_url)
                    return {"ok": True, "reused": True, "url": target_url}
                except Exception:
                    self._sync_window = None

            self._sync_stop.clear()
            win = webview.create_window(
                title="Edge Cookies 自动同步（页面加载或登录完成后关闭此窗口即可）",
                url=target_url,
                width=1120,
                height=760,
                background_color="#FFFFFF",
            )
            self._sync_window = win

        self.engine.log("app", f"打开内置 Edge 同步窗口：{target_url}", "[Cookies] ")

        def on_closed() -> None:
            self._sync_stop.set()
            retry_url = ""
            with self._sync_lock:
                self._sync_window = None
                retry_url = self._sync_retry_url
                self._sync_retry_url = ""

            def finish_sync() -> None:
                time.sleep(0.25)
                summary = sync_from_webview2(self._window)
                self.engine.log(
                    "app",
                    f"内置 Edge 窗口已关闭，自动同步保存 Cookies 共 {summary.get('total', 0)} 条",
                    "[Cookies] ",
                )
                self._push_event("edge_cookies_updated", summary)
                self._push_event("edge_sync_closed", {"summary": summary, "auto_retry_url": retry_url})

            threading.Thread(target=finish_sync, daemon=True).start()

        win.events.closed += on_closed

        def poll_loop() -> None:
            last_total = -1
            while not self._sync_stop.wait(2.5):
                with self._sync_lock:
                    cur = self._sync_window
                if cur is None:
                    break
                try:
                    # Read from main window's shared CoreWebView2 environment (never blocks popup)
                    summary = sync_from_webview2(self._window)
                    total = summary.get("total", 0)
                    if total != last_total and total > 0:
                        last_total = total
                        self._push_event("edge_cookies_updated", summary)
                except Exception:
                    pass

        threading.Thread(target=poll_loop, daemon=True).start()
        return {"ok": True, "reused": False, "url": target_url}

    def close_edge_sync_window(self) -> dict[str, Any]:
        with self._sync_lock:
            w = self._sync_window
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass
        return {"ok": True}

    def import_edge_cookies_file(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=("Cookies 文本文件 (*.txt)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        out = import_netscape_file(res[0])
        if out.get("ok"):
            if not self.settings.auto_sync_edge_cookies:
                self.settings.auto_sync_edge_cookies = True
                self.settings.save()
            self.engine.log("app", f"已导入并合并 Cookies（共 {out.get('total', 0)} 条）", "[Cookies] ")
            self._push_event("edge_cookies_updated", out)
        return out

    def clear_edge_cookies(self) -> dict[str, Any]:
        summary = clear_synced_cookies()
        self.engine.log("warning", "已清空保存的 Edge Cookies 文件", "[Cookies] ")
        self._push_event("edge_cookies_updated", summary)
        return {"ok": True, "summary": summary}

    def get_disk_info(self) -> dict[str, Any]:
        return disk_space_info(self.settings.output_dir)

    def get_preview_command(self, selected_format: dict[str, Any] | None = None, url: str = "") -> str:
        args = build_download_args(self.settings, selected_format)
        return command_preview(args, url.strip() or "<URL>")

    # --------------------------------------------------------------- clipboard
    def paste_clipboard(self) -> dict[str, Any]:
        text = _read_windows_clipboard().strip()
        urls = extract_urls(text)
        return {"text": text, "urls": urls}

    def copy_text(self, text: str) -> dict[str, Any]:
        ok = _write_windows_clipboard(str(text))
        return {"ok": ok}

    # --------------------------------------------------------------- parse & download
    def parse_url(self, raw_text: str) -> dict[str, Any]:
        if self.settings.auto_sync_edge_cookies:
            summary = self._silent_refresh_edge_cookies()
            if summary.get("total", 0) > 0:
                self._push_event("edge_cookies_updated", summary)
        return self.engine.parse_url_async(raw_text)

    def start_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.settings.auto_sync_edge_cookies:
            self._silent_refresh_edge_cookies()
        items = payload.get("items") or []
        selected_format = payload.get("format")
        single_item = bool(payload.get("single_item", False))
        if not items:
            raw_text = str(payload.get("raw_text") or "")
            urls = extract_urls(raw_text)
            if not urls:
                return {"ok": False, "error": "请先粘贴或输入视频链接"}
            items = [{"url": u, "title": u} for u in urls]
        created = self.engine.enqueue(items, selected_format, single_item=single_item)
        return {
            "ok": True,
            "count": len(created),
            "tasks": created,
            "disk": disk_space_info(self.settings.output_dir),
        }

    def cancel_task(self, task_id: int) -> dict[str, Any]:
        self.engine.cancel_task(int(task_id))
        return {"ok": True}

    def retry_task(self, task_id: int) -> dict[str, Any]:
        self.engine.retry_task(int(task_id))
        return {"ok": True}

    def remove_task(self, task_id: int) -> dict[str, Any]:
        self.engine.remove_task(int(task_id))
        return {"ok": True}

    def clear_finished_tasks(self) -> dict[str, Any]:
        self.engine.clear_finished()
        return {"ok": True}

    # --------------------------------------------------------------- files & dialogs
    def choose_output_dir(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.FOLDER,
            directory=self.settings.output_dir or default_download_dir(),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        chosen = os.path.normpath(res[0])
        self.settings.output_dir = chosen
        self.settings.save()
        return {
            "ok": True,
            "path": chosen,
            "settings": self.settings.to_dict(),
            "disk": disk_space_info(chosen),
        }

    def choose_file(self, kind: str = "cookies") -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        if kind == "ffmpeg":
            ft = ("FFmpeg 可执行文件 (*.exe)", "所有文件 (*.*)")
        else:
            ft = ("Cookies 文本文件 (*.txt)", "所有文件 (*.*)")
        res = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=ft)
        if not res:
            return {"ok": False, "cancelled": True}
        chosen = os.path.normpath(res[0])
        return {"ok": True, "path": chosen}

    def open_file(self, filepath: str) -> dict[str, Any]:
        if not filepath or not os.path.exists(filepath):
            return {"ok": False, "error": "文件不存在或已被移动"}
        try:
            if sys.platform == "win32":
                os.startfile(filepath)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", filepath])
            else:
                subprocess.Popen(["xdg-open", filepath])
            return {"ok": True}
        except OSError as e:
            return {"ok": False, "error": str(e)}

    def reveal_file(self, filepath: str, fallback_dir: str = "") -> dict[str, Any]:
        if filepath and os.path.isfile(filepath):
            try:
                if sys.platform == "win32":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(filepath)])
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", "-R", filepath])
                else:
                    subprocess.Popen(["xdg-open", os.path.dirname(filepath)])
                return {"ok": True}
            except OSError as e:
                return {"ok": False, "error": str(e)}
        target = fallback_dir or (os.path.dirname(filepath) if filepath else self.settings.output_dir)
        return self.open_folder(target)

    def open_folder(self, path: str = "") -> dict[str, Any]:
        target = path or self.settings.output_dir
        if not os.path.isdir(target):
            try:
                os.makedirs(target, exist_ok=True)
            except OSError as e:
                return {"ok": False, "error": str(e)}
        try:
            if sys.platform == "win32":
                os.startfile(target)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
            return {"ok": True}
        except OSError as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------- settings
    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        self.settings.update_from(patch or {})
        self.settings.save()
        ff = find_ffmpeg(self.settings)
        return {
            "ok": True,
            "settings": self.settings.to_dict(),
            "default_formats": default_format_options(self.settings.container),
            "ffmpeg_path": ff,
            "ffmpeg_ok": bool(ff),
            "disk": disk_space_info(self.settings.output_dir),
        }

    def reset_settings(self) -> dict[str, Any]:
        fresh = Settings()
        fresh.output_dir = default_download_dir()
        self.settings.update_from(fresh.to_dict())
        self.settings.save()
        ff = find_ffmpeg(self.settings)
        return {
            "ok": True,
            "settings": self.settings.to_dict(),
            "default_formats": default_format_options(self.settings.container),
            "ffmpeg_path": ff,
            "ffmpeg_ok": bool(ff),
            "disk": disk_space_info(self.settings.output_dir),
        }

    # --------------------------------------------------------------- history & favorites
    def remove_history(self, item_id: str) -> dict[str, Any]:
        self.history.remove_by("id", item_id)
        return {"ok": True, "history": self._hydrate_thumbs(self.history.all())}

    def clear_history(self) -> dict[str, Any]:
        self.history.clear()
        return {"ok": True, "history": []}

    def toggle_favorite(self, item: dict[str, Any]) -> dict[str, Any]:
        url = str(item.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "无效链接"}
        if self.favorites.contains("url", url):
            self.favorites.remove_by("url", url)
            is_fav = False
        else:
            rec = {
                "id": f"f_{int(time.time() * 1000)}",
                "url": url,
                "title": str(item.get("title") or url),
                "uploader": str(item.get("uploader") or ""),
                "extractor": str(item.get("extractor") or ""),
                "duration_str": str(item.get("duration_str") or ""),
                "thumb_path": str(item.get("thumb_path") or ""),
                "created_at": int(time.time()),
            }
            self.favorites.prepend(rec, dedupe_key="url")
            is_fav = True
        return {
            "ok": True,
            "favorited": is_fav,
            "favorites": self._hydrate_thumbs(self.favorites.all()),
        }

    def remove_favorite(self, url: str) -> dict[str, Any]:
        self.favorites.remove_by("url", url)
        return {"ok": True, "favorites": self._hydrate_thumbs(self.favorites.all())}

    # --------------------------------------------------------------- logs
    def get_logs(self) -> list[dict[str, str]]:
        return self.engine.get_logs()

    def clear_logs(self) -> dict[str, Any]:
        self.engine.clear_logs()
        return {"ok": True}

    def shutdown(self) -> None:
        self._sync_stop.set()
        with self._sync_lock:
            sw = self._sync_window
            self._sync_window = None
        if sw is not None:
            try:
                sw.destroy()
            except Exception:
                pass
        self.settings.save()
        self.engine.shutdown()
