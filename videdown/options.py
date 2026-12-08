"""Format catalog, smart format extraction from yt-dlp metadata, and CLI option building."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .edge_cookies import edge_cookies_path
from .storage import Settings

BROWSERS = ["", "chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium"]
CONTAINERS = ["mp4", "mkv", "webm", "auto"]
TEMPLATES = [
    "%(title)s [%(id)s].%(ext)s",
    "%(title)s.%(ext)s",
    "%(uploader)s - %(title)s.%(ext)s",
    "%(upload_date>%Y-%m-%d)s %(title)s.%(ext)s",
    "%(playlist_title|未分类)s/%(playlist_index|)s%(playlist_index& - |)s%(title)s.%(ext)s",
]


def fmt_bytes(n: float | int | None) -> str:
    if not n or n <= 0:
        return ""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return ""


def fmt_duration(sec: float | int | None) -> str:
    if sec is None or sec < 0:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def app_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_ffmpeg(s: Settings | None = None) -> str:
    if s and s.ffmpeg_location.strip():
        p = Path(s.ffmpeg_location.strip())
        if p.exists():
            return str(p)
    # 1) bundled beside executable
    for candidate in (
        app_base_dir() / "bin" / "ffmpeg.exe",
        app_base_dir() / "ffmpeg.exe",
        app_base_dir() / "bin" / "ffmpeg",
    ):
        if candidate.exists():
            return str(candidate)
    # 2) PATH
    found = shutil.which("ffmpeg")
    if found:
        return found
    # 3) Common Windows package manager paths
    if sys.platform == "win32":
        common = [
            Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"),
            Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
            Path.home() / "scoop" / "shims" / "ffmpeg.exe",
        ]
        for c in common:
            if c.exists():
                return str(c)
    return ""


_JS_RUNTIME_CACHE: list[str] | None = None


def js_runtime_args() -> list[str]:
    """Enable node/bun/deno + official EJS solver components for YouTube."""
    global _JS_RUNTIME_CACHE
    if _JS_RUNTIME_CACHE is None:
        args: list[str] = ["--remote-components", "ejs:github"]
        if not shutil.which("deno"):
            found_rt = ""
            for rt in ("node", "bun"):
                p = shutil.which(rt)
                if p:
                    found_rt = f"{rt}:{p}"
                    break
            if not found_rt and sys.platform == "win32":
                for candidate in (
                    Path(r"C:\Program Files\nodejs\node.exe"),
                    Path(r"C:\Program Files (x86)\nodejs\node.exe"),
                ):
                    if candidate.is_file():
                        found_rt = f"node:{candidate}"
                        break
            if found_rt:
                args += ["--js-runtimes", found_rt]
        _JS_RUNTIME_CACHE = args
    return list(_JS_RUNTIME_CACHE)


def default_format_options(container: str = "mp4") -> dict[str, list[dict[str, Any]]]:
    ext = container.upper() if container in ("mp4", "mkv", "webm") else "AUTO"
    return {
        "video": [
            {
                "id": "preset:best",
                "kind": "video",
                "label": "原画最佳",
                "badge": "MAX",
                "meta": f"{ext} · 自动最高清晰度",
                "spec": "bv*+ba/b",
                "sort": "",
                "extra": [],
                "quality_tag": "原画",
            },
            {
                "id": "preset:2160",
                "kind": "video",
                "label": "4K 超高清",
                "badge": "2160P",
                "meta": f"{ext} · 最高 2160P",
                "spec": "bv*+ba/b",
                "sort": "res:2160",
                "extra": [],
                "quality_tag": "4K",
            },
            {
                "id": "preset:1080",
                "kind": "video",
                "label": "1080P 高清",
                "badge": "FHD",
                "meta": f"{ext} · 均衡画质与体积",
                "spec": "bv*+ba/b",
                "sort": "res:1080",
                "extra": [],
                "quality_tag": "1080P",
            },
            {
                "id": "preset:720",
                "kind": "video",
                "label": "720P 标清",
                "badge": "HD",
                "meta": f"{ext} · 流畅轻体积",
                "spec": "bv*+ba/b",
                "sort": "res:720",
                "extra": [],
                "quality_tag": "720P",
            },
        ],
        "audio": [
            {
                "id": "preset:audio_flac",
                "kind": "audio",
                "label": "Hi-Res 无损",
                "badge": "FLAC",
                "meta": "FLAC · 无损提取",
                "spec": "ba/b",
                "sort": "",
                "extra": ["-x", "--audio-format", "flac"],
                "quality_tag": "FLAC",
            },
            {
                "id": "preset:audio_320",
                "kind": "audio",
                "label": "320kbps 高音质",
                "badge": "MP3",
                "meta": "MP3 · 320K",
                "spec": "ba/b",
                "sort": "",
                "extra": ["-x", "--audio-format", "mp3", "--audio-quality", "320K"],
                "quality_tag": "MP3 320K",
            },
            {
                "id": "preset:audio_128",
                "kind": "audio",
                "label": "128kbps 标准",
                "badge": "MP3",
                "meta": "MP3 · 128K",
                "spec": "ba/b",
                "sort": "",
                "extra": ["-x", "--audio-format", "mp3", "--audio-quality", "128K"],
                "quality_tag": "MP3 128K",
            },
            {
                "id": "preset:audio_m4a",
                "kind": "audio",
                "label": "原始 AAC 音频",
                "badge": "M4A",
                "meta": "M4A · 快速无转码",
                "spec": "ba[ext=m4a]/ba/b",
                "sort": "",
                "extra": ["-x", "--audio-format", "m4a"],
                "quality_tag": "M4A",
            },
        ],
    }


def _estimate_size(fmt: dict[str, Any], duration: float | None) -> int:
    sz = fmt.get("filesize") or fmt.get("filesize_approx")
    if sz and sz > 0:
        return int(sz)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if tbr and duration and duration > 0:
        return int((float(tbr) * 1000 / 8) * float(duration))
    return 0


def _tier_label(height: int) -> tuple[str, str]:
    if height >= 2100:
        return "4K 超高清", "4K"
    if height >= 1400:
        return "2K 臻彩", "2K"
    if height >= 1000:
        return "1080P 高清", "1080P"
    if height >= 700:
        return "720P 标清", "720P"
    if height >= 460:
        return "480P 流畅", "480P"
    if height > 0:
        return f"{height}P 省流", f"{height}P"
    return "默认画质", "VIDEO"


def extract_format_options(
    info: dict[str, Any],
    container: str = "mp4",
    prefer_compat: bool = True,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Build clean curated Video/Audio cards AND a full raw format table from yt-dlp info."""
    duration = info.get("duration")
    raw_list = info.get("formats") or []
    if not raw_list:
        # Single-format generic media (like direct MP4)
        ext = (info.get("ext") or "mp4").upper()
        sz = _estimate_size(info, duration)
        height = int(info.get("height") or 0)
        label, tag = _tier_label(height)
        defaults = default_format_options(container)
        video_opt = {
            "id": f"fmt:{info.get('format_id', 'best')}",
            "kind": "video",
            "label": label if height else "原始视频流",
            "badge": tag if height else ext,
            "meta": f"{ext}" + (f" / {fmt_bytes(sz)}" if sz else ""),
            "size_bytes": sz,
            "spec": str(info.get("format_id") or "bv*+ba/b"),
            "sort": "",
            "extra": [],
            "quality_tag": tag if height else ext,
        }
        return {"video": [video_opt], "audio": defaults["audio"][:3]}, []

    # Separate audio-only, video-only, and muxed formats
    audio_formats = []
    video_candidates = []
    raw_clean = []

    for f in raw_list:
        vc, ac = f.get("vcodec"), f.get("acodec")
        ext = f.get("ext") or ""
        if vc == "none" and ac == "none":
            continue
        if ext == "mhtml" or "storyboard" in str(f.get("format_note", "")).lower():
            continue
        fid = str(f.get("format_id") or "")
        if not fid:
            continue
        sz = _estimate_size(f, duration)
        height = int(f.get("height") or 0)
        fps = f.get("fps")
        kind = "audio" if vc == "none" else ("video" if ac == "none" else "both")
        raw_clean.append({
            "format_id": fid,
            "ext": ext,
            "kind": kind,
            "height": height,
            "resolution": f.get("resolution") or (f"{f.get('width', '')}x{height}" if height else "音频"),
            "fps": int(round(fps)) if fps else None,
            "vcodec": "" if vc in (None, "none") else str(vc).split(".")[0],
            "acodec": "" if ac in (None, "none") else str(ac).split(".")[0],
            "tbr": int(round(f["tbr"])) if f.get("tbr") else None,
            "size_bytes": sz,
            "size_text": fmt_bytes(sz),
            "note": f.get("format_note") or "",
        })
        if kind == "audio":
            audio_formats.append((f, sz))
        else:
            video_candidates.append((f, sz, kind))

    best_audio, best_audio_sz = (None, 0)
    if audio_formats:
        def audio_score(item):
            af, asz = item
            ext_bonus = 20 if af.get("ext") == "m4a" else 0
            abr = float(af.get("abr") or af.get("tbr") or 0)
            return (abr + ext_bonus, asz)
        best_audio, best_audio_sz = max(audio_formats, key=audio_score)

    # Group video candidates by standard height bucket
    buckets: dict[int, list[tuple[dict[str, Any], int, str]]] = {}
    for f, sz, kind in video_candidates:
        h = int(f.get("height") or 0)
        if h >= 2100:
            b = 2160
        elif h >= 1400:
            b = 1440
        elif h >= 1000:
            b = 1080
        elif h >= 700:
            b = 720
        elif h >= 460:
            b = 480
        elif h >= 340:
            b = 360
        else:
            b = h
        buckets.setdefault(b, []).append((f, sz, kind))

    out_ext = container.upper() if container in ("mp4", "mkv", "webm") else ""
    video_cards: list[dict[str, Any]] = []
    for b in sorted(buckets.keys(), reverse=True):
        cands = buckets[b]
        def vid_score(item):
            vf, vsz, vkind = item
            vc = str(vf.get("vcodec") or "").lower()
            is_h264 = 1 if ("avc" in vc or "h264" in vc) else 0
            compat_boost = is_h264 * 1000 if prefer_compat else 0
            fps_v = float(vf.get("fps") or 0)
            tbr_v = float(vf.get("tbr") or vf.get("vbr") or 0)
            return (compat_boost + (100 if fps_v >= 50 else 0), tbr_v, vsz)

        vf, vsz, vkind = max(cands, key=vid_score)
        fid = str(vf["format_id"])
        total_sz = vsz + (best_audio_sz if vkind == "video" and best_audio else 0)
        if vkind == "video" and best_audio:
            spec = f"{fid}+{best_audio['format_id']}/{fid}+ba/b"
            disp_ext = out_ext or (vf.get("ext") or "mp4").upper()
        else:
            spec = fid
            disp_ext = (vf.get("ext") or out_ext or "mp4").upper()

        h_real = int(vf.get("height") or b)
        label, tag = _tier_label(h_real)
        fps_v = vf.get("fps")
        fps_txt = f" {int(round(fps_v))}fps" if fps_v and fps_v >= 50 else ""
        sz_txt = fmt_bytes(total_sz)
        meta_parts = [disp_ext]
        if sz_txt:
            meta_parts.append(f"~{sz_txt}" if not vf.get("filesize") else sz_txt)
        video_cards.append({
            "id": f"fmt:{fid}",
            "kind": "video",
            "label": f"{label}{fps_txt}",
            "badge": tag,
            "meta": " / ".join(meta_parts),
            "size_bytes": total_sz,
            "spec": spec,
            "sort": "",
            "extra": [],
            "quality_tag": f"{tag}{fps_txt}",
        })
        if len(video_cards) >= 4:
            break

    if not video_cards:
        video_cards = default_format_options(container)["video"]

    # Curated audio options with duration-based realistic size estimates
    dur = float(duration or 0)
    def est_kbps(kbps: int) -> str:
        return f"~{fmt_bytes((kbps * 1000 / 8) * dur)}" if dur > 0 else ""

    orig_audio_sz = fmt_bytes(best_audio_sz) if best_audio_sz else est_kbps(192)
    orig_ext = (best_audio.get("ext") if best_audio else "m4a") or "m4a"
    audio_cards = [
        {
            "id": "audio:flac",
            "kind": "audio",
            "label": "Hi-Res 无损",
            "badge": "FLAC",
            "meta": " / ".join(p for p in ("FLAC", est_kbps(900) or "无损") if p),
            "size_bytes": int((900 * 1000 / 8) * dur) if dur > 0 else 0,
            "spec": f"{best_audio['format_id']}/ba/b" if best_audio else "ba/b",
            "sort": "",
            "extra": ["-x", "--audio-format", "flac"],
            "quality_tag": "FLAC",
        },
        {
            "id": "audio:mp3_320",
            "kind": "audio",
            "label": "320kbps 高音质",
            "badge": "MP3",
            "meta": " / ".join(p for p in ("MP3", est_kbps(320) or "320K") if p),
            "size_bytes": int((320 * 1000 / 8) * dur) if dur > 0 else 0,
            "spec": f"{best_audio['format_id']}/ba/b" if best_audio else "ba/b",
            "sort": "",
            "extra": ["-x", "--audio-format", "mp3", "--audio-quality", "320K"],
            "quality_tag": "320K MP3",
        },
        {
            "id": "audio:mp3_128",
            "kind": "audio",
            "label": "128kbps 轻体积",
            "badge": "MP3",
            "meta": " / ".join(p for p in ("MP3", est_kbps(128) or "128K") if p),
            "size_bytes": int((128 * 1000 / 8) * dur) if dur > 0 else 0,
            "spec": f"{best_audio['format_id']}/ba/b" if best_audio else "ba/b",
            "sort": "",
            "extra": ["-x", "--audio-format", "mp3", "--audio-quality", "128K"],
            "quality_tag": "128K MP3",
        },
        {
            "id": "audio:orig",
            "kind": "audio",
            "label": f"原始音轨 ({orig_ext.upper()})",
            "badge": orig_ext.upper(),
            "meta": " / ".join(p for p in (orig_ext.upper(), orig_audio_sz or "无转码") if p),
            "size_bytes": best_audio_sz,
            "spec": f"{best_audio['format_id']}/ba/b" if best_audio else "ba/b",
            "sort": "",
            "extra": ["-x"],
            "quality_tag": orig_ext.upper(),
        },
    ]

    raw_clean.reverse()
    return {"video": video_cards, "audio": audio_cards}, raw_clean


