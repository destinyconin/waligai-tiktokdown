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
    detect_installed_browsers,
    import_netscape_file,
    sync_from_system_browser,
    sync_from_system_edge,
    sync_from_webview2,
)
from .digital_human import (
    cancel_digital_human_generation,
    deploy_digital_human_model,
    generate_digital_human,
    get_digital_human_models_catalog,
    probe_avatar_source,
    probe_driving_audio,
    uninstall_digital_human_model,
)
from .engine import DownloadEngine, extract_urls, load_thumb_data_uri
from .hardware import detect_hardware
from .media_server import LocalMediaServer
from .runtime_manager import (
    WORKER_POOL,
    cancel_deploy_job,
    finish_deploy_job,
    get_runtime_storage_summary,
    register_deploy_job,
)
from .options import (
    BROWSERS,
    CONTAINERS,
    TEMPLATES,
    VIDEO_FORMAT_PRESETS,
    build_download_args,
    command_preview,
    default_format_options,
    find_ffmpeg,
    js_runtime_args,
)
from .phash_tool import compare_media_phash, compute_media_phash, process_media_ffmpeg
from .storage import JsonListStore, Settings, app_data_dir, clear_archive, default_download_dir, disk_space_info, remove_archive_entries
from .studio_export import export_studio_srt, export_studio_video, probe_media_info
from .subtitles import (
    SUBTITLE_FONTS,
    TRANSLATE_TARGETS,
    WHISPER_LANG_LABELS,
    Cue,
    burn_srt_into_video,
    clear_whisper_cache,
    deploy_whisper_model,
    detect_media_language,
    embed_srt_into_video,
    find_downloaded_subtitles,
    get_whisper_models_catalog,
    parse_subtitle_file,
    transcribe_video_to_srt,
    translate_subtitle_file,
    uninstall_whisper_model,
    write_srt,
)
from .tools_manager import (
    get_tools_status as _get_tools_status,
    install_tool as _install_tool,
    uninstall_tool as _uninstall_tool,
)
from .updater import check_ytdlp_update as _check_ytdlp_update
from .updater import install_ytdlp_update as _install_ytdlp_update
from .voice_studio import (
    PROSODY_STYLES,
    QWEN3_CUSTOM_SPEAKERS,
    VOICE_MODEL_BY_ID,
    delete_voice_profile,
    deploy_voice_model,
    ensure_voice_model,
    export_stem_file,
    extract_original_audio,
    get_studio_model_status,
    get_voice_models_catalog,
    list_voice_profiles,
    prepare_voice_reference,
    rename_voice_profile,
    save_voice_profile,
    separate_vocals_and_bgm,
    studio_cache_dir,
    synthesize_subtitles_batch,
    synthesize_with_voice,
    uninstall_voice_model,
)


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
        self.media_server = LocalMediaServer()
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
        tools = _get_tools_status(self.settings)
        return {
            "app_name": APP_NAME,
            "version": __version__,
            "ytdlp_version": yt_dlp.version.__version__,
            "ffmpeg_path": tools["ffmpeg_path"],
            "ffmpeg_ok": tools["ffmpeg_ok"],
            "js_runtime_ok": tools["js_runtime_ok"],
            "js_runtime": tools["js_runtime_label"] or (js_rt[1] if len(js_rt) > 1 else "auto"),
            "tools": tools,
            "installed_browsers": detect_installed_browsers(),
            "settings": self.settings.to_dict(),
            "browsers": BROWSERS,
            "containers": CONTAINERS,
            "video_formats": VIDEO_FORMAT_PRESETS,
            "templates": TEMPLATES,
            "default_formats": default_format_options(self.settings.container),
            "disk": disk_space_info(self.settings.output_dir),
            "tasks": self.engine.list_tasks(),
            "history": self._hydrate_thumbs(self.history.all()),
            "favorites": self._hydrate_thumbs(self.favorites.all()),
            "logs": self.engine.get_logs(),
            "edge_cookies": edge_summary,
            "translate_targets": TRANSLATE_TARGETS,
            "hardware": detect_hardware(self.settings.ai_compute_device),
            "runtime_summary": get_runtime_storage_summary(self.settings.ai_compute_device),
            "whisper_models": get_whisper_models_catalog(self.settings.ai_compute_device),
            "subtitle_fonts": SUBTITLE_FONTS,
            "whisper_langs": [{"code": "auto", "label": "自动检测语言"}]
            + [{"code": k, "label": v} for k, v in WHISPER_LANG_LABELS.items()],
            "voices": self._hydrate_voices(list_voice_profiles()),
            "studio_models": get_studio_model_status(),
            "voice_models": get_voice_models_catalog(self.settings.ai_compute_device),
            "digital_human_models": get_digital_human_models_catalog(self.settings.ai_compute_device),
            "qwen3_speakers": QWEN3_CUSTOM_SPEAKERS,
            "prosody_styles": PROSODY_STYLES,
        }

    def _hydrate_voices(self, voices: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for v in voices:
            item = dict(v)
            wp = str(item.get("wav_path") or "")
            if wp and os.path.isfile(wp):
                item["audio_url"] = self.media_server.register(wp)
            out.append(item)
        return out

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
                    device_pref=self.settings.ai_compute_device,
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
        m = (mode or "webview").strip().lower()
        if m == "system" or m.startswith("browser:"):
            br = "edge" if m == "system" else m.split(":", 1)[1].strip()
            res = sync_from_system_browser(br)
            if res.get("ok"):
                self.engine.log("app", f"已从 {br} 读取并合并 Cookies（共 {res.get('total', 0)} 条）", "[Cookies] ")
                self._push_event("edge_cookies_updated", res)
            else:
                self.engine.log("warning", res.get("error", f"读取 {br} 失败"), "[Cookies] ")
            return res

        res = sync_from_webview2(self._window)
        self.engine.log("app", f"已从内置窗口同步保存 Cookies（共 {res.get('total', 0)} 条）", "[Cookies] ")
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
                title="Cookies 登录与自动同步（登录或看到视频后直接关闭此窗口即可）",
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
    def parse_url(self, raw_text: str, preferred_cookie_source: str = "") -> dict[str, Any]:
        if self.settings.auto_sync_edge_cookies:
            summary = self._silent_refresh_edge_cookies()
            if summary.get("total", 0) > 0:
                self._push_event("edge_cookies_updated", summary)
        return self.engine.parse_url_async(raw_text, preferred_cookie_source=preferred_cookie_source)

    def start_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.settings.auto_sync_edge_cookies:
            self._silent_refresh_edge_cookies()
        items = payload.get("items") or []
        selected_format = payload.get("format")
        single_item = bool(payload.get("single_item", False))
        req_container = str(payload.get("container") or "").strip().lower()
        if req_container and req_container in CONTAINERS and req_container != self.settings.container:
            self.settings.container = req_container
            self.settings.save()
        if not items:
            raw_text = str(payload.get("raw_text") or "")
            urls = extract_urls(raw_text)
            if not urls:
                return {"ok": False, "error": "请先粘贴或输入视频链接"}
            items = [{"url": u, "title": u} for u in urls]
        pref_cs = str(payload.get("cookie_source") or "").strip()
        created = self.engine.enqueue(
            items,
            selected_format,
            single_item=single_item,
            preferred_cookie_source=pref_cs,
        )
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
        tools = _get_tools_status(self.settings)
        return {
            "ok": True,
            "settings": self.settings.to_dict(),
            "default_formats": default_format_options(self.settings.container),
            "ffmpeg_path": tools["ffmpeg_path"],
            "ffmpeg_ok": tools["ffmpeg_ok"],
            "js_runtime_ok": tools["js_runtime_ok"],
            "tools": tools,
            "disk": disk_space_info(self.settings.output_dir),
            "hardware": detect_hardware(self.settings.ai_compute_device),
            "runtime_summary": get_runtime_storage_summary(self.settings.ai_compute_device),
            "whisper_models": get_whisper_models_catalog(self.settings.ai_compute_device),
            "voice_models": get_voice_models_catalog(self.settings.ai_compute_device),
            "digital_human_models": get_digital_human_models_catalog(self.settings.ai_compute_device),
        }

    def reset_settings(self) -> dict[str, Any]:
        fresh = Settings()
        fresh.output_dir = default_download_dir()
        self.settings.update_from(fresh.to_dict())
        self.settings.save()
        ff = find_ffmpeg(self.settings)
        tools = _get_tools_status(self.settings)
        return {
            "ok": True,
            "settings": self.settings.to_dict(),
            "default_formats": default_format_options(self.settings.container),
            "ffmpeg_path": tools["ffmpeg_path"],
            "ffmpeg_ok": tools["ffmpeg_ok"],
            "js_runtime_ok": tools["js_runtime_ok"],
            "tools": tools,
            "disk": disk_space_info(self.settings.output_dir),
            "hardware": detect_hardware(self.settings.ai_compute_device),
            "runtime_summary": get_runtime_storage_summary(self.settings.ai_compute_device),
            "whisper_models": get_whisper_models_catalog(self.settings.ai_compute_device),
            "voice_models": get_voice_models_catalog(self.settings.ai_compute_device),
            "digital_human_models": get_digital_human_models_catalog(self.settings.ai_compute_device),
        }

    # --------------------------------------------------------------- External Tools One-Click Installer
    def get_tools_status(self) -> dict[str, Any]:
        tools = _get_tools_status(self.settings)
        return {"ok": True, "tools": tools, "ffmpeg_ok": tools["ffmpeg_ok"], "ffmpeg_path": tools["ffmpeg_path"], "js_runtime_ok": tools["js_runtime_ok"]}

    def start_tool_install(self, tool_id: str, mirror_pref: str = "") -> dict[str, Any]:
        tid = (tool_id or "").strip().lower()
        if tid not in ("ffmpeg", "deno", "uv", "all_missing"):
            return {"ok": False, "error": "未知工具 ID"}
        eff_mirror = mirror_pref or self.settings.ai_mirror or "auto"
        job_id = f"tool_{tid}_{int(time.time() * 1000)}"
        cancel_ev = register_deploy_job(job_id)

        def worker() -> None:
            try:
                self.engine.log("app", f"开始一键下载安装运行工具：{tid}", "[环境工具] ")
                res = _install_tool(
                    tid,
                    settings=self.settings,
                    proxy=self.settings.proxy,
                    mirror_pref=eff_mirror,
                    job_id=job_id,
                    cancel_ev=cancel_ev,
                    progress_cb=lambda ev: self._push_event("tool_install_progress", ev),
                )
                tools = _get_tools_status(self.settings)
                if res.get("ok") and tools["ffmpeg_ok"] and self.settings.ffmpeg_location and not os.path.exists(self.settings.ffmpeg_location):
                    self.settings.ffmpeg_location = ""
                    self.settings.save()
                payload = {
                    **res,
                    "job_id": job_id,
                    "tool_id": tid,
                    "tools": tools,
                    "ffmpeg_ok": tools["ffmpeg_ok"],
                    "ffmpeg_path": tools["ffmpeg_path"],
                    "js_runtime_ok": tools["js_runtime_ok"],
                    "settings": self.settings.to_dict(),
                }
                if res.get("ok"):
                    self.engine.log("app", f"运行工具安装完成：{tid}", "[环境工具] ")
                elif res.get("cancelled"):
                    self.engine.log("info", f"已取消安装工具：{tid}", "[环境工具] ")
                else:
                    self.engine.log("error", f"运行工具安装失败：{tid} -> {res.get('error')}", "[环境工具] ")
                self._push_event("tool_install_done", payload)
            finally:
                finish_deploy_job(job_id)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True, "job_id": job_id}

    def cancel_tool_install(self, job_id: str) -> dict[str, Any]:
        return {"ok": True, "cancelled": cancel_deploy_job(str(job_id or ""))}

    def uninstall_tool(self, tool_id: str) -> dict[str, Any]:
        res = _uninstall_tool(tool_id)
        tools = _get_tools_status(self.settings)
        return {**res, "tools": tools, "ffmpeg_ok": tools["ffmpeg_ok"], "ffmpeg_path": tools["ffmpeg_path"], "js_runtime_ok": tools["js_runtime_ok"]}

    # --------------------------------------------------------------- AI Hardware & One-Click Model Deployment
    def get_ai_status(self) -> dict[str, Any]:
        dev = self.settings.ai_compute_device
        return {
            "ok": True,
            "hardware": detect_hardware(dev),
            "runtime_summary": get_runtime_storage_summary(dev),
            "whisper_models": get_whisper_models_catalog(dev),
            "voice_models": get_voice_models_catalog(dev),
            "digital_human_models": get_digital_human_models_catalog(dev),
        }

    def start_model_deploy(self, target_type: str, target_id: str, mirror_pref: str = "") -> dict[str, Any]:
        ttype = (target_type or "").strip().lower()
        tid = (target_id or "").strip()
        if ttype not in ("voice", "whisper", "digital_human") or not tid:
            return {"ok": False, "error": "无效的部署目标"}
        if mirror_pref and mirror_pref in ("auto", "hf_mirror", "official"):
            self.settings.ai_mirror = mirror_pref
            self.settings.save()
        eff_mirror = mirror_pref or self.settings.ai_mirror or "auto"
        job_id = f"dep_{ttype}_{tid}_{int(time.time() * 1000)}"
        cancel_ev = register_deploy_job(job_id)

        def worker() -> None:
            try:
                self.engine.log("app", f"开始一键自动部署 [{ttype}] {tid}（设备策略={self.settings.ai_compute_device}）", "[AI部署] ")

                def on_prog(ev_data: dict[str, Any]) -> None:
                    self._push_event("model_deploy_progress", ev_data)

                if ttype == "whisper":
                    res = deploy_whisper_model(
                        tid,
                        device_pref=self.settings.ai_compute_device,
                        mirror_pref=eff_mirror,
                        proxy=self.settings.proxy,
                        job_id=job_id,
                        cancel_ev=cancel_ev,
                        progress_cb=on_prog,
                    )
                    if res.get("ok"):
                        self.settings.whisper_model = tid
                        self.settings.save()
                elif ttype == "digital_human":
                    res = deploy_digital_human_model(
                        tid,
                        device_pref=self.settings.ai_compute_device,
                        mirror_pref=eff_mirror,
                        proxy=self.settings.proxy,
                        job_id=job_id,
                        cancel_ev=cancel_ev,
                        progress_cb=on_prog,
                    )
                else:
                    res = deploy_voice_model(
                        tid,
                        device_pref=self.settings.ai_compute_device,
                        mirror_pref=eff_mirror,
                        proxy=self.settings.proxy,
                        job_id=job_id,
                        cancel_ev=cancel_ev,
                        progress_cb=on_prog,
                    )

                dev = self.settings.ai_compute_device
                payload = {
                    **res,
                    "job_id": job_id,
                    "target_type": ttype,
                    "target_id": tid,
                    "settings": self.settings.to_dict(),
                    "hardware": detect_hardware(dev),
                    "runtime_summary": get_runtime_storage_summary(dev),
                    "whisper_models": get_whisper_models_catalog(dev),
                    "voice_models": get_voice_models_catalog(dev),
                    "digital_human_models": get_digital_human_models_catalog(dev),
                }
                if res.get("ok"):
                    self.engine.log("app", f"AI 模型部署完成并可直接使用：[{ttype}] {tid}", "[AI部署] ")
                elif res.get("cancelled"):
                    self.engine.log("info", f"已取消部署：[{ttype}] {tid}", "[AI部署] ")
                else:
                    self.engine.log("error", f"部署失败：[{ttype}] {tid} -> {res.get('error')}", "[AI部署] ")
                self._push_event("model_deploy_done", payload)
            finally:
                finish_deploy_job(job_id)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True, "job_id": job_id}

    def cancel_model_deploy(self, job_id: str) -> dict[str, Any]:
        cancelled = cancel_deploy_job(str(job_id or ""))
        return {"ok": True, "cancelled": cancelled}

    def uninstall_ai_model(self, target_type: str, target_id: str) -> dict[str, Any]:
        ttype = (target_type or "").strip().lower()
        tid = (target_id or "").strip()
        if ttype == "whisper":
            res = uninstall_whisper_model(tid)
        elif ttype == "voice":
            res = uninstall_voice_model(tid)
        elif ttype == "digital_human":
            res = uninstall_digital_human_model(tid)
        else:
            return {"ok": False, "error": "未知模型类型"}
        dev = self.settings.ai_compute_device
        return {
            **res,
            "hardware": detect_hardware(dev),
            "runtime_summary": get_runtime_storage_summary(dev),
            "whisper_models": get_whisper_models_catalog(dev),
            "voice_models": get_voice_models_catalog(dev),
            "digital_human_models": get_digital_human_models_catalog(dev),
        }

    def unload_ai_workers(self) -> dict[str, Any]:
        WORKER_POOL.unload_all()
        clear_whisper_cache()
        self.engine.log("app", "已卸载驻留 AI 推理进程并释放显存/内存", "[AI算力] ")
        return {"ok": True}

    # --------------------------------------------------------------- history & favorites
    def remove_history(self, item_id: str) -> dict[str, Any]:
        # Also forget the download-archive entry, otherwise re-downloading
        # the same link is silently skipped by yt-dlp forever.
        item = next((x for x in self.history.all() if x.get("id") == item_id), None)
        self.history.remove_by("id", item_id)
        if item and item.get("video_id"):
            remove_archive_entries({str(item["video_id"])})
        return {"ok": True, "history": self._hydrate_thumbs(self.history.all())}

    def clear_history(self) -> dict[str, Any]:
        self.history.clear()
        clear_archive()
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

    # --------------------------------------------------------------- Subtitle & Voice Cloning Studio
    def studio_list_recent_media(self) -> dict[str, Any]:
        """Return recently downloaded videos from task queue and download history for 1-click import."""
        vid_exts = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi"}
        seen: set[str] = set()
        items: list[dict[str, Any]] = []

        def add_candidate(rec: dict[str, Any], source: str) -> None:
            fp = str(rec.get("filepath") or "").strip()
            if not fp or not os.path.isfile(fp):
                return
            ext = os.path.splitext(fp)[1].lower()
            if ext not in vid_exts:
                return
            norm = os.path.normcase(os.path.normpath(fp))
            if norm in seen:
                return
            seen.add(norm)
            thumb = rec.get("thumb_data") or ""
            if not thumb and rec.get("thumb_path"):
                thumb = load_thumb_data_uri(str(rec.get("thumb_path")))
            items.append({
                "filepath": os.path.normpath(fp),
                "name": os.path.basename(fp),
                "title": str(rec.get("title") or os.path.basename(fp)),
                "quality_tag": str(rec.get("quality_tag") or ext.lstrip(".").upper()),
                "duration_str": str(rec.get("duration_str") or ""),
                "size_text": str(rec.get("size_text") or ""),
                "thumb_data": thumb,
                "source": source,
                "created_at": int(rec.get("created_at") or 0),
            })

        for t in self.engine.list_tasks():
            if t.get("state") == "finished":
                add_candidate(t, "queue")
        for h in self.history.all():
            add_candidate(h, "history")

        return {"ok": True, "items": items[:30]}

    def studio_pick_video(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=(
                "视频文件 (*.mp4;*.mkv;*.mov;*.webm;*.m4v;*.avi)",
                "所有文件 (*.*)",
            ),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        return self.studio_load_video(os.path.normpath(res[0]))

    def studio_load_video(self, filepath: str) -> dict[str, Any]:
        fp = str(filepath or "").strip()
        if not fp or not os.path.isfile(fp):
            return {"ok": False, "error": "视频文件不存在或已被移动"}
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg，请先配置 FFmpeg 路径"}
        info = probe_media_info(fp, ff, with_peaks=True)
        if not info.get("ok"):
            return info
        info["url"] = self.media_server.register(fp)

        # Check if a matching .srt already exists alongside the video
        existing_cues: list[dict[str, Any]] = []
        existing_srt = ""
        subs = find_downloaded_subtitles(fp)
        if subs:
            try:
                parsed = parse_subtitle_file(subs[0])
                if parsed:
                    existing_srt = str(subs[0])
                    existing_cues = [
                        {"id": i + 1, "start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text}
                        for i, c in enumerate(parsed)
                    ]
            except Exception:
                pass
        info["existing_srt"] = existing_srt
        info["existing_cues"] = existing_cues
        self.engine.log("app", f"字幕编辑加载素材：{info['name']} ({info['width']}x{info['height']}, {info['duration']}s)", "[字幕编辑] ")
        return info

    def studio_import_srt(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=("字幕文件 (*.srt;*.vtt)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        from pathlib import Path as _P
        sp = _P(res[0])
        cues = parse_subtitle_file(sp)
        if not cues:
            return {"ok": False, "error": "未能从该字幕文件解析出有效时间轴字幕"}
        return {
            "ok": True,
            "name": sp.name,
            "path": str(sp),
            "cues": [
                {"id": i + 1, "start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text}
                for i, c in enumerate(cues)
            ],
        }

    def studio_detect_language(self, video_path: str) -> dict[str, Any]:
        fp = str(video_path or "").strip()
        if not fp or not os.path.isfile(fp):
            return {"ok": False, "error": "请先添加视频素材"}
        ff = find_ffmpeg(self.settings)

        def worker() -> None:
            self._push_event("studio_progress", {"percent": 20, "message": "正在自动检测视频人声语言..."})
            res = detect_media_language(
                fp,
                ffmpeg_bin=ff,
                model_size=self.settings.whisper_model or "base",
                proxy=self.settings.proxy,
                device_pref=self.settings.ai_compute_device,
            )
            if res.get("ok"):
                self.engine.log(
                    "app",
                    f"自动检测语言：{res['label']} ({int(res['probability'] * 100)}%)",
                    "[字幕编辑] ",
                )
            self._push_event("studio_lang_detected", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_recognize_subtitles(
        self,
        video_path: str,
        language: str = "auto",
        model_size: str = "",
    ) -> dict[str, Any]:
        fp = str(video_path or "").strip()
        if not fp or not os.path.isfile(fp):
            return {"ok": False, "error": "请先添加视频素材"}
        ff = find_ffmpeg(self.settings)
        mdl = (model_size or "").strip() or self.settings.whisper_model or "base"

        def worker() -> None:
            from pathlib import Path as _P
            out_srt = studio_cache_dir() / f"asr_{int(time.time() * 1000)}.srt"
            self.engine.log("app", f"开始识别字幕：{_P(fp).name} (语言={language}, 模型={mdl})", "[字幕编辑] ")
            res = transcribe_video_to_srt(
                fp,
                ffmpeg_bin=ff,
                model_size=mdl,
                proxy=self.settings.proxy,
                language=None if language in ("", "auto") else language,
                out_srt=out_srt,
                on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
                device_pref=self.settings.ai_compute_device,
            )
            if res.get("ok"):
                self.engine.log(
                    "app",
                    f"字幕识别完成：{res.get('language_label')} · 共 {res.get('cue_count')} 条并已对齐时间线",
                    "[字幕编辑] ",
                )
            else:
                self.engine.log("warning", res.get("error", "字幕识别失败"), "[字幕编辑] ")
            self._push_event("studio_asr_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_translate_cues(
        self,
        cues: list[dict[str, Any]],
        target_lang: str = "en",
        mode: str = "bilingual",
    ) -> dict[str, Any]:
        if not cues:
            return {"ok": False, "error": "当前没有可翻译的字幕"}

        def worker() -> None:
            tmp_in = studio_cache_dir() / f"tr_in_{int(time.time() * 1000)}.srt"
            tmp_out = studio_cache_dir() / f"tr_out_{int(time.time() * 1000)}.srt"
            try:
                cue_objs = [
                    Cue(
                        max(0, int(c.get("start_ms", 0))),
                        max(int(c.get("start_ms", 0)) + 200, int(c.get("end_ms", 1000))),
                        str(c.get("text") or "").strip(),
                    )
                    for c in cues
                    if str(c.get("text") or "").strip()
                ]
                write_srt(cue_objs, tmp_in)
                res = translate_subtitle_file(
                    tmp_in,
                    target_lang=target_lang,
                    mode=mode,
                    proxy=self.settings.proxy,
                    out_path=tmp_out,
                    on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
                )
                if res.get("ok"):
                    parsed = parse_subtitle_file(tmp_out)
                    self._push_event("studio_translate_done", {
                        "ok": True,
                        "cues": [
                            {"id": i + 1, "start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text}
                            for i, c in enumerate(parsed)
                        ],
                        "target_lang": target_lang,
                        "mode": mode,
                    })
                else:
                    self._push_event("studio_translate_done", res)
            except Exception as e:
                self._push_event("studio_translate_done", {"ok": False, "error": f"翻译异常：{e}"})
            finally:
                tmp_in.unlink(missing_ok=True)
                tmp_out.unlink(missing_ok=True)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_export_srt(self, cues: list[dict[str, Any]], stem: str = "subtitle") -> dict[str, Any]:
        return export_studio_srt(cues, self.settings.output_dir or default_download_dir(), stem or "subtitle")

    # -- Audio Separation (FFmpeg + sherpa-onnx UVR)
    def studio_extract_audio(self, video_path: str, fmt: str = "mp3") -> dict[str, Any]:
        ff = find_ffmpeg(self.settings)
        res = extract_original_audio(
            video_path,
            ff,
            out_format=fmt,
            out_dir=self.settings.output_dir or default_download_dir(),
        )
        if res.get("ok"):
            self.engine.log("app", f"已分离原视频音频：{res['output_path']}", "[音频分离] ")
        return res

    def studio_separate_vocals(self, video_path: str) -> dict[str, Any]:
        fp = str(video_path or "").strip()
        if not fp or not os.path.isfile(fp):
            return {"ok": False, "error": "请先添加视频素材"}
        ff = find_ffmpeg(self.settings)

        def worker() -> None:
            self.engine.log("app", f"开始 AI 分离人声与伴奏：{os.path.basename(fp)}", "[音频分离] ")
            res = separate_vocals_and_bgm(
                fp,
                ff,
                proxy=self.settings.proxy,
                on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok"):
                res["vocals_url"] = self.media_server.register(res["vocals_path"])
                res["bgm_url"] = self.media_server.register(res["bgm_path"])
                res["studio_models"] = get_studio_model_status()
                self.engine.log("app", "AI 人声与伴奏分离完成", "[音频分离] ")
            else:
                self.engine.log("error", res.get("error", "AI 音频分离失败"), "[音频分离] ")
            self._push_event("studio_separate_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_export_stem(self, stem_path: str, source_stem: str, tag: str) -> dict[str, Any]:
        res = export_stem_file(
            stem_path,
            self.settings.output_dir or default_download_dir(),
            source_stem or "audio",
            tag or "音频",
        )
        if res.get("ok"):
            self.engine.log("app", f"已导出分离音轨：{res['output_path']}", "[音频分离] ")
        return res

    # -- Voice Cloning & Saved Voice Library (sherpa-onnx ZipVoice)
    def studio_pick_voice_sample(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=(
                "音频或视频文件 (*.wav;*.mp3;*.m4a;*.flac;*.ogg;*.aac;*.mp4;*.mkv;*.mov)",
                "所有文件 (*.*)",
            ),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        fp = os.path.normpath(res[0])
        return {"ok": True, "path": fp, "name": os.path.basename(fp)}

    def studio_prepare_voice_sample(
        self,
        src_path: str,
        start_sec: float = 0.0,
        duration_sec: float = 12.0,
    ) -> dict[str, Any]:
        fp = str(src_path or "").strip()
        if not fp or not os.path.isfile(fp):
            return {"ok": False, "error": "请先上传一段参考语音"}
        ff = find_ffmpeg(self.settings)

        def worker() -> None:
            res = prepare_voice_reference(
                fp,
                ff,
                start_sec=float(start_sec or 0.0),
                duration_sec=float(duration_sec or 12.0),
                whisper_model=self.settings.whisper_model or "base",
                proxy=self.settings.proxy,
                on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok"):
                res["audio_url"] = self.media_server.register(res["wav_path"])
            self._push_event("studio_voice_ref_ready", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_save_voice(
        self,
        name: str,
        wav_path: str,
        prompt_text: str,
        language: str = "zh",
    ) -> dict[str, Any]:
        res = save_voice_profile(name, wav_path, prompt_text, language)
        if res.get("ok"):
            res["voices"] = self._hydrate_voices(res["voices"])
            if res.get("voice"):
                res["voice"]["audio_url"] = self.media_server.register(res["voice"]["wav_path"])
            self.engine.log("app", f"已保存克隆音色：{res['voice']['name']}", "[声音克隆] ")
        return res

    def studio_rename_voice(self, voice_id: str, new_name: str) -> dict[str, Any]:
        res = rename_voice_profile(voice_id, new_name)
        if res.get("ok"):
            res["voices"] = self._hydrate_voices(res["voices"])
        return res

    def studio_delete_voice(self, voice_id: str) -> dict[str, Any]:
        res = delete_voice_profile(voice_id)
        if res.get("ok"):
            res["voices"] = self._hydrate_voices(res["voices"])
        return res

    def studio_download_voice_model(self, model_id: str) -> dict[str, Any]:
        mid = str(model_id or "").strip()
        if not mid:
            return {"ok": False, "error": "请选择模型"}

        def worker() -> None:
            try:
                self.engine.log("app", f"开始下载高精度声音克隆模型：{mid}", "[声音克隆] ")
                ensure_voice_model(
                    mid,
                    proxy=self.settings.proxy,
                    on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
                )
                self.engine.log("app", f"声音克隆模型已就绪：{mid}", "[声音克隆] ")
                self._push_event("studio_model_downloaded", {
                    "ok": True,
                    "model_id": mid,
                    "voice_models": get_voice_models_catalog(),
                })
            except Exception as e:
                self.engine.log("error", f"模型下载失败：{e}", "[声音克隆] ")
                self._push_event("studio_model_downloaded", {"ok": False, "model_id": mid, "error": str(e)})

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_synthesize_speech(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = payload or {}
        voice_id = str(p.get("voice_id") or "")
        text = str(p.get("text") or "").strip()
        model_id = str(p.get("model_id") or "zipvoice_distill_int8")
        speed = float(p.get("speed") or 1.0)
        num_steps = int(p["num_steps"]) if p.get("num_steps") else None
        guidance_scale = float(p["guidance_scale"]) if p.get("guidance_scale") is not None else None
        prosody_style = str(p.get("prosody_style") or "auto")
        instruct_text = str(p.get("instruct_text") or "")
        speaker = str(p.get("speaker") or "")
        voice_design = str(p.get("voice_design") or "")
        api_url = str(p.get("api_url") or "")
        api_key = str(p.get("api_key") or "")
        offset_sec = max(0.0, float(p.get("offset_sec") or 0.0))
        spec = VOICE_MODEL_BY_ID.get(model_id) or {}
        needs_ref = bool(spec.get("needs_ref_voice", True))
        if not text:
            return {"ok": False, "error": "请输入要生成的配音文字"}
        if needs_ref and not voice_id:
            return {"ok": False, "error": "请先选择或克隆保存一个参考音色"}
        ff = find_ffmpeg(self.settings)

        def worker() -> None:
            self.engine.log("app", f"开始声音克隆合成（模型={model_id} · {len(text)} 字）...", "[声音克隆] ")
            res = synthesize_with_voice(
                voice_id,
                text,
                model_id=model_id,
                speed=speed,
                num_steps=num_steps,
                guidance_scale=guidance_scale,
                prosody_style=prosody_style,
                instruct_text=instruct_text,
                speaker=speaker,
                voice_design=voice_design,
                api_url=api_url,
                api_key=api_key,
                device_pref=self.settings.ai_compute_device,
                proxy=self.settings.proxy,
                ffmpeg_bin=ff,
                on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok"):
                clip = {
                    "id": f"vc_{int(time.time() * 1000)}",
                    "path": res["path"],
                    "url": self.media_server.register(res["path"]),
                    "voice_id": res["voice_id"],
                    "voice_name": res["voice_name"],
                    "text": res["text"],
                    "duration": res["duration"],
                    "offset_sec": round(offset_sec, 3),
                    "speed": 1.0,
                    "volume": 1.0,
                    "peaks": res.get("peaks") or [],
                }
                self.engine.log("app", f"克隆语音生成完成（{clip['duration']}s）", "[声音克隆] ")
                self._push_event("studio_tts_done", {
                    "ok": True,
                    "clip": clip,
                    "studio_models": get_studio_model_status(),
                    "voice_models": get_voice_models_catalog(self.settings.ai_compute_device),
                })
            else:
                self.engine.log("error", res.get("error", "克隆合成失败"), "[声音克隆] ")
                self._push_event("studio_tts_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_synthesize_subtitles(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = payload or {}
        voice_id = str(p.get("voice_id") or "")
        cues = p.get("cues") or []
        model_id = str(p.get("model_id") or "zipvoice_distill_int8")
        speed = float(p.get("speed") or 1.0)
        num_steps = int(p["num_steps"]) if p.get("num_steps") else None
        guidance_scale = float(p["guidance_scale"]) if p.get("guidance_scale") is not None else None
        prosody_style = str(p.get("prosody_style") or "auto")
        instruct_text = str(p.get("instruct_text") or "")
        speaker = str(p.get("speaker") or "")
        voice_design = str(p.get("voice_design") or "")
        api_url = str(p.get("api_url") or "")
        api_key = str(p.get("api_key") or "")
        auto_fit = bool(p.get("auto_fit_timing", True))
        spec = VOICE_MODEL_BY_ID.get(model_id) or {}
        needs_ref = bool(spec.get("needs_ref_voice", True))
        if not cues:
            return {"ok": False, "error": "请先识别或添加字幕后再批量生成"}
        if needs_ref and not voice_id:
            return {"ok": False, "error": "请先选择或保存一个参考音色"}
        ff = find_ffmpeg(self.settings)

        def worker() -> None:
            self.engine.log("app", f"开始按 {len(cues)} 条字幕时间线批量生成克隆配音（模型={model_id}）...", "[声音克隆] ")
            res = synthesize_subtitles_batch(
                voice_id,
                cues,
                model_id=model_id,
                speed=speed,
                num_steps=num_steps,
                guidance_scale=guidance_scale,
                prosody_style=prosody_style,
                instruct_text=instruct_text,
                speaker=speaker,
                voice_design=voice_design,
                api_url=api_url,
                api_key=api_key,
                device_pref=self.settings.ai_compute_device,
                auto_fit_timing=auto_fit,
                proxy=self.settings.proxy,
                ffmpeg_bin=ff,
                on_progress=lambda pct, msg: self._push_event("studio_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok"):
                for clip in res["clips"]:
                    clip["url"] = self.media_server.register(clip["path"])
                res["studio_models"] = get_studio_model_status()
                res["voice_models"] = get_voice_models_catalog(self.settings.ai_compute_device)
                self.engine.log("app", f"批量字幕克隆配音完成（共 {len(res['clips'])} 段）", "[声音克隆] ")
            else:
                self.engine.log("error", res.get("error", "批量克隆配音失败"), "[声音克隆] ")
            self._push_event("studio_tts_batch_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def studio_export_audio_clip(self, clip_path: str, label: str = "克隆配音") -> dict[str, Any]:
        return export_stem_file(
            clip_path,
            self.settings.output_dir or default_download_dir(),
            label or "克隆配音",
            "导出",
        )

    def studio_export_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        vp = str((payload or {}).get("video_path") or "").strip()
        if not vp or not os.path.isfile(vp):
            return {"ok": False, "error": "请先添加视频素材"}
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg"}

        def worker() -> None:
            self.engine.log("app", f"开始导出字幕编辑成品视频：{os.path.basename(vp)}", "[字幕编辑] ")
            res = export_studio_video(
                video_path=vp,
                ffmpeg_bin=ff,
                out_dir=self.settings.output_dir or default_download_dir(),
                subtitle_overlays=(payload or {}).get("subtitle_overlays") or [],
                cues_for_srt=(payload or {}).get("cues") or [],
                export_srt_alongside=bool((payload or {}).get("export_srt", True)),
                orig_audio_mode=str((payload or {}).get("orig_audio_mode") or "original"),
                orig_audio_path=str((payload or {}).get("orig_audio_path") or ""),
                orig_audio_volume=float((payload or {}).get("orig_audio_volume", 1.0)),
                voice_clips=(payload or {}).get("voice_clips") or [],
                on_progress=lambda pct, msg: self._push_event("studio_export_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok"):
                self.engine.log("app", f"成品视频导出完成：{res['output_path']}", "[字幕编辑] ")
            else:
                self.engine.log("error", res.get("error", "视频导出失败"), "[字幕编辑] ")
            self._push_event("studio_export_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    # --------------------------------------------------------------- Digital Human Studio (EchoMimic / LatentSync / LivePortrait / Hallo / InfiniteTalk)
    def dh_pick_source(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=(
                "人物图片或视频 (*.jpg;*.jpeg;*.png;*.webp;*.mp4;*.mkv;*.mov;*.webm;*.m4v)",
                "图片文件 (*.jpg;*.jpeg;*.png;*.webp)",
                "视频文件 (*.mp4;*.mkv;*.mov;*.webm;*.m4v)",
                "所有文件 (*.*)",
            ),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        return self.dh_load_source(os.path.normpath(res[0]))

    def dh_load_source(self, filepath: str) -> dict[str, Any]:
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg，请先配置 FFmpeg"}
        info = probe_avatar_source(filepath, ff)
        if not info.get("ok"):
            return info
        info["url"] = self.media_server.register(info["path"])
        self.engine.log("app", f"数字人加载形象素材：{info['name']} ({info['media_type']} {info['width']}x{info['height']})", "[数字人] ")
        return info

    def dh_pick_driving_video(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=("驱动动作视频 (*.mp4;*.mkv;*.mov;*.webm)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        fp = os.path.normpath(res[0])
        ff = find_ffmpeg(self.settings)
        info = probe_avatar_source(fp, ff) if ff else {"ok": True, "path": fp, "name": os.path.basename(fp)}
        if info.get("ok"):
            info["url"] = self.media_server.register(info["path"])
        return info

    def dh_pick_audio(self) -> dict[str, Any]:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=self.settings.output_dir or default_download_dir(),
            file_types=(
                "音频或视频文件 (*.wav;*.mp3;*.m4a;*.flac;*.ogg;*.aac;*.mp4;*.mkv;*.mov)",
                "所有文件 (*.*)",
            ),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        return self.dh_load_audio(os.path.normpath(res[0]))

    def dh_load_audio(self, filepath: str) -> dict[str, Any]:
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg"}
        info = probe_driving_audio(filepath, ff)
        if not info.get("ok"):
            return info
        info["url"] = self.media_server.register(info["path"])
        self.engine.log("app", f"数字人加载驱动音频：{info['name']} ({info['duration']}s)", "[数字人] ")
        return info

    def dh_generate(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = payload or {}
        model_id = str(p.get("model_id") or "dh_quick_compose")
        source_path = str(p.get("source_path") or "").strip()
        audio_path = str(p.get("audio_path") or "").strip()
        ff = find_ffmpeg(self.settings)
        if not ff:
            return {"ok": False, "error": "未检测到 FFmpeg"}
        if not source_path or not os.path.isfile(source_path):
            return {"ok": False, "error": "请先上传人物图片或视频素材"}

        def worker() -> None:
            self.engine.log("app", f"开始生成数字人视频（引擎={model_id}）...", "[数字人] ")
            res = generate_digital_human(
                model_id=model_id,
                source_path=source_path,
                audio_path=audio_path,
                driving_video_path=str(p.get("driving_video_path") or ""),
                bgm_path=str(p.get("bgm_path") or ""),
                bgm_volume=float(p.get("bgm_volume") or 0.0),
                prompt=str(p.get("prompt") or ""),
                resolution=str(p.get("resolution") or "auto"),
                fps=int(p.get("fps") or 25),
                steps=int(p.get("steps") or 20),
                audio_cfg=float(p.get("audio_cfg") or 2.5),
                visual_cfg=float(p.get("visual_cfg") or 4.0),
                motion_scale=float(p.get("motion_scale") or 1.0),
                seed=int(p.get("seed") if p.get("seed") is not None else -1),
                face_enhance=bool(p.get("face_enhance", True)),
                low_vram=bool(p.get("low_vram", True)),
                api_url=str(p.get("api_url") or ""),
                api_key=str(p.get("api_key") or ""),
                device_pref=self.settings.ai_compute_device,
                ffmpeg_bin=ff,
                out_dir=self.settings.output_dir or default_download_dir(),
                on_progress=lambda pct, msg: self._push_event("dh_progress", {"percent": pct, "message": msg}),
            )
            if res.get("ok") and res.get("output_path"):
                res["url"] = self.media_server.register(res["output_path"])
                self.engine.log("app", f"数字人视频生成完成：{res['output_path']}", "[数字人] ")
            else:
                self.engine.log("error", res.get("error", "数字人生成失败"), "[数字人] ")
            self._push_event("dh_done", res)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def dh_cancel(self) -> dict[str, Any]:
        cancel_digital_human_generation()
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
        WORKER_POOL.unload_all()
        self.media_server.shutdown()
        self.settings.save()
        self.engine.shutdown()
