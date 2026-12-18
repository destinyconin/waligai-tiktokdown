"""Core async engine for video metadata extraction and concurrent yt-dlp downloads."""
from __future__ import annotations

import base64
import hashlib
import json
import optparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from yt_dlp.utils import DownloadCancelled

from .douyin_patch import install_douyin_patch, resolve_douyin_url
from .edge_cookies import (
    BROWSER_DISPLAY_NAMES,
    detect_installed_browsers,
    detect_site_from_url,
    edge_cookies_path,
)
from .hardware import detect_hardware
from .options import (
    AUDIO_ONLY_EXTS,
    build_download_args,
    extract_format_options,
    find_ffmpeg,
    find_js_runtime,
    fmt_bytes,
    fmt_duration,
    get_video_format_preset,
    network_args,
)
from .phash_tool import process_media_ffmpeg
from .storage import JsonListStore, Settings, thumbs_dir
from .subtitles import (
    TARGET_BY_CODE,
    burn_srt_into_video,
    embed_srt_into_video,
    find_downloaded_subtitles,
    retime_srt_file,
    transcribe_video_to_srt,
    translate_subtitle_file,
)

install_douyin_patch()

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"'）】》\]]+", re.IGNORECASE)

PP_LABELS = {
    "Merger": "合并音视频",
    "FFmpegMerger": "合并音视频",
    "FFmpegExtractAudio": "提取音轨",
    "EmbedThumbnail": "写入封面",
    "FFmpegMetadata": "写入元数据",
    "FFmpegEmbedSubtitle": "嵌入字幕",
    "FFmpegSubtitlesConvertor": "转换字幕",
    "FFmpegThumbnailsConvertor": "处理封面",
    "FFmpegVideoRemuxer": "封装转换",
    "FFmpegVideoConvertor": "视频转码",
    "FFmpegFixupM3u8": "修复流封装",
    "FFmpegFixupM4a": "修复音频封装",
    "FFmpegFixupTimestamp": "修复时间戳",
    "SponsorBlock": "分析赞助片段",
    "ModifyChapters": "移除赞助片段",
    "MoveFiles": "整理文件",
}


def clean_text(msg: Any) -> str:
    return ANSI_RE.sub("", str(msg)).strip()


def extract_urls(text: str) -> list[str]:
    """Smartly extract URLs even from Douyin/Xiaohongshu/Bilibili share texts."""
    if not text or not text.strip():
        return []
    found = URL_EXTRACT_RE.findall(text)
    if not found:
        # Fallback: split lines for bare domains/IDs
        found = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    seen: set[str] = set()
    out: list[str] = []
    for u in found:
        u = u.rstrip(".,;:!?)）】》'\"")
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _cookie_source_label(source_id: str) -> str:
    cs = (source_id or "").strip()
    if cs == "builtin":
        return "内置同步 Cookies"
    if cs == "none":
        return "访客模式（无 Cookie）"
    if cs.startswith("browser:"):
        br = cs.split(":", 1)[1].strip().lower()
        return f"{BROWSER_DISPLAY_NAMES.get(br, br)} Cookies"
    if cs.startswith("file:"):
        return f"文件 ({Path(cs.split(':', 1)[1].strip()).name})"
    return cs or "默认"


def build_cookie_candidates(settings: Settings, preferred_source: str | None = None) -> list[tuple[str, str]]:
    """Build ordered, deduplicated list of (source_id, label) cookie candidates.

    Starts with preferred_source (if specified), then the user's configured primary source.
    When settings.cookies_auto_fallback is enabled, appends other available sources (builtin vault,
    installed desktop browsers, and finally guest mode) so users never have to manually bounce
    between Chrome and Edge for x.com / YouTube / Douyin links.
    """
    ordered: list[str] = []

    def add(src: str) -> None:
        s = (src or "").strip()
        if s and s not in ordered:
            ordered.append(s)

    if preferred_source:
        add(preferred_source)

    if settings.cookies_browser:
        add(f"browser:{settings.cookies_browser.strip().lower()}")
    elif settings.cookies_file.strip():
        add(f"file:{settings.cookies_file.strip()}")
    elif settings.auto_sync_edge_cookies:
        ec = edge_cookies_path()
        add("builtin" if (ec.is_file() and ec.stat().st_size > 0) else "none")
    else:
        add("none")

    if settings.cookies_auto_fallback:
        ec = edge_cookies_path()
        if ec.is_file() and ec.stat().st_size > 0:
            add("builtin")
        if settings.cookies_file.strip() and os.path.isfile(settings.cookies_file.strip()):
            add(f"file:{settings.cookies_file.strip()}")
        installed = detect_installed_browsers()
        for br in ("chrome", "edge", "firefox", "brave", "vivaldi", "opera"):
            if br in installed:
                add(f"browser:{br}")
        add("none")

    return [(cid, _cookie_source_label(cid)) for cid in ordered]


def _is_browser_db_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(k in low for k in ("could not copy", "dpapi", "failed to decrypt", "app-bound", "cookie database", "could not find chrome", "could not find edge", "could not find firefox", "could not find brave", "v20"))


def is_cookie_error(msg: str, url: str = "") -> bool:
    low = (msg or "").lower()
    if any(k in low for k in ("unsupported url", "proxy", "timed out", "getaddrinfo failed", "name or service not known")):
        return False
    keywords = (
        "fresh cookies",
        "cookies",
        "sign in to confirm",
        "not a bot",
        "http error 401",
        "http error 403",
        "http error 412",
        "http error 429",
        "rate limit",
        "too many requests",
        "precondition failed",
        "login required",
        "log in",
        "sign in",
        "account is required",
        "age-restricted",
        "nsfw",
        "protected",
        "guest token",
        "authorization",
        "authenticate",
        "unable to extract webpage",
        "requested format is not available",
        "could not copy",
        "dpapi",
        "failed to decrypt",
        "v20",
        "no status found",
        "error(s) while querying api",
    )
    if any(k in low for k in keywords):
        return True
    site = detect_site_from_url(url)
    if site["key"] == "x" and any(k in low for k in ("no video could be found", "http error 404", "unable to download", "twitter")):
        return True
    return False


def friendly_error_hint(msg: str, url: str = "", tried_sources: list[str] | None = None) -> str:
    low = (msg or "").lower()
    site = detect_site_from_url(url)
    tried_note = ""
    if tried_sources and len(tried_sources) > 1:
        tried_note = f"（已自动依次尝试：{' → '.join(tried_sources)}）"

    if "仅下载到纯音频文件" in low:
        return "为避免误存无画面的纯音频，任务已拦截。请确认：① 已安装 FFmpeg（用于合并 YouTube 分离的音视频流）；② 点击上方「Cookies」已同步登录；③ 本机已安装 Deno / Node.js 供 YouTube 解析视频流。"
    if "ffmpeg" in low and ("not found" in low or "is not installed" in low):
        return "未找到 FFmpeg：点击「一键安装 FFmpeg / 工具」即可免配置自动下载安装，无需管理员权限。"
    if "proxy" in low or "timed out" in low or "connection" in low:
        return "网络连接失败或超时：请检查网络或在「设置 / 代理」中配置可用代理地址（如 http://127.0.0.1:7890）。"
    if "unsupported url" in low:
        return "暂不支持该链接格式，请确认复制的是完整的视频页面地址。"
    if site["key"] == "x":
        if _is_browser_db_error(low):
            return f"外部浏览器锁定或加密了 Cookie 数据库{tried_note}。最稳方法：① 点右上角「去登录/同步 X / Twitter」→ ② 在弹出窗口登录 X 账号 → ③ 关闭窗口即可自动保存并重试！"
        return f"X / Twitter 限制了当前访问（常见原因：未登录、限流、敏感/年龄限制内容或 Cookie 失效）{tried_note}。操作：① 点击「去登录/同步 X / Twitter」→ ② 在弹出窗口登录并确认能看到该视频 → ③ 直接关闭窗口，程序会自动保存并重新解析。"
    if "fresh cookies" in low or ("douyin" in low and ("cookie" in low or "detail json" in low)):
        return f"抖音需要最新的 Cookies（不强制登录，通过一次页面加载/验证即可）{tried_note}：① 点击「去登录/同步 抖音」→ ② 等待页面加载或通过滑块验证 → ③ 关闭窗口自动保存并重试。"
    if "sign in to confirm" in low or "not a bot" in low:
        return f"YouTube 触发了人机验证{tried_note}：① 点击「去登录/同步 YouTube」→ ② 在弹出窗口登录 Google 账号 → ③ 关闭窗口自动保存并重试。"
    if "http error 412" in low or "precondition failed" in low:
        return f"B站返回 412 风控拦截{tried_note}：① 点击「去登录/同步 B站」→ ② 登录账号并刷新 → ③ 关闭窗口自动保存并重试。"
    if _is_browser_db_error(low):
        return f"外部浏览器（Chrome / Edge 等）正在运行锁定或启用了加密，无法直接读取{tried_note}。建议点击「去登录/同步 {site['label']}」使用内置窗口登录，无需关闭外部浏览器即可长期保存。"
    if "requested format is not available" in low:
        if site["key"] == "youtube" and not find_js_runtime().get("ok"):
            return f"YouTube 未返回可用高清视频流：检测到本机尚未安装 Deno / Node.js 运行时，请点击「一键安装工具」安装 Deno（约 42 MB），或同步 YouTube Cookies 后重试。"
        return f"未能匹配到可用视频流{tried_note}：建议点击「去登录/同步 {site['label']}」同步登录态，或打开「Cookies 中心」切换/合并其他浏览器。"
    if is_cookie_error(msg, url):
        return f"该链接需要有效的 {site['label']} 登录态 / Cookies{tried_note}：① 点击「去登录/同步 {site['label']}」→ ② 在弹出窗口登录或刷新 → ③ 关闭窗口即可自动保存并重新解析。"
    return ""


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _find_ffprobe(ffmpeg_bin: str) -> str:
    if ffmpeg_bin:
        p = Path(ffmpeg_bin)
        cand = p.with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if cand.is_file():
            return str(cand)
    return shutil.which("ffprobe") or ""