def split_extra_args(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if os.name == "nt":
        out = []
        for tok in shlex.split(text, posix=False):
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
                tok = tok[1:-1]
            out.append(tok)
        return out
    return shlex.split(text)


def network_args(s: Settings) -> list[str]:
    a: list[str] = ["--ignore-config"]
    if s.proxy.strip():
        a += ["--proxy", s.proxy.strip()]
    if s.cookies_browser:
        a += ["--cookies-from-browser", s.cookies_browser]
    elif s.cookies_file.strip():
        a += ["--cookies", s.cookies_file.strip()]
    elif s.auto_sync_edge_cookies:
        ec = edge_cookies_path()
        if ec.is_file() and ec.stat().st_size > 0:
            a += ["--cookies", str(ec)]
    if s.retries:
        a += ["-R", str(s.retries)]
    ff = find_ffmpeg(s)
    if ff:
        a += ["--ffmpeg-location", ff]
    a += js_runtime_args()
    return a


def build_download_args(
    s: Settings,
    selected_format: dict[str, Any] | None = None,
    *,
    single_item: bool = False,
) -> list[str]:
    a = network_args(s)
    a += ["-P", s.output_dir or ".", "-o", s.filename_template or "%(title)s [%(id)s].%(ext)s"]

    fmt = selected_format or default_format_options(s.container)["video"][0]
    kind = fmt.get("kind", "video")
    spec = (fmt.get("spec") or "bv*+ba/b").strip()
    a += ["-f", spec]

    sort: list[str] = []
    if fmt.get("sort"):
        sort.append(str(fmt["sort"]))
    extra = list(fmt.get("extra") or [])
    a += extra

    if kind != "audio":
        if s.prefer_compat and not spec.replace("+", "").isdigit():
            sort += ["vcodec:h264", "acodec:m4a"]
            if not fmt.get("sort"):
                sort.insert(0, "res")
        if s.container in ("mp4", "mkv", "webm"):
            a += ["--merge-output-format", s.container]
    if sort:
        a += ["-S", ",".join(sort)]

    has_ff = bool(find_ffmpeg(s))

    # Subtitles (download SRT cleanly; if translate_subs is on, embed translated SRT after translation)
    need_subs = s.write_subs or s.embed_subs or s.translate_subs
    if need_subs:
        a.append("--write-subs")
        if s.write_auto_subs or s.translate_subs:
            a.append("--write-auto-subs")
        if has_ff:
            a += ["--convert-subs", "srt"]
        if s.embed_subs and kind != "audio" and not s.translate_subs and has_ff:
            a.append("--embed-subs")
        langs = s.sub_langs.strip()
        if not langs:
            langs = "zh.*,en.*,ja.*,ko.*,-live_chat"
        elif "-live_chat" not in langs:
            langs = f"{langs},-live_chat"
        a += ["--sub-langs", langs]

    # Post-processing (only if ffmpeg is present, so downloads without ffmpeg never crash!)
    if has_ff:
        if s.embed_thumbnail:
            a.append("--embed-thumbnail")
        if s.embed_metadata:
            a.append("--embed-metadata")
        if s.embed_chapters and kind != "audio":
            a.append("--embed-chapters")
        if s.sponsorblock:
            a += ["--sponsorblock-remove", "sponsor"]

    # Playlist
    if single_item or not s.yes_playlist:
        a.append("--no-playlist")
    else:
        a.append("--yes-playlist")
    if s.use_archive:
        a += ["--download-archive", s.archive_path]

    # Network
    if s.rate_limit.strip():
        a += ["-r", s.rate_limit.strip()]
    if s.concurrent_fragments and s.concurrent_fragments > 1:
        a += ["-N", str(s.concurrent_fragments)]

    a += split_extra_args(s.extra_args)
    return a


def command_preview(args: list[str], url: str = "<URL>") -> str:
    if os.name == "nt":
        return "yt-dlp " + subprocess.list2cmdline(args + [url])
    return "yt-dlp " + shlex.join(args + [url])