def probe_media_streams(ffmpeg_bin: str, media_path: str | Path) -> dict[str, Any] | None:
    """Return lightweight video/audio stream codec info via ffprobe, or None if unavailable."""
    fp = _find_ffprobe(ffmpeg_bin)
    if not fp or not os.path.isfile(str(media_path)):
        return None
    try:
        r = subprocess.run(
            [
                fp, "-v", "error",
                "-show_entries", "stream=codec_type,codec_name,codec_tag_string,pix_fmt,width,height",
                "-of", "json",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_no_window_flags(),
        )
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout or "{}")
        streams = data.get("streams") or []
    except Exception:
        return None

    v_stream = next((s for s in streams if s.get("codec_type") == "video" and s.get("codec_name") not in ("mjpeg", "png", "bmp")), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    s_stream = next((s for s in streams if s.get("codec_type") == "subtitle"), None)
    return {
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "has_subs": s_stream is not None,
        "vcodec": str((v_stream or {}).get("codec_name") or "").lower(),
        "codec_tag": str((v_stream or {}).get("codec_tag_string") or "").lower(),
        "pix_fmt": str((v_stream or {}).get("pix_fmt") or "").lower(),
        "width": int((v_stream or {}).get("width") or 0),
        "height": int((v_stream or {}).get("height") or 0),
        "acodec": str((a_stream or {}).get("codec_name") or "").lower(),
    }


def _muxer_for_ext(ext: str) -> str:
    return {
        "mp4": "mp4",
        "m4v": "ipod",
        "mov": "mov",
        "3gp": "3gp",
        "mkv": "matroska",
        "webm": "webm",
        "avi": "avi",
    }.get(ext, ext)


def convert_video_to_preset(
    src_path: str | Path,
    ffmpeg_bin: str,
    container_id: str,
    *,
    use_nvenc: bool = False,
) -> dict[str, Any]:
    """Ensure a video file matches the target container & codec preset.

    Performs a 0-second skip when already matching, lossless remux (-c copy) when codecs match,
    or minimal FFmpeg transcode (only re-encoding the incompatible track) with yuv420p, hvc1,
    and faststart flags for full iPhone / Android / WeChat / desktop playback compatibility.
    """
    src = Path(src_path)
    preset = get_video_format_preset(container_id)
    target_ext = preset.get("ext") or ""
    if not target_ext or preset["id"] == "auto":
        return {"ok": True, "path": str(src), "action": "skip"}
    if not src.is_file():
        return {"ok": False, "error": "源视频文件不存在"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg，无法转换视频格式", "needs_ffmpeg": True}

    cur_ext = src.suffix.lower().lstrip(".")
    probe = probe_media_streams(ffmpeg_bin, src)
    if probe is not None and not probe["has_video"]:
        return {"ok": False, "error": "源文件不含视频轨，无法转换视频格式", "audio_only": True}

    want_v = preset.get("vcodec") or "copy"
    want_a = preset.get("acodec") or "copy"
    compat_v = set(preset.get("compat_vcodecs") or [])
    compat_a = set(preset.get("compat_acodecs") or [])
    tag_v = preset.get("tag_v") or ""
    faststart = bool(preset.get("faststart"))

    if want_v == "copy":
        v_ok = True
    else:
        need_8bit_420 = want_v in ("h264", "h264_3gp", "hevc")
        pix_ok = (not need_8bit_420) or (not probe) or (not probe["pix_fmt"]) or (probe["pix_fmt"] in ("yuv420p", "yuvj420p", "nv12"))
        v_ok = bool(
            probe
            and probe["vcodec"] in compat_v
            and pix_ok
            and (want_v != "h264_3gp" or (probe["width"] <= 720 and probe["width"] > 0))
        )

    if probe is not None and not probe["has_audio"]:
        a_ok = True
    elif want_a == "copy":
        a_ok = True
    else:
        a_ok = bool(probe and probe["acodec"] in compat_a)

    tag_ok = (tag_v != "hvc1") or (probe is not None and probe["codec_tag"] == "hvc1")
    if cur_ext == target_ext and v_ok and a_ok and tag_ok:
        return {"ok": True, "path": str(src), "action": "skip"}

    def build_cmd(v_encoder_mode: str, out_tmp: Path) -> list[str]:
        cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?"]
        # Video track
        if v_ok:
            cmd += ["-c:v", "copy"]
            if tag_v == "hvc1":
                cmd += ["-tag:v", "hvc1"]
        elif want_v == "h264":
            vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            if v_encoder_mode == "nvenc":
                cmd += ["-vf", vf, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "22", "-pix_fmt", "yuv420p"]
            else:
                cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
            if target_ext in ("mp4", "mov", "m4v"):
                cmd += ["-profile:v", "high"]
        elif want_v == "h264_3gp":
            vf = "scale='min(720,trunc(iw/2)*2)':-2"
            if v_encoder_mode == "mpeg4":
                cmd += ["-vf", vf, "-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p"]
            else:
                cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-profile:v", "baseline", "-level", "3.1", "-pix_fmt", "yuv420p"]
        elif want_v == "hevc":
            vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            if v_encoder_mode == "nvenc":
                cmd += ["-vf", vf, "-c:v", "hevc_nvenc", "-preset", "p4", "-cq", "25", "-pix_fmt", "yuv420p", "-tag:v", "hvc1"]
            else:
                cmd += ["-vf", vf, "-c:v", "libx265", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
        elif want_v == "vp9":
            cmd += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-deadline", "good", "-cpu-used", "4", "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-c:v", "copy"]

        # Audio track
        if probe is None or probe["has_audio"]:
            if a_ok:
                cmd += ["-c:a", "copy"]
            elif want_a == "aac":
                if target_ext == "3gp":
                    cmd += ["-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "96k"]
                else:
                    cmd += ["-c:a", "aac", "-b:a", "192k"]
            elif want_a == "opus":
                cmd += ["-c:a", "libopus", "-b:a", "160k"]
            elif want_a == "mp3":
                cmd += ["-c:a", "libmp3lame", "-q:a", "2"]
            else:
                cmd += ["-c:a", "copy"]

        # Preserve embedded soft subtitles when supported by target container
        if probe and probe["has_subs"]:
            if target_ext in ("mp4", "mov", "m4v"):
                cmd += ["-map", "0:s?", "-c:s", "mov_text"]
            elif target_ext == "mkv":
                cmd += ["-map", "0:s?", "-c:s", "copy"]

        if faststart and target_ext in ("mp4", "mov", "m4v"):
            cmd += ["-movflags", "+faststart"]

        cmd += ["-f", _muxer_for_ext(target_ext), str(out_tmp)]
        return cmd

    attempts: list[str] = []
    if not v_ok and use_nvenc and want_v in ("h264", "hevc"):
        attempts.append("nvenc")
    attempts.append("cpu")
    if not v_ok and want_v == "h264_3gp":
        attempts.append("mpeg4")

    tmp = src.with_name(f".ttd_conv_{os.getpid()}_{time.time_ns()}.{target_ext}")
    last_err = ""
    ok = False
    for mode in attempts:
        try:
            r = subprocess.run(
                build_cmd(mode, tmp),
                capture_output=True,
                text=True,
                creationflags=_no_window_flags(),
            )
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                ok = True
                break
            last_err = (r.stderr or r.stdout or f"exit {r.returncode}").strip()
        except Exception as e:
            last_err = str(e)
        finally:
            if not ok and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    if not ok:
        return {"ok": False, "error": f"FFmpeg 格式转换失败：{last_err[:300]}"}

    if cur_ext == target_ext:
        tmp.replace(src)
        dest = src
    else:
        dest = src.with_suffix(f".{target_ext}")
        if dest.exists() and dest.resolve() != src.resolve():
            idx = 2
            while True:
                cand = src.with_name(f"{src.stem} ({idx}).{target_ext}")
                if not cand.exists():
                    dest = cand
                    break
                idx += 1
        tmp.replace(dest)
        try:
            src.unlink()
        except OSError:
            pass

    return {
        "ok": True,
        "path": str(dest),
        "action": "remux" if (v_ok and a_ok) else "transcode",
        "preset_short": preset.get("short") or target_ext.upper(),
    }


def _parse_ytdlp_opts(args: list[str]) -> tuple[dict[str, Any], list[str]]:
    try:
        parsed = yt_dlp.parse_options(args)
    except SystemExit as e:
        raise ValueError(f"yt-dlp 参数解析失败（代码 {e.code}），请检查「额外参数」设置") from None
    except optparse.OptParseError as e:
        last = str(e).strip().splitlines()[-1]
        raise ValueError(f"yt-dlp 参数错误：{last}") from None
    return dict(parsed.ydl_opts), list(parsed.urls)


def _guess_mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:3] == b"GIF":
        return "image/gif"
    return "image/jpeg"


def _cache_thumbnail(url: str, data: bytes) -> tuple[str, str]:
    """Save thumbnail locally and return (local_path, data_uri)."""
    if not data or len(data) > 4 * 1024 * 1024:
        return "", ""
    mime = _guess_mime(data)
    ext = {"image/png": "png", "image/webp": "webp", "image/gif": "gif"}.get(mime, "jpg")
    digest = hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:16]
    dest = thumbs_dir() / f"{digest}.{ext}"
    try:
        dest.write_bytes(data)
    except OSError:
        pass
    b64 = base64.b64encode(data).decode("ascii")
    return str(dest), f"data:{mime};base64,{b64}"


def load_thumb_data_uri(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    if not p.is_file():
        return ""
    try:
        data = p.read_bytes()
        if len(data) > 4 * 1024 * 1024:
            return ""
        mime = _guess_mime(data)
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    except OSError:
        return ""


class _UserCancelled(DownloadCancelled):
    msg = "用户已取消"

    def __init__(self) -> None:
        super().__init__(self.msg)


class _YdlLogger:
    def __init__(self, emit: Callable[[str, str], None]):
        self._emit = emit
        self.last_error = ""

    def debug(self, msg: str) -> None:
        s = clean_text(msg)
        if not s:
            return
        if s.startswith("[download]") and "%" in s and "ETA" in s:
            return
        if s.startswith("[debug]"):
            self._emit("debug", s)
        else:
            self._emit("info", s)

    def info(self, msg: str) -> None:
        s = clean_text(msg)
        if s:
            self._emit("info", s)

    def warning(self, msg: str) -> None:
        s = clean_text(msg)
        if s:
            self._emit("warning", s)

    def error(self, msg: str) -> None:
        s = clean_text(msg)
        if s:
            self.last_error = s
            self._emit("error", s)


@dataclass
class DownloadTask:
    id: int
    url: str
    args: list[str]
    title: str
    uploader: str
    duration_str: str
    quality_tag: str
    fmt_label: str
    output_dir: str
    thumb_data: str = ""
    thumb_path: str = ""
    state: str = "queued"  # queued | running | postprocessing | finished | error | cancelled
    status_text: str = "等待下载..."
    percent: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    size_text: str = ""
    speed_text: str = ""
    eta_text: str = ""
    filepath: str = ""
    subtitle_path: str = ""
    sub_result_tag: str = ""
    write_subs: bool = False
    translate_subs: bool = False
    translate_target_lang: str = "zh-CN"
    translate_mode: str = "bilingual"
    sub_embed_mode: str = "hard"
    ai_generate_subs: bool = True
    whisper_model: str = "base"
    sub_style: dict[str, Any] = field(default_factory=dict)
    video_mirror: bool = False
    phash_shift: bool = False
    phash_strength: str = "standard"
    phash_video_threshold: int = 20
    phash_audio_threshold: int = 35
    phash_summary: str = ""
    media_kind: str = "video"  # "video" | "audio"
    video_id: str = ""
    extractor: str = ""
    video_container: str = "mp4"
    fmt_result_tag: str = ""
    preferred_cookie_source: str = ""
    error: str = ""
    hint: str = ""
    created_at: int = field(default_factory=lambda: int(time.time()))
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "title": self.title,
            "uploader": self.uploader,
            "duration_str": self.duration_str,
            "quality_tag": self.quality_tag,
            "fmt_label": self.fmt_label,
            "output_dir": self.output_dir,
            "thumb_data": self.thumb_data,
            "state": self.state,
            "status_text": self.status_text,
            "percent": round(float(self.percent or 0.0), 1),
            "downloaded_bytes": self.downloaded_bytes,
            "total_bytes": self.total_bytes,
            "size_text": self.size_text,
            "speed_text": self.speed_text,
            "eta_text": self.eta_text,
            "filepath": self.filepath,
            "subtitle_path": self.subtitle_path,
            "error": self.error,
            "hint": self.hint,
            "created_at": self.created_at,
        }


class DownloadEngine:
    def __init__(
        self,
        settings: Settings,
        history: JsonListStore,
        on_event: Callable[[str, dict[str, Any]], None],
    ):
        self.settings = settings
        self.history = history
        self._emit = on_event
        self._lock = threading.RLock()
        self._file_move_lock = threading.Lock()
        self._tasks: list[DownloadTask] = []
        self._next_id = 1
        self._logs: deque[dict[str, str]] = deque(maxlen=600)
        self._parse_seq = 0
        self._shutdown = False

    # --------------------------------------------------------------- logging
    def log(self, level: str, message: str, prefix: str = "") -> None:
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "level": level,
            "text": f"{prefix}{message}",
        }
        with self._lock:
            self._logs.append(entry)
        self._emit("log", entry)

    def get_logs(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._logs)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()

    # --------------------------------------------------------------- parse
    def parse_url_async(self, raw_text: str, preferred_cookie_source: str = "") -> dict[str, Any]:
        urls = extract_urls(raw_text)
        if not urls:
            return {"ok": False, "error": "请输入有效的视频链接"}
        url = urls[0]
        with self._lock:
            self._parse_seq += 1
            seq = self._parse_seq
        t = threading.Thread(
            target=self._run_parse,
            args=(seq, url, (preferred_cookie_source or "").strip()),
            daemon=True,
        )
        t.start()
        return {"ok": True, "url": url, "seq": seq, "total_urls": len(urls)}

    def _run_parse(self, seq: int, url: str, preferred_cookie_source: str = "") -> None:
        def send_prog(pct: int, msg: str) -> None:
            if seq == self._parse_seq:
                self._emit("parse_progress", {"seq": seq, "percent": pct, "message": msg, "active": True})

        send_prog(15, "正在连接平台并提取视频元数据...")
        self.log("app", f"开始解析：{url}", "[解析] ")
        candidates = build_cookie_candidates(self.settings, preferred_source=preferred_cookie_source or None)
        tried_labels: list[str] = []
        primary_err = ""
        last_err = ""
        used_source_id = candidates[0][0] if candidates else "none"
        used_source_label = candidates[0][1] if candidates else "默认"
        fallback_used = False
        info: dict[str, Any] | None = None
        thumb_path, thumb_data = "", ""

        try:
            for idx, (src_id, src_label) in enumerate(candidates):
                if seq != self._parse_seq:
                    return
                if idx == 0:
                    send_prog(32, f"正在获取视频信息（{src_label}）...")
                else:
                    pct = min(64, 34 + idx * 8)
                    send_prog(pct, f"正在自动切换尝试 {src_label}...")
                    self.log("info", f"主来源受限，自动尝试：{src_label}", "[解析] ")

                args = network_args(self.settings, cookie_source=src_id) + [
                    "--flat-playlist",
                    "--skip-download",
                    "--yes-playlist" if self.settings.yes_playlist else "--no-playlist",
                ]
                opts, _ = _parse_ytdlp_opts(args)
                logger = _YdlLogger(lambda lvl, m: self.log(lvl, m, "[解析] "))
                opts.update(logger=logger, noprogress=True)
                tried_labels.append(src_label)

                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        resolved_url = resolve_douyin_url(url, ydl)
                        cand_info = ydl.extract_info(resolved_url, download=False)
                        if cand_info is None:
                            raise RuntimeError(logger.last_error or "未能获取到视频信息")
                        cand_info = ydl.sanitize_info(cand_info)

                        send_prog(72, "正在加载封面预览与计算体积...")
                        thumb_url = cand_info.get("thumbnail") or ""
                        if not thumb_url:
                            thumbs = cand_info.get("thumbnails") or []
                            if thumbs:
                                thumb_url = thumbs[-1].get("url") or ""
                        if thumb_url:
                            try:
                                with ydl.urlopen(thumb_url) as resp:
                                    thumb_path, thumb_data = _cache_thumbnail(thumb_url, resp.read())
                            except Exception:
                                thumb_path, thumb_data = "", ""

                    info = cand_info
                    used_source_id = src_id
                    used_source_label = src_label
                    fallback_used = idx > 0
                    if fallback_used:
                        self.log("app", f"已自动切换为 {src_label} 解析成功！", "[Cookies] ")
                    break
                except Exception as exc:
                    err_txt = clean_text(getattr(exc, "msg", None) or str(exc)) or logger.last_error or "解析失败"
                    last_err = err_txt
                    if not primary_err or (_is_browser_db_error(primary_err) and not _is_browser_db_error(err_txt)):
                        primary_err = err_txt
                    can_retry = (idx + 1 < len(candidates)) and (is_cookie_error(err_txt, url) or _is_browser_db_error(err_txt))
                    if not can_retry:
                        raise RuntimeError(primary_err or err_txt) from None

            if info is None:
                raise RuntimeError(primary_err or last_err or "未能获取到视频信息")

            if seq != self._parse_seq:
                return

            is_playlist = info.get("_type") == "playlist" or (
                isinstance(info.get("entries"), list) and len(info.get("entries") or []) > 0
            )
            title = info.get("title") or url
            uploader = info.get("uploader") or info.get("channel") or info.get("extractor_key") or ""
            extractor = info.get("extractor_key") or info.get("extractor") or ""

            if is_playlist:
                raw_entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
                entries = []
                for idx, e in enumerate(raw_entries, 1):
                    eurl = e.get("url") or e.get("webpage_url") or e.get("original_url") or ""
                    if eurl and not re.match(r"^[a-z]+://", eurl, re.I):
                        eurl = e.get("webpage_url") or e.get("original_url") or eurl
                    entries.append({
                        "index": e.get("playlist_index") or idx,
                        "title": e.get("title") or eurl,
                        "url": eurl,
                        "duration": e.get("duration") or 0,
                        "duration_str": e.get("duration_string") or fmt_duration(e.get("duration")),
                        "uploader": e.get("uploader") or uploader,
                        "id": e.get("id") or "",
                        "extractor": e.get("extractor_key") or e.get("extractor") or extractor,
                    })
                result = {
                    "seq": seq,
                    "is_playlist": True,
                    "url": info.get("webpage_url") or url,
                    "title": title,
                    "uploader": uploader,
                    "extractor": extractor,
                    "thumb_data": thumb_data,
                    "thumb_path": thumb_path,
                    "entry_count": len(entries),
                    "entries": entries,
                }
            else:
                formats, raw_formats = extract_format_options(
                    info,
                    container=self.settings.container,
                    prefer_compat=self.settings.prefer_compat,
                )
                primary_size = 0
                if formats["video"]:
                    primary_size = formats["video"][0].get("size_bytes") or 0
                upload_date = str(info.get("upload_date") or "")
                if len(upload_date) == 8 and upload_date.isdigit():
                    upload_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"
                dur_str = fmt_duration(info.get("duration")) or info.get("duration_string") or ""
                manual_subs = [k for k in (info.get("subtitles") or {}).keys() if k != "live_chat"]
                auto_subs = [k for k in (info.get("automatic_captions") or {}).keys() if k != "live_chat"]
                sub_parts = []
                if manual_subs:
                    preview_langs = ", ".join(manual_subs[:4]) + ("..." if len(manual_subs) > 4 else "")
                    sub_parts.append(f"官方字幕({preview_langs})")
                if auto_subs:
                    sub_parts.append(f"自动字幕({len(auto_subs)}语种)")
                sub_summary = " / ".join(sub_parts)
                result = {
                    "seq": seq,
                    "is_playlist": False,
                    "url": info.get("webpage_url") or url,
                    "id": info.get("id") or "",
                    "title": title,
                    "uploader": uploader,
                    "extractor": extractor,
                    "duration": info.get("duration") or 0,
                    "duration_str": dur_str,
                    "upload_date": upload_date,
                    "view_count": info.get("view_count"),
                    "size_text": fmt_bytes(primary_size),
                    "thumb_data": thumb_data,
                    "thumb_path": thumb_path,
                    "formats": formats,
                    "raw_formats": raw_formats,
                    "has_subtitles": bool(manual_subs or auto_subs),
                    "subtitles_summary": sub_summary,
                }

            result["cookies_source_used"] = used_source_id
            result["cookies_source_label"] = used_source_label
            result["cookies_fallback_used"] = fallback_used
            send_prog(100, "解析完成")
            self.log("app", f"解析成功：{title}", "[解析] ")
            self._emit("parse_done", result)
        except Exception as e:
            if seq != self._parse_seq:
                return
            err = clean_text(getattr(e, "msg", None) or str(e)) or "解析失败"
            site = detect_site_from_url(url)
            low_err = err.lower()
            hint = friendly_error_hint(err, url=url, tried_sources=tried_labels)
            needs_ffmpeg = ("ffmpeg" in low_err) and not find_ffmpeg(self.settings)
            needs_js = (site["key"] == "youtube") and not find_js_runtime().get("ok") and ("requested format" in low_err or "js" in low_err or "challenge" in low_err or "signature" in low_err)
            self.log("error", err, "[解析] ")
            self._emit("parse_error", {
                "seq": seq,
                "url": url,
                "error": err,
                "hint": hint,
                "needs_cookies": is_cookie_error(err, url) or _is_browser_db_error(err),
                "site_key": site["key"],
                "site_label": site["label"],
                "site_login_url": site["login_url"],
                "tried_sources": tried_labels,
                "needs_ffmpeg": needs_ffmpeg,
                "needs_js_runtime": needs_js,
            })

    # --------------------------------------------------------------- queue
    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            return [t.to_public() for t in self._tasks]

    def enqueue(
        self,
        items: list[dict[str, Any]],
        selected_format: dict[str, Any] | None = None,
        single_item: bool = False,
        preferred_cookie_source: str = "",
    ) -> list[dict[str, Any]]:
        out_dir = self.settings.output_dir
        os.makedirs(out_dir, exist_ok=True)
        created: list[dict[str, Any]] = []
        pref_cs = (preferred_cookie_source or "").strip()
        args = build_download_args(
            self.settings,
            selected_format,
            single_item=single_item,
            cookie_source=pref_cs or None,
        )
        q_tag = (selected_format or {}).get("quality_tag") or "自动"
        f_label = (selected_format or {}).get("label") or "最佳画质"
        media_kind = "audio" if (selected_format or {}).get("kind") == "audio" else "video"
        video_container = (self.settings.container or "mp4").strip().lower()
        if media_kind != "audio" and not find_ffmpeg(self.settings):
            orig_spec = str((selected_format or {}).get("spec") or "")
            if "+" in orig_spec:
                self.log(
                    "warning",
                    "未检测到 FFmpeg，已自动切换为单流音画合一视频（避免下载出未合并的独立 .mp4/.m4a 文件）",
                    "[提示] ",
                )

        with self._lock:
            for item in items:
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                tid = self._next_id
                self._next_id += 1
                task = DownloadTask(
                    id=tid,
                    url=url,
                    args=list(args),
                    title=str(item.get("title") or url),
                    uploader=str(item.get("uploader") or ""),
                    duration_str=str(item.get("duration_str") or ""),
                    quality_tag=q_tag,
                    fmt_label=f_label,
                    output_dir=out_dir,
                    thumb_data=str(item.get("thumb_data") or ""),
                    thumb_path=str(item.get("thumb_path") or ""),
                    size_text=str(item.get("size_text") or ""),
                    write_subs=bool(self.settings.write_subs or self.settings.translate_subs),
                    translate_subs=bool(self.settings.translate_subs),
                    translate_target_lang=str(self.settings.translate_target_lang or "zh-CN"),
                    translate_mode=str(self.settings.translate_mode or "bilingual"),
                    sub_embed_mode=str(self.settings.sub_embed_mode or ("hard" if self.settings.embed_subs else "none")),
                    ai_generate_subs=bool(self.settings.ai_generate_subs),
                    whisper_model=str(self.settings.whisper_model or "base"),
                    sub_style={
                        "font_name": self.settings.sub_font_name,
                        "font_size": self.settings.sub_font_size,
                        "position": self.settings.sub_position,
                        "margin_v": self.settings.sub_margin_v,
                        "color": self.settings.sub_color,
                        "secondary_color": self.settings.sub_secondary_color,
                        "outline_color": self.settings.sub_outline_color,
                        "outline_width": self.settings.sub_outline_width,
                        "bg_box": self.settings.sub_bg_box,
                    },
                    video_mirror=bool(self.settings.video_mirror),
                    phash_shift=bool(self.settings.phash_shift),
                    phash_strength=str(self.settings.phash_strength or "standard"),
                    phash_video_threshold=int(self.settings.phash_video_threshold or 20),
                    phash_audio_threshold=int(self.settings.phash_audio_threshold or 35),
                    media_kind=media_kind,
                    video_id=str(item.get("id") or ""),
                    extractor=str(item.get("extractor") or ""),
                    video_container=video_container,
                    preferred_cookie_source=pref_cs,
                )
                self._tasks.insert(0, task)
                created.append(task.to_public())
                self.log("app", f"加入队列：{task.title} ({q_tag})", f"[#{tid}] ")

        self._emit_queue()
        self._schedule()
        return created

    def _emit_queue(self) -> None:
        self._emit("queue_update", {"tasks": self.list_tasks()})

    def _emit_task(self, task: DownloadTask) -> None:
        self._emit("task_update", task.to_public())

    def _schedule(self) -> None:
        if self._shutdown:
            return
        to_start: list[DownloadTask] = []
        with self._lock:
            running = sum(1 for t in self._tasks if t.state in ("running", "postprocessing"))
            # Start oldest queued task first (list is newest-first)
            for t in reversed(self._tasks):
                if running >= self.settings.max_concurrent:
                    break
                if t.state == "queued":
                    t.state = "running"
                    t.status_text = "准备下载..."
                    t.error = ""
                    t.hint = ""
                    t.percent = 0.0
                    t.cancel_event.clear()
                    to_start.append(t)
                    running += 1
        for t in to_start:
            self._emit_task(t)
            threading.Thread(target=self._run_download, args=(t,), daemon=True).start()

    def _run_download(self, task: DownloadTask) -> None:
        logger = _YdlLogger(lambda lvl, m: self.log(lvl, m, f"[#{task.id}] "))
        self.log("app", f"开始下载：{task.title}", f"[#{task.id}] ")
        last_push = 0.0
        filepath = ""
        merged_filepath = ""
        downloaded_files: list[str] = []

        def push(force: bool = False) -> None:
            nonlocal last_push
            now = time.monotonic()
            if force or now - last_push >= 0.18:
                last_push = now
                self._emit_task(task)

        def progress_hook(d: dict[str, Any]) -> None:
            nonlocal filepath
            if task.cancel_event.is_set() or self._shutdown:
                raise _UserCancelled()
            info = d.get("info_dict") or {}
            if info:
                if task.title == task.url and info.get("title"):
                    task.title = str(info["title"])
                if not task.uploader and (info.get("uploader") or info.get("channel")):
                    task.uploader = str(info.get("uploader") or info.get("channel"))
                if not task.duration_str and info.get("duration"):
                    task.duration_str = fmt_duration(info.get("duration"))

            st = d.get("status")
            if st == "downloading":
                total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                done = int(d.get("downloaded_bytes") or 0)
                pct = 0.0
                if total > 0:
                    pct = min(99.9, (done / total) * 100.0)
                elif d.get("fragment_count"):
                    pct = min(99.9, ((d.get("fragment_index") or 0) / d["fragment_count"]) * 100.0)
                task.state = "running"
                task.percent = pct
                task.downloaded_bytes = done
                task.total_bytes = total
                task.size_text = f"{fmt_bytes(done)} / {fmt_bytes(total)}" if total else fmt_bytes(done)
                spd = d.get("speed")
                task.speed_text = f"{fmt_bytes(spd)}/s" if spd else ""
                task.eta_text = fmt_duration(d.get("eta"))
                vc, ac = info.get("vcodec"), info.get("acodec")
                stream_tag = "音频" if vc == "none" else ("视频" if ac == "none" else "")
                task.status_text = f"下载中 ({stream_tag})" if stream_tag else "下载中"
                push()
            elif st == "finished":
                fn = d.get("filename") or ""
                if fn:
                    if fn not in downloaded_files:
                        downloaded_files.append(fn)
                    # Do not let a secondary audio-only stream (e.g. .f140.m4a) clobber an already-recorded video file
                    fn_ext = os.path.splitext(fn)[1].lower().lstrip(".")
                    if task.media_kind == "audio" or fn_ext not in AUDIO_ONLY_EXTS or not filepath:
                        filepath = fn
                total = int(d.get("total_bytes") or d.get("downloaded_bytes") or task.total_bytes or 0)
                task.total_bytes = total
                task.downloaded_bytes = total
                task.percent = 100.0
                if total:
                    task.size_text = fmt_bytes(total)
                task.speed_text = ""
                task.eta_text = ""
                task.state = "postprocessing"
                task.status_text = "正在后处理..."
                push(force=True)

        def pp_hook(d: dict[str, Any]) -> None:
            nonlocal filepath, merged_filepath
            if task.cancel_event.is_set() or self._shutdown:
                raise _UserCancelled()
            info = d.get("info_dict") or {}
            st = d.get("status")
            if st == "started":
                pp = d.get("postprocessor") or ""
                task.state = "postprocessing"
                task.status_text = f"{PP_LABELS.get(pp, pp or '处理中')}..."
                push(force=True)
            elif st == "finished":
                fp = info.get("filepath") or info.get("_filename")
                if fp:
                    merged_filepath = fp
                    filepath = fp

        # Whenever FFmpeg transforms (mirror / pHash) or subtitle post-processing are active,
        # isolate the download in a clean per-task staging folder inside output_dir so:
        #   1) yt-dlp ALWAYS fetches a fresh, untouched original instead of reusing a previous
        #      mirrored/pHashed/subtitled file on disk (which would cause double-mirroring!).
        #   2) Different runs of the same link produce distinct, non-clobbering filenames
        #      (_镜像 / _改哈希 / _镜像_改哈希, plus (2), (3)... if repeated).
        use_staging = bool(
            task.video_mirror or task.phash_shift or task.write_subs or task.translate_subs
        )
        staging_dir: Path | None = None
        run_args = list(task.args)
        if use_staging:
            base_out = Path(task.output_dir or self.settings.output_dir or ".")
            try:
                base_out.mkdir(parents=True, exist_ok=True)
                staging_dir = Path(tempfile.mkdtemp(prefix=".ttd_stage_", dir=str(base_out)))
            except OSError:
                staging_dir = Path(tempfile.mkdtemp(prefix="ttd_stage_"))
            run_args = self._args_with_output_dir(run_args, str(staging_dir))

        try:
            dl_candidates = build_cookie_candidates(self.settings, preferred_source=task.preferred_cookie_source or None)
            ret = 1
            dl_primary_err = ""
            for c_idx, (c_src, c_label) in enumerate(dl_candidates):
                if task.cancel_event.is_set() or self._shutdown:
                    raise _UserCancelled()
                attempt_args = run_args if c_idx == 0 else self._args_with_cookie_source(run_args, c_src)
                if c_idx > 0:
                    task.state = "running"
                    task.status_text = f"自动切换 {c_label}..."
                    push(True)
                    self.log("info", f"下载主来源受限，自动尝试：{c_label}", f"[#{task.id}] ")
                logger.last_error = ""
                opts, _ = _parse_ytdlp_opts(attempt_args + [task.url])
                opts.update(
                    logger=logger,
                    noprogress=True,
                    progress_hooks=[progress_hook],
                    postprocessor_hooks=[pp_hook],
                )
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        dl_url = resolve_douyin_url(task.url, ydl)
                        ret = ydl.download([dl_url])
                    if ret == 0 or task.cancel_event.is_set() or self._shutdown:
                        if c_idx > 0 and ret == 0:
                            self.log("app", f"已自动切换为 {c_label} 完成下载！", f"[#{task.id}] ")
                        break
                    err_txt = logger.last_error or f"下载返回错误码 {ret}"
                    if not dl_primary_err:
                        dl_primary_err = err_txt
                    if not (c_idx + 1 < len(dl_candidates) and not downloaded_files and (is_cookie_error(err_txt, task.url) or _is_browser_db_error(err_txt))):
                        break
                except DownloadCancelled:
                    raise
                except Exception as exc:
                    err_txt = clean_text(getattr(exc, "msg", None) or str(exc)) or logger.last_error or "下载失败"
                    if not dl_primary_err or (_is_browser_db_error(dl_primary_err) and not _is_browser_db_error(err_txt)):
                        dl_primary_err = err_txt
                    if c_idx + 1 < len(dl_candidates) and not downloaded_files and (is_cookie_error(err_txt, task.url) or _is_browser_db_error(err_txt)):
                        continue
                    raise RuntimeError(dl_primary_err or err_txt) from None

            if task.cancel_event.is_set() or self._shutdown:
                task.state = "cancelled"
                task.status_text = "已取消"
                task.speed_text = task.eta_text = ""
                self.log("warning", "任务已取消", f"[#{task.id}] ")
            elif ret:
                err = dl_primary_err or logger.last_error or f"下载返回错误码 {ret}"
                task.state = "error"
                task.status_text = "下载失败"
                task.error = err
                task.hint = friendly_error_hint(err, url=task.url)
                task.speed_text = task.eta_text = ""
                self.log("error", err, f"[#{task.id}] ")
            else:
                # yt-dlp exits 0 without producing a file when the video is in
                # the download archive ("skip already downloaded") or an
                # identical output file was already present and later deleted.
                # The user explicitly asked for this download, so retry once
                # without the archive restriction instead of faking success.
                def _produced_file() -> bool:
                    if merged_filepath and os.path.exists(merged_filepath):
                        return True
                    if filepath and os.path.exists(filepath):
                        return True
                    if any(os.path.exists(p) for p in downloaded_files):
                        return True
                    return staging_dir is not None and self._find_staged_media(staging_dir) is not None

                if not _produced_file() and not task.cancel_event.is_set():
                    self.log(
                        "warning",
                        "未产生下载文件（可能被下载存档跳过），去掉存档限制重新下载...",
                        f"[#{task.id}] ",
                    )
                    retry_args: list[str] = []
                    skip_next = False
                    for arg in run_args:
                        if skip_next:
                            skip_next = False
                            continue
                        if arg == "--download-archive":
                            skip_next = True
                            continue
                        retry_args.append(arg)
                    if "--force-overwrites" not in retry_args:
                        retry_args.append("--force-overwrites")
                    task.state = "running"
                    task.status_text = "重新下载中..."
                    task.percent = 0.0
                    push(True)
                    opts, _ = _parse_ytdlp_opts(retry_args + [task.url])
                    opts.update(
                        logger=logger,
                        noprogress=True,
                        progress_hooks=[progress_hook],
                        postprocessor_hooks=[pp_hook],
                    )
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ret = ydl.download([resolve_douyin_url(task.url, ydl)])
                    if ret:
                        raise RuntimeError(logger.last_error or f"下载返回错误码 {ret}")
                    if not _produced_file():
                        raise RuntimeError(
                            "下载结束但没有生成文件。可能是该视频已被下载存档跳过，"
                            "请在设置中关闭「跳过已下载过的视频」后重试。"
                        )

                if merged_filepath and os.path.exists(merged_filepath):
                    task.filepath = merged_filepath
                elif filepath and os.path.exists(filepath):
                    task.filepath = filepath
                elif staging_dir is not None:
                    found = self._find_staged_media(staging_dir)
                    if found:
                        task.filepath = str(found)
                else:
                    existing = [p for p in downloaded_files if os.path.exists(p)]
                    if existing:
                        non_aud = [p for p in existing if os.path.splitext(p)[1].lower().lstrip(".") not in AUDIO_ONLY_EXTS]
                        pool = non_aud if (task.media_kind != "audio" and non_aud) else existing
                        task.filepath = max(pool, key=lambda p: os.path.getsize(p))

                # Audio-only safety guard: never silently mark an audio-only (.m4a/.opus/...) file as a finished video download
                if task.media_kind != "audio" and task.filepath and os.path.exists(task.filepath):
                    ff_chk = find_ffmpeg(self.settings)
                    cur_ext = Path(task.filepath).suffix.lower().lstrip(".")
                    probe_chk = probe_media_streams(ff_chk, task.filepath) if ff_chk else None
                    is_audio_result = (cur_ext in AUDIO_ONLY_EXTS) or (probe_chk is not None and not probe_chk["has_video"])
                    if is_audio_result:
                        raise RuntimeError(
                            f"该视频仅下载到纯音频文件（{Path(task.filepath).name}），未获取到视频画面。"
                            + (" 检测到本机未安装 FFmpeg，无法合并 YouTube 音视频分流。" if not ff_chk else " 请检查 YouTube Cookies 或是否已安装 Node.js / Deno 运行时。")
                        )

                # 1) FFmpeg Mirror & aetilius/pHash shift BEFORE ASR / subtitle burn-in so:
                #    - subtitles remain upright (not mirrored backwards!)
                #    - ASR timestamps match final trimmed/retimed video 100%!
                trim_sec = 0.0
                speed_val = 1.0
                if (task.video_mirror or task.phash_shift) and task.filepath and not task.cancel_event.is_set():
                    trim_sec, speed_val = self._post_process_media_transforms(task, push)

                # 2) Subtitle pipeline: platform SRT (retimed if speed/trim changed) -> AI Whisper -> translate -> burn/embed
                if (task.write_subs or task.translate_subs) and task.filepath and not task.cancel_event.is_set():
                    self._post_process_subtitles(task, push, trim_sec=trim_sec, speed_val=speed_val)

                # 3) Ensure final video matches chosen output format preset (MP4/MOV H.264/HEVC, 3GP, M4V, MKV, WebM, AVI)
                if task.media_kind != "audio" and task.filepath and not task.cancel_event.is_set():
                    self._post_process_video_format(task, push)

                # 4) Move staged final file(s) out to real output_dir with descriptive, non-clobbering filename
                if staging_dir is not None and task.filepath and os.path.exists(task.filepath):
                    self._finalize_staged_outputs(task, staging_dir)

                task.state = "finished"
                task.percent = 100.0
                tags = [x for x in (task.fmt_result_tag, task.phash_summary, task.sub_result_tag) if x]
                task.status_text = " · ".join(["已完成", *tags]) if tags else "已完成"
                task.speed_text = task.eta_text = ""
                if task.filepath and os.path.exists(task.filepath):
                    try:
                        fsize = os.path.getsize(task.filepath)
                        task.total_bytes = fsize
                        task.size_text = fmt_bytes(fsize)
                    except OSError:
                        pass
                self.log("app", f"下载完成：{task.title} -> {task.filepath}", f"[#{task.id}] ")
                self._record_history(task)
        except DownloadCancelled:
            if task.cancel_event.is_set() or self._shutdown:
                task.state = "cancelled"
                task.status_text = "已取消"
            else:
                task.state = "finished"
                task.percent = 100.0
                task.status_text = "已完成"
                if filepath and os.path.exists(filepath):
                    task.filepath = filepath
                    if staging_dir is not None:
                        self._finalize_staged_outputs(task, staging_dir)
                    self._record_history(task)
            task.speed_text = task.eta_text = ""
        except Exception as e:
            if task.cancel_event.is_set() or self._shutdown:
                task.state = "cancelled"
                task.status_text = "已取消"
            else:
                err = clean_text(getattr(e, "msg", None) or str(e)) or logger.last_error or "未知错误"
                task.state = "error"
                task.status_text = "下载失败"
                task.error = err
                task.hint = friendly_error_hint(err)
                self.log("error", err, f"[#{task.id}] ")
                if not getattr(e, "msg", None) and not isinstance(e, ValueError):
                    self.log("debug", traceback.format_exc(), f"[#{task.id}] ")
            task.speed_text = task.eta_text = ""
        finally:
            if staging_dir is not None:
                shutil.rmtree(staging_dir, ignore_errors=True)

        self._emit_task(task)
        self._schedule()

    @staticmethod
    def _args_with_cookie_source(args: list[str], cookie_source: str) -> list[str]:
        out: list[str] = []
        i = 0
        while i < len(args):
            if args[i] in ("--cookies", "--cookies-from-browser") and i + 1 < len(args):
                i += 2
                continue
            out.append(args[i])
            i += 1
        cs = (cookie_source or "").strip()
        if cs == "builtin":
            ec = edge_cookies_path()
            if ec.is_file() and ec.stat().st_size > 0:
                out = ["--cookies", str(ec)] + out
        elif cs.startswith("browser:"):
            br = cs.split(":", 1)[1].strip()
            if br:
                out = ["--cookies-from-browser", br] + out
        elif cs.startswith("file:"):
            fp = cs.split(":", 1)[1].strip()
            if fp and os.path.isfile(fp):
                out = ["--cookies", fp] + out
        return out

    @staticmethod
    def _args_with_output_dir(args: list[str], new_dir: str) -> list[str]:
        out = list(args)
        replaced = False
        i = 0
        while i < len(out):
            if out[i] in ("-P", "--paths") and i + 1 < len(out):
                val = out[i + 1]
                # Only replace the default home path (Windows drive paths like C:\... are home paths)
                if ":" not in val or (len(val) >= 2 and val[1] == ":"):
                    out[i + 1] = new_dir
                    replaced = True
                i += 2
                continue
            i += 1
        if not replaced:
            out = ["-P", new_dir] + out
        return out

    @staticmethod
    def _find_staged_media(staging_dir: Path) -> Path | None:
        ignore_exts = {".srt", ".vtt", ".ass", ".ssa", ".part", ".ytdl", ".json", ".description"}
        cands = [
            p for p in staging_dir.rglob("*")
            if p.is_file() and p.suffix.lower() not in ignore_exts
        ]
        if not cands:
            return None
        cands.sort(key=lambda p: p.stat().st_size, reverse=True)
        return cands[0]

    def _finalize_staged_outputs(self, task: DownloadTask, staging_dir: Path) -> None:
        src = Path(task.filepath)
        if not src.is_file():
            return
        base_out = Path(task.output_dir or self.settings.output_dir or ".")
        try:
            rel_parent = src.parent.resolve().relative_to(staging_dir.resolve())
        except ValueError:
            rel_parent = Path(".")
        dest_dir = base_out / rel_parent
        dest_dir.mkdir(parents=True, exist_ok=True)

        if task.video_mirror and task.phash_shift:
            tag = "_镜像_改哈希"
        elif task.video_mirror:
            tag = "_镜像"
        elif task.phash_shift:
            tag = "_改哈希"
        else:
            tag = ""

        orig_stem = src.stem
        ext = src.suffix

        with self._file_move_lock:
            dest = dest_dir / f"{orig_stem}{tag}{ext}"
            if dest.exists():
                idx = 2
                while True:
                    cand = dest_dir / f"{orig_stem}{tag} ({idx}){ext}"
                    if not cand.exists():
                        dest = cand
                        break
                    idx += 1
            shutil.move(str(src), str(dest))

        final_stem = dest.stem
        task.filepath = str(dest)

        # Move any companion subtitle files generated in staging dir and rename stem to match final video
        old_sub_resolved = Path(task.subtitle_path).resolve() if task.subtitle_path else None
        for sub in list(src.parent.glob("*")):
            if not sub.is_file():
                continue
            if sub.suffix.lower() not in (".srt", ".vtt", ".ass", ".ssa"):
                continue
            if sub.name.startswith(orig_stem + "."):
                suffix_tail = sub.name[len(orig_stem):]
                sub_dest = dest_dir / f"{final_stem}{suffix_tail}"
            else:
                sub_dest = dest_dir / sub.name
            try:
                was_active_sub = old_sub_resolved is not None and sub.resolve() == old_sub_resolved
                shutil.move(str(sub), str(sub_dest))
                if was_active_sub:
                    task.subtitle_path = str(sub_dest)
            except OSError:
                pass

    def _post_process_media_transforms(
        self,
        task: DownloadTask,
        push: Callable[[bool], None],
    ) -> tuple[float, float]:
        ff = find_ffmpeg(self.settings)
        if not ff:
            self.log("warning", "未找到 FFmpeg，跳过镜像/感知哈希处理", f"[#{task.id}] ")
            return 0.0, 1.0

        task.state = "postprocessing"
        task.status_text = "正在执行 FFmpeg 镜像 / pHash 处理..."
        push(True)

        def on_prog(msg: str) -> None:
            task.status_text = msg
            push(True)

        res = process_media_ffmpeg(
            task.filepath,
            ff,
            mirror=task.video_mirror,
            phash_shift=task.phash_shift,
            strength=task.phash_strength,
            video_threshold=task.phash_video_threshold,
            audio_threshold=task.phash_audio_threshold / 100.0,
            in_place=True,
            on_progress=on_prog,
        )
        if not res.get("ok"):
            self.log("warning", f"镜像/pHash 处理未完成：{res.get('error')}", f"[#{task.id}] ")
            return 0.0, 1.0

        parts: list[str] = []
        if task.video_mirror:
            parts.append("已镜像")
        cmp_res = res.get("comparison") or {}
        if task.phash_shift and cmp_res:
            vh = cmp_res.get("video_hamming")
            ab = cmp_res.get("audio_ber")
            if vh is not None:
                parts.append(f"pHash {vh}/64")
            if ab is not None:
                parts.append(f"音频BER {ab:.2f}")
            self.log(
                "app",
                f"感知哈希变换完成 (级别 {res.get('used_level')}) · "
                f"视频DCT距离={vh}/64 (阈值≥{cmp_res.get('video_threshold')}) · "
                f"音频BER={ab} (阈值≥{cmp_res.get('audio_threshold')}) · "
                f"脱离阈值={'是' if cmp_res.get('passed') else '否'} · "
                f"Hash {cmp_res.get('orig_video_hex') or cmp_res.get('orig_audio_hex')} -> {cmp_res.get('new_video_hex') or cmp_res.get('new_audio_hex')}",
                f"[#{task.id}] ",
            )
        elif task.video_mirror:
            self.log("app", "FFmpeg 水平镜像翻转完成", f"[#{task.id}] ")

        task.phash_summary = " · ".join(parts)
        return float(res.get("trim_start") or 0.0), float(res.get("speed") or 1.0)

    def _post_process_video_format(
        self,
        task: DownloadTask,
        push: Callable[[bool], None],
    ) -> None:
        preset = get_video_format_preset(task.video_container)
        if preset["id"] == "auto" or not preset.get("ext"):
            return
        ff = find_ffmpeg(self.settings)
        if not ff:
            cur_ext = Path(task.filepath).suffix.lower().lstrip(".")
            if cur_ext != preset["ext"]:
                self.log("warning", f"未找到 FFmpeg，无法将视频转为 {preset['short']}，已保留 .{cur_ext}", f"[#{task.id}] ")
                task.fmt_result_tag = "需FFmpeg转格式"
            return

        task.state = "postprocessing"
        task.status_text = f"正在封装/转换为 {preset['short']}..."
        push(True)
        try:
            hw = detect_hardware(self.settings.ai_compute_device)
            use_nvenc = bool(hw.get("use_cuda"))
        except Exception:
            use_nvenc = False

        res = convert_video_to_preset(task.filepath, ff, preset["id"], use_nvenc=use_nvenc)
        if not res.get("ok"):
            self.log("warning", f"视频格式转换未完成（已保留原文件）：{res.get('error')}", f"[#{task.id}] ")
            return
        task.filepath = res["path"]
        act = res.get("action")
        if act == "remux":
            task.fmt_result_tag = f"{preset['short']} (无损封装)"
            self.log("app", f"已无损转封装为 {preset['short']}：{Path(task.filepath).name}", f"[#{task.id}] ")
        elif act == "transcode":
            task.fmt_result_tag = f"{preset['short']}"
            self.log("app", f"已转码为 {preset['short']}：{Path(task.filepath).name}", f"[#{task.id}] ")

    def _post_process_subtitles(
        self,
        task: DownloadTask,
        push: Callable[[bool], None],
        *,
        trim_sec: float = 0.0,
        speed_val: float = 1.0,
    ) -> None:
        ff = find_ffmpeg(self.settings)
        vp = Path(task.filepath)
        subs = find_downloaded_subtitles(task.filepath)
        src_sub: Path | None = None

        if subs:
            target = task.translate_target_lang
            target_prefix = target.split("-")[0].lower()
            src_sub = subs[0]
            if task.translate_subs:
                for cand in subs:
                    parts = cand.stem.lower().split(".")
                    lang_part = parts[-1] if len(parts) > 1 else ""
                    if lang_part and not lang_part.startswith(target_prefix):
                        src_sub = cand
                        break
            if trim_sec > 0.001 or abs(speed_val - 1.0) > 0.001:
                retime_srt_file(src_sub, trim_start_sec=trim_sec, speed=speed_val)
            self.log("info", f"已获取平台自带字幕：{src_sub.name}", f"[#{task.id}] ")
        elif task.ai_generate_subs:
            task.state = "postprocessing"
            task.status_text = f"AI 语音识别字幕 ({task.whisper_model})..."
            push(True)
            self.log(
                "app",
                f"视频未提供平台字幕，启动本地 AI 语音识别生成字幕（模型：{task.whisper_model}）...",
                f"[#{task.id}] ",
            )

            def on_asr_prog(pct: int, msg: str) -> None:
                task.status_text = msg
                push(False)

            asr = transcribe_video_to_srt(
                task.filepath,
                ffmpeg_bin=ff,
                model_size=task.whisper_model,
                proxy=self.settings.proxy,
                context_hint=task.title,
                on_progress=on_asr_prog,
                device_pref=self.settings.ai_compute_device,
            )
            if asr.get("ok"):
                src_sub = Path(asr["output_path"])
                self.log(
                    "app",
                    f"AI 语音识别完成（语言：{asr['language']}，共 {asr['cue_count']} 条）：{src_sub.name}",
                    f"[#{task.id}] ",
                )
            else:
                err_msg = asr.get("error") or "未知异常"
                self.log("warning", f"AI 字幕生成未完成：{err_msg}", f"[#{task.id}] ")
                if asr.get("no_speech"):
                    task.sub_result_tag = "未检测到人声"
                else:
                    task.sub_result_tag = "字幕识别异常，见设置日志"
                return
        else:
            self.log("info", "该视频无平台自带字幕，且未开启 AI 语音识别，跳过字幕处理", f"[#{task.id}] ")
            task.sub_result_tag = "无自带字幕"
            return

        if src_sub is None or task.cancel_event.is_set():
            return

        final_srt = src_sub
        if task.translate_subs:
            target = task.translate_target_lang
            target_label = TARGET_BY_CODE.get(target, {}).get("label", target)
            task.state = "postprocessing"
            task.status_text = f"正在翻译字幕 → {target_label}..."
            push(True)
            self.log("app", f"开始翻译字幕：{src_sub.name} → {target_label} ({task.translate_mode})", f"[#{task.id}] ")

            def on_tr_prog(pct: int, msg: str) -> None:
                task.status_text = f"翻译字幕 {pct}% ({target_label})"
                push(False)

            suffix = f"bilingual.{target}" if task.translate_mode == "bilingual" else target
            out_srt = vp.with_name(f"{vp.stem}.{suffix}.srt")
            res = translate_subtitle_file(
                src_sub,
                target_lang=target,
                mode=task.translate_mode,
                proxy=self.settings.proxy,
                out_path=out_srt,
                on_progress=on_tr_prog,
            )
            if res.get("ok"):
                final_srt = Path(res["output_path"])
                self.log(
                    "app",
                    f"字幕翻译完成（{res['cue_count']} 条 · {res['engine']}）：{final_srt.name}",
                    f"[#{task.id}] ",
                )
            else:
                self.log("warning", f"字幕翻译失败，将继续使用识别出的原字幕：{res.get('error')}", f"[#{task.id}] ")

        task.subtitle_path = str(final_srt)
        is_video = vp.suffix.lower() in (".mp4", ".mkv", ".mov", ".m4v", ".webm", ".avi", ".3gp")

        if is_video and ff and task.sub_embed_mode == "hard":
            task.state = "postprocessing"
            task.status_text = "正在将字幕烧录到视频画面..."
            push(True)
            ok, err = burn_srt_into_video(task.filepath, str(final_srt), ff, style=task.sub_style)
            if ok:
                self.log("app", "已将字幕清晰烧录到视频画面（硬字幕）", f"[#{task.id}] ")
                task.sub_result_tag = "已烧录硬字幕"
            else:
                self.log("warning", f"硬字幕烧录失败（已保留外挂 .srt）：{err}", f"[#{task.id}] ")
                task.sub_result_tag = "已生成 .srt 字幕"
        elif is_video and ff and task.sub_embed_mode == "soft":
            task.state = "postprocessing"
            task.status_text = "正在将字幕写入视频轨道..."
            push(True)
            if embed_srt_into_video(task.filepath, str(final_srt), ff, target_lang=task.translate_target_lang):
                self.log("app", "已将字幕封装写入视频软字幕轨", f"[#{task.id}] ")
                task.sub_result_tag = "已嵌入字幕轨"
            else:
                self.log("warning", "软字幕写入失败（已保留外挂 .srt）", f"[#{task.id}] ")
                task.sub_result_tag = "已生成 .srt 字幕"
        else:
            task.sub_result_tag = "已生成 .srt 字幕"

    def _record_history(self, task: DownloadTask) -> None:
        rec = {
            "id": f"h_{int(time.time() * 1000)}_{task.id}",
            "url": task.url,
            "video_id": task.video_id,
            "extractor": task.extractor,
            "title": task.title,
            "uploader": task.uploader,
            "duration_str": task.duration_str,
            "quality_tag": task.quality_tag,
            "size_text": task.size_text,
            "filepath": task.filepath,
            "output_dir": task.output_dir,
            "thumb_path": task.thumb_path,
            "created_at": int(time.time()),
        }
        self.history.prepend(rec)
        rec_pub = dict(rec)
        rec_pub["thumb_data"] = task.thumb_data or load_thumb_data_uri(task.thumb_path)
        self._emit("history_added", rec_pub)

    # --------------------------------------------------------------- controls
    def cancel_task(self, task_id: int) -> None:
        with self._lock:
            t = next((x for x in self._tasks if x.id == task_id), None)
            if not t:
                return
            if t.state in ("running", "postprocessing"):
                t.cancel_event.set()
                t.status_text = "正在取消..."
                self._emit_task(t)
            elif t.state == "queued":
                t.state = "cancelled"
                t.status_text = "已取消"
                self._emit_task(t)
        self._schedule()

    def retry_task(self, task_id: int) -> None:
        with self._lock:
            t = next((x for x in self._tasks if x.id == task_id), None)
            if not t or t.state in ("running", "postprocessing", "queued"):
                return
            t.state = "queued"
            t.status_text = "等待重试..."
            t.error = ""
            t.hint = ""
            t.filepath = ""
            t.subtitle_path = ""
            t.phash_summary = ""
            t.sub_result_tag = ""
            t.percent = 0.0
            t.speed_text = ""
            t.eta_text = ""
            t.cancel_event.clear()
            self._emit_task(t)
        self._schedule()

    def remove_task(self, task_id: int) -> None:
        with self._lock:
            t = next((x for x in self._tasks if x.id == task_id), None)
            if t and t.state in ("running", "postprocessing"):
                t.cancel_event.set()
            self._tasks = [x for x in self._tasks if x.id != task_id]
        self._emit_queue()
        self._schedule()

    def clear_finished(self) -> None:
        with self._lock:
            self._tasks = [x for x in self._tasks if x.state not in ("finished", "cancelled", "error")]
        self._emit_queue()

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks if t.state in ("queued", "running", "postprocessing"))

    def shutdown(self) -> None:
        self._shutdown = True
        with self._lock:
            for t in self._tasks:
                t.cancel_event.set()
