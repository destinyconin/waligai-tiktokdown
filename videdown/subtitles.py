"""Subtitle generation (local faster-whisper ASR), SRT/VTT parsing, translation, and FFmpeg hard/soft embedding."""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .hardware import detect_hardware, model_hardware_advice
from .runtime_manager import (
    DeployCancelled,
    dir_size_mb,
    download_hf_files,
    ensure_whisper_cuda_libs,
    register_whisper_cuda_dlls,
    resolve_endpoints,
)
from .storage import app_data_dir

TRANSLATE_TARGETS: list[dict[str, str]] = [
    {"code": "zh-CN", "label": "简体中文", "edge": "zh-Hans", "iso3": "chi"},
    {"code": "zh-TW", "label": "繁體中文", "edge": "zh-Hant", "iso3": "chi"},
    {"code": "en", "label": "English（英文）", "edge": "en", "iso3": "eng"},
    {"code": "ja", "label": "日本語（日文）", "edge": "ja", "iso3": "jpn"},
    {"code": "ko", "label": "한국어（韩文）", "edge": "ko", "iso3": "kor"},
    {"code": "fr", "label": "Français（法文）", "edge": "fr", "iso3": "fre"},
    {"code": "de", "label": "Deutsch（德文）", "edge": "de", "iso3": "ger"},
    {"code": "es", "label": "Español（西班牙文）", "edge": "es", "iso3": "spa"},
    {"code": "ru", "label": "Русский（俄文）", "edge": "ru", "iso3": "rus"},
]
TARGET_BY_CODE = {x["code"]: x for x in TRANSLATE_TARGETS}

WHISPER_MODELS: list[dict[str, Any]] = [
    {
        "id": "tiny",
        "label": "Whisper Tiny（极速轻量 · ~75MB）",
        "repo_id": "Systran/faster-whisper-tiny",
        "size_mb": 75,
        "min_vram_gb": 1.0,
        "cpu_friendly": True,
        "desc": "速度最快、体积最小（~75MB），适合无显卡低配 CPU 快速识别清晰人声",
    },
    {
        "id": "base",
        "label": "Whisper Base（均衡推荐 · ~145MB）",
        "repo_id": "Systran/faster-whisper-base",
        "size_mb": 145,
        "min_vram_gb": 1.0,
        "cpu_friendly": True,
        "desc": "默认推荐模型（~145MB），无显卡 CPU 与独立显卡均可流畅识别中英字幕",
    },
    {
        "id": "small",
        "label": "Whisper Small（高精度中文 · ~480MB）",
        "repo_id": "Systran/faster-whisper-small",
        "size_mb": 480,
        "min_vram_gb": 2.0,
        "cpu_friendly": True,
        "desc": "中文断句与错字率显著优于 Base（~480MB），CPU 与显卡均表现优秀",
    },
    {
        "id": "medium",
        "label": "Whisper Medium（专业级 · ~1.5GB）",
        "repo_id": "Systran/faster-whisper-medium",
        "size_mb": 1520,
        "min_vram_gb": 5.0,
        "cpu_friendly": False,
        "desc": "专业多语种精度（~1.5GB），推荐 RTX 30/40/50 显卡加速，无显卡 CPU 也可运行",
    },
    {
        "id": "large-v3-turbo",
        "label": "Whisper Large-v3-Turbo（旗舰极速 · ~1.6GB · 40/50系推荐）",
        "repo_id": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "size_mb": 1620,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "desc": "OpenAI 最新蒸馏旗舰模型，接近 Large-v3 精度但速度提升 4 倍，RTX 40/50 系显卡强烈推荐",
    },
    {
        "id": "large-v3",
        "label": "Whisper Large-v3（最高精度 · ~3.1GB · 推荐 8GB+ 显卡）",
        "repo_id": "Systran/faster-whisper-large-v3",
        "size_mb": 3090,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "desc": "Whisper 系列最高识别准确率，嘈杂背景音与多语种混合场景首选（RTX 40/50 自动启用 FP16 加速）",
    },
]
WHISPER_BY_ID: dict[str, dict[str, Any]] = {m["id"]: m for m in WHISPER_MODELS}

SUBTITLE_FONTS: list[dict[str, str]] = [
    {"id": "DouyinSans", "label": "抖音美好体（内置默认）", "css": "'DouyinSans', 'Microsoft YaHei UI', sans-serif"},
    {"id": "Microsoft YaHei UI", "label": "微软雅黑（清晰现代）", "css": "'Microsoft YaHei UI', sans-serif"},
    {"id": "SimHei", "label": "黑体（粗犷醒目）", "css": "'SimHei', sans-serif"},
    {"id": "Noto Sans SC", "label": "思源黑体（Noto Sans SC）", "css": "'Noto Sans SC', 'Microsoft YaHei UI', sans-serif"},
    {"id": "KaiTi", "label": "楷体（国风优雅）", "css": "'KaiTi', serif"},
    {"id": "FangSong", "label": "仿宋（文艺字幕）", "css": "'FangSong', serif"},
    {"id": "Arial", "label": "Arial（英文字幕）", "css": "Arial, sans-serif"},
    {"id": "Impact", "label": "Impact（美式粗体）", "css": "Impact, sans-serif"},
]


def bundled_fonts_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "videdown" / "web" / "fonts"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent / "web" / "fonts"

TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, Any] = {}


@dataclass
class Cue:
    start_ms: int
    end_ms: int
    text: str


def whisper_models_dir() -> Path:
    p = app_data_dir() / "whisper_models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _to_ms(h: str | None, m: str, s: str, ms: str) -> int:
    return (int(h or 0) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)


def _fmt_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def _fmt_ass_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    cs = milli // 10
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _clean_cue_text(raw: str) -> str:
    txt = TAG_RE.sub("", raw)
    txt = html.unescape(txt)
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    dedup: list[str] = []
    for ln in lines:
        if not dedup or dedup[-1] != ln:
            dedup.append(ln)
    return "\n".join(dedup).strip()


def parse_subtitle_file(path: Path) -> list[Cue]:
    """Parse .srt or .vtt (including YouTube rolling auto-captions) into clean Cue list."""
    raw = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", raw)
    cues: list[Cue] = []

    for blk in blocks:
        lines = [ln for ln in blk.split("\n") if ln.strip()]
        if not lines:
            continue
        ts_idx = -1
        m = None
        for i, ln in enumerate(lines[:3]):
            m = TIME_RE.search(ln)
            if m:
                ts_idx = i
                break
        if ts_idx < 0 or m is None:
            continue
        start_ms = _to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        end_ms = _to_ms(m.group(5), m.group(6), m.group(7), m.group(8))
        body = _clean_cue_text("\n".join(lines[ts_idx + 1 :]))
        if not body:
            continue
        if cues:
            prev = cues[-1]
            if prev.text == body and start_ms <= prev.end_ms + 250:
                prev.end_ms = max(prev.end_ms, end_ms)
                continue
            prev_lines = prev.text.split("\n")
            cur_lines = body.split("\n")
            if len(cur_lines) >= 2 and cur_lines[0] == prev_lines[-1] and start_ms <= prev.end_ms + 200:
                body = "\n".join(cur_lines[1:]).strip()
                if not body:
                    continue
        if end_ms <= start_ms:
            end_ms = start_ms + 1000
        cues.append(Cue(start_ms=start_ms, end_ms=end_ms, text=body))

    return cues


def write_srt(cues: list[Cue], out_path: Path) -> None:
    parts = []
    for i, c in enumerate(cues, 1):
        parts.append(f"{i}\n{_fmt_srt_time(c.start_ms)} --> {_fmt_srt_time(c.end_ms)}\n{c.text}\n")
    out_path.write_text("\n".join(parts), encoding="utf-8")


def retime_srt_file(path: Path, trim_start_sec: float = 0.0, speed: float = 1.0) -> None:
    """Adjust pre-downloaded subtitle timestamps when FFmpeg trimmed/sped up a video."""
    if not path.is_file() or (trim_start_sec <= 0.001 and abs(speed - 1.0) <= 0.001):
        return
    cues = parse_subtitle_file(path)
    if not cues:
        return
    trim_ms = int(round(trim_start_sec * 1000))
    spd = max(0.25, float(speed or 1.0))
    adjusted: list[Cue] = []
    for c in cues:
        s = int(round(max(0, c.start_ms - trim_ms) / spd))
        e = int(round(max(0, c.end_ms - trim_ms) / spd))
        if e > s + 100:
            adjusted.append(Cue(s, e, c.text))
    if adjusted:
        write_srt(adjusted, path)


# ------------------------------------------------------------------ Local AI Whisper ASR
def resolve_local_whisper_dir(model_size: str) -> Path | None:
    """Locate an already downloaded faster-whisper CTranslate2 model directory (local or HF cache)."""
    meta = WHISPER_BY_ID.get(model_size)
    if not meta:
        return None
    root = whisper_models_dir()
    # 1. Direct local folder created by our one-click deployer
    direct = root / "local" / model_size
    if (direct / "model.bin").is_file() and (direct / "config.json").is_file():
        return direct
    # 2. Legacy huggingface_hub cache folder created by faster_whisper
    repo_slug = "models--" + meta["repo_id"].replace("/", "--")
    snaps = root / repo_slug / "snapshots"
    if snaps.is_dir():
        for snap in sorted(snaps.iterdir(), reverse=True):
            if snap.is_dir() and (snap / "model.bin").is_file():
                return snap
    return None


def get_whisper_models_catalog(device_pref: str = "auto") -> list[dict[str, Any]]:
    hw = detect_hardware(device_pref)
    out: list[dict[str, Any]] = []
    for m in WHISPER_MODELS:
        item = dict(m)
        local_dir = resolve_local_whisper_dir(m["id"])
        item["ready"] = local_dir is not None
        item["disk_mb"] = dir_size_mb(local_dir) if local_dir else 0.0
        item["advice"] = model_hardware_advice(float(m["min_vram_gb"]), bool(m["cpu_friendly"]), hw)
        out.append(item)
    return out


def clear_whisper_cache() -> None:
    with _MODEL_LOCK:
        _MODEL_CACHE.clear()


def uninstall_whisper_model(model_size: str) -> dict[str, Any]:
    meta = WHISPER_BY_ID.get(model_size)
    if not meta:
        return {"ok": False, "error": f"未知 Whisper 模型：{model_size}"}
    with _MODEL_LOCK:
        for k in list(_MODEL_CACHE.keys()):
            if k.startswith(f"{model_size}:") or k == model_size:
                _MODEL_CACHE.pop(k, None)
    root = whisper_models_dir()
    direct = root / "local" / model_size
    if direct.exists():
        shutil.rmtree(direct, ignore_errors=True)
    repo_slug = "models--" + meta["repo_id"].replace("/", "--")
    hf_dir = root / repo_slug
    if hf_dir.exists():
        shutil.rmtree(hf_dir, ignore_errors=True)
    return {"ok": True}


def deploy_whisper_model(
    model_size: str,
    device_pref: str = "auto",
    mirror_pref: str = "auto",
    proxy: str = "",
    job_id: str = "",
    cancel_ev: threading.Event | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """One-click download & deploy a Whisper model (plus CUDA 12 / cuDNN 9 DLLs on NVIDIA RTX 40/50 GPUs)."""
    meta = WHISPER_BY_ID.get(model_size)
    if not meta:
        return {"ok": False, "error": f"未知 Whisper 模型：{model_size}"}

    hw = detect_hardware(device_pref)
    need_cuda_libs = bool(hw.get("needs_whisper_cuda_libs"))
    stages = [
        "检测硬件环境与下载源",
        *(["配置 RTX/CUDA 12 & cuDNN 9 加速库"] if need_cuda_libs else []),
        f"下载 {meta['label'].split('（')[0]} 权重 (~{meta['size_mb']}MB)",
        "校验模型就绪状态",
    ]

    def emit(stage_idx: int, pct: int, msg: str, log: str = "", dl_mb: float = 0.0, tot_mb: float = 0.0, spd: float = 0.0) -> None:
        if progress_cb:
            progress_cb(
                {
                    "job_id": job_id,
                    "target_type": "whisper",
                    "target_id": model_size,
                    "stage_index": stage_idx,
                    "stages": stages,
                    "percent": max(0, min(100, int(pct))),
                    "message": msg,
                    "detail_log": log,
                    "downloaded_mb": round(dl_mb, 1),
                    "total_mb": round(tot_mb, 1),
                    "speed_mbps": round(spd, 2),
                }
            )

    try:
        emit(0, 4, f"正在检测算力：{hw['summary']}", log=hw["summary"])
        endpoints = resolve_endpoints(mirror_pref=mirror_pref, proxy=proxy)
        emit(0, 8, f"已选择下载源：{endpoints['label']}", log=f"HF={endpoints['hf_endpoint']}")

        stage_cur = 1
        if need_cuda_libs:
            emit(stage_cur, 12, "检测到 NVIDIA 显卡，正在准备 CUDA 12 / cuDNN 9 加速库...", log="配置 nvidia-cublas-cu12 + nvidia-cudnn-cu12")
            ensure_whisper_cuda_libs(
                endpoints=endpoints,
                job_id=job_id or f"whisper_{model_size}",
                proxy=proxy,
                cancel_ev=cancel_ev,
                log_cb=lambda ln: emit(stage_cur, 20, "正在配置 CUDA 加速库...", log=ln),
            )
            stage_cur += 1

        # Download Whisper weights directly into local/<model_size>
        local_dir = whisper_models_dir() / "local" / model_size
        base_pct = 26 if need_cuda_libs else 12
        span_pct = 92 - base_pct
        emit(stage_cur, base_pct, f"开始下载 Whisper {model_size} 权重（支持断点续传）...")

        def on_dl(done_b: int, tot_b: int, spd_mb: float, desc: str) -> None:
            frac = (done_b / max(1, tot_b)) if tot_b > 0 else 0.0
            pct = base_pct + int(frac * span_pct)
            dm = done_b / (1024 * 1024)
            tm = tot_b / (1024 * 1024)
            msg = f"正在下载 {desc} ({dm:.1f}/{tm:.1f} MB · {spd_mb:.1f} MB/s)" if spd_mb > 0 else f"正在下载 {desc}"
            emit(stage_cur, pct, msg, log=desc, dl_mb=dm, tot_mb=tm, spd=spd_mb)

        download_hf_files(
            repo_id=meta["repo_id"],
            local_dir=local_dir,
            hf_endpoint=endpoints["hf_endpoint"],
            proxy=proxy,
            cancel_ev=cancel_ev,
            progress_cb=on_dl,
        )

        stage_cur += 1
        emit(stage_cur, 95, "正在校验模型文件完整性...")
        if not (local_dir / "model.bin").is_file():
            raise RuntimeError("模型权重 model.bin 校验失败")
        clear_whisper_cache()
        emit(stage_cur, 100, f"Whisper {model_size} 部署完成，现已可直接使用！")
        return {"ok": True, "model_id": model_size, "local_dir": str(local_dir), "hardware": hw}
    except DeployCancelled as e:
        return {"ok": False, "cancelled": True, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"部署 Whisper ({model_size}) 失败：{e}"}


def _load_whisper_model(model_size: str, proxy: str = "", device_pref: str = "auto"):
    size = model_size if model_size in WHISPER_BY_ID else "base"
    hw = detect_hardware(device_pref)
    cache_key = f"{size}:{hw['whisper_device']}:{hw['whisper_compute_type']}"
    with _MODEL_LOCK:
        if cache_key in _MODEL_CACHE:
            return _MODEL_CACHE[cache_key]

        # faster_whisper/audio.py imports `av` at module top-level, but we decode audio via FFmpeg + wave
        # into float32 numpy arrays and never call decode_audio; stub `av` cleanly in frozen builds.
        if "av" not in sys.modules:
            try:
                import av  # noqa: F401
            except ImportError:
                sys.modules["av"] = types.ModuleType("av")

        from faster_whisper import WhisperModel

        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        local_dir = resolve_local_whisper_dir(size)
        model_ref = str(local_dir) if local_dir else size
        threads = max(2, min(8, os.cpu_count() or 4))

        # 1. Try hardware-optimal CUDA path first on NVIDIA GPUs (RTX 50 uses float16 to avoid sm_120 INT8 bug)
        if hw["use_cuda"]:
            register_whisper_cuda_dlls()
            try:
                model = WhisperModel(
                    model_ref,
                    device="cuda",
                    compute_type=hw["whisper_compute_type"],
                    download_root=str(whisper_models_dir()),
                    local_files_only=(local_dir is not None),
                )
                _MODEL_CACHE[cache_key] = model
                return model
            except Exception:
                # Gracefully fall back to CPU int8 so transcription never fails due to missing CUDA DLLs
                pass

        # 2. CPU int8 path (with HF -> hf-mirror auto-fallback if not already downloaded locally)
        old_env = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "HF_ENDPOINT")}
        if proxy and proxy.strip():
            os.environ["HTTP_PROXY"] = proxy.strip()
            os.environ["HTTPS_PROXY"] = proxy.strip()

        models_root = str(whisper_models_dir())
        last_err: Exception | None = None
        endpoints = [""] if local_dir is not None else [old_env.get("HF_ENDPOINT") or "", "https://hf-mirror.com"]
        try:
            for ep in endpoints:
                if ep:
                    os.environ["HF_ENDPOINT"] = ep
                elif "HF_ENDPOINT" in os.environ and not old_env.get("HF_ENDPOINT"):
                    del os.environ["HF_ENDPOINT"]
                try:
                    model = WhisperModel(
                        model_ref,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=threads,
                        download_root=models_root,
                        local_files_only=(local_dir is not None),
                    )
                    _MODEL_CACHE[cache_key] = model
                    return model
                except Exception as e:
                    last_err = e
            raise RuntimeError(f"无法加载 Whisper ({size}) 语音模型：{last_err}")
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _load_wav_as_float32(wav_path: Path):
    """Read a 16kHz mono 16-bit PCM WAV directly into float32 numpy array (bypasses PyAV completely)."""
    import wave
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _extract_wav_16k(video_path: Path, ffmpeg_bin: str, out_wav: Path) -> bool:
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=cf, timeout=180)
    return r.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 1000


def _split_long_cue(start_ms: int, end_ms: int, text: str) -> list[Cue]:
    """Break long Whisper segments cleanly at punctuation so subtitles look crisp on screen."""
    text = text.strip()
    if len(text) <= 26:
        return [Cue(start_ms, end_ms, text)]
    pieces = [p.strip() for p in re.split(r"(?<=[。！？!?；;，,])\s*", text) if p.strip()]
    if len(pieces) <= 1:
        return [Cue(start_ms, end_ms, text)]
    # Group short punctuation pieces into natural ~14-24 char lines
    grouped: list[str] = []
    buf = ""
    for p in pieces:
        if buf and len(buf) + len(p) > 22:
            grouped.append(buf)
            buf = p
        else:
            buf = (buf + " " + p).strip() if (buf and buf[-1].isascii() and p[0].isascii()) else (buf + p)
    if buf:
        grouped.append(buf)
    if len(grouped) <= 1:
        return [Cue(start_ms, end_ms, text)]
    total_chars = max(1, sum(len(g) for g in grouped))
    dur = max(500, end_ms - start_ms)
    out: list[Cue] = []
    cur = start_ms
    for i, g in enumerate(grouped):
        seg_dur = int(dur * (len(g) / total_chars)) if i < len(grouped) - 1 else (end_ms - cur)
        nxt = min(end_ms, max(cur + 350, cur + seg_dur))
        out.append(Cue(cur, nxt, g.rstrip("，,")))
        cur = nxt
    return out


def _cues_from_segment(seg: Any) -> list[Cue]:
    """Build crisp, tightly timed cues using Whisper word timestamps (or punctuation fallback)."""
    words = list(getattr(seg, "words", None) or [])
    if words:
        cues: list[Cue] = []
        buf_words: list[Any] = []
        buf_text = ""

        def flush() -> None:
            nonlocal buf_words, buf_text
            txt = buf_text.replace("\ufffd", "").strip().rstrip("，,")
            if txt and buf_words:
                s_ms = int(round((buf_words[0].start or seg.start) * 1000))
                e_ms = max(s_ms + 300, int(round((buf_words[-1].end or seg.end) * 1000)))
                cues.append(Cue(s_ms, e_ms, txt))
            buf_words = []
            buf_text = ""

        for w in words:
            wt = (getattr(w, "word", "") or "").replace("\ufffd", "")
            if not wt.strip():
                continue
            # Pause gap between words -> natural sentence boundary
            if buf_words and w.start is not None and buf_words[-1].end is not None:
                if (w.start - buf_words[-1].end) >= 0.45 and len(buf_text.strip()) >= 3:
                    flush()
            buf_words.append(w)
            buf_text += wt
            cur = buf_text.strip()
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in cur)
            max_len = 18 if has_cjk else 44
            if cur and cur[-1] in "。！？!?；;，," and len(cur) >= (6 if has_cjk else 16):
                flush()
            elif len(cur) >= max_len:
                flush()
        flush()
        if cues:
            return cues

    txt = (getattr(seg, "text", "") or "").replace("\ufffd", "").strip()
    if not txt:
        return []
    s_ms = int(round(seg.start * 1000))
    e_ms = max(s_ms + 300, int(round(seg.end * 1000)))
    return _split_long_cue(s_ms, e_ms, txt)


WHISPER_LANG_LABELS: dict[str, str] = {
    "zh": "中文",
    "en": "English (英文)",
    "ja": "日本語 (日文)",
    "ko": "한국어 (韩文)",
    "fr": "Français (法文)",
    "de": "Deutsch (德文)",
    "es": "Español (西班牙文)",
    "ru": "Русский (俄文)",
    "yue": "粤语",
    "it": "Italiano (意大利文)",
    "pt": "Português (葡萄牙文)",
    "ar": "العربية (阿拉伯文)",
    "th": "ไทย (泰文)",
    "vi": "Tiếng Việt (越南文)",
}


def detect_media_language(
    media_filepath: str | Path,
    ffmpeg_bin: str = "",
    model_size: str = "base",
    proxy: str = "",
    device_pref: str = "auto",
) -> dict[str, Any]:
    """Fast local language detection on the first 45s of media audio using Whisper."""
    vp = Path(media_filepath)
    if not vp.is_file():
        return {"ok": False, "error": f"媒体文件不存在：{vp}"}
    try:
        model = _load_whisper_model(model_size, proxy=proxy, device_pref=device_pref)
    except Exception as e:
        return {"ok": False, "error": str(e)}

    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_lang_"))
    try:
        if not ffmpeg_bin:
            from .options import find_ffmpeg
            ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin:
            return {"ok": False, "error": "未找到 FFmpeg"}
        wav = tmp_dir / "sample.wav"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(vp), "-t", "45", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(wav),
        ]
        cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=cf, timeout=90)
        if r.returncode != 0 or not wav.is_file() or wav.stat().st_size < 1000:
            return {"ok": False, "error": "无法从该素材提取音轨进行语言检测"}
        audio_input = _load_wav_as_float32(wav)
        if len(audio_input) < 1600:
            return {"ok": False, "error": "音频时长过短"}
        lang, prob, all_probs = model.detect_language(audio_input, language_detection_segments=2)
        top = [
            {"code": code, "label": WHISPER_LANG_LABELS.get(code, code), "prob": round(float(p), 3)}
            for code, p in (all_probs or [])[:5]
        ]
        return {
            "ok": True,
            "language": str(lang),
            "label": WHISPER_LANG_LABELS.get(str(lang), str(lang)),
            "probability": round(float(prob), 3),
            "candidates": top,
        }
    except Exception as e:
        return {"ok": False, "error": f"语言检测失败：{e}"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def transcribe_video_to_srt(
    video_filepath: str | Path,
    ffmpeg_bin: str = "",
    model_size: str = "base",
    proxy: str = "",
    context_hint: str = "",
    language: str | None = None,
    out_srt: str | Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    device_pref: str = "auto",
) -> dict[str, Any]:
    """Generate a timestamped .srt subtitle file from any video/audio via local faster-whisper."""
    vp = Path(video_filepath)
    if not vp.is_file():
        return {"ok": False, "error": f"视频文件不存在：{vp}"}

    if on_progress:
        on_progress(4, f"正在加载本地 AI 语音模型 ({model_size})（首次使用会自动下载模型）...")

    try:
        model = _load_whisper_model(model_size, proxy=proxy, device_pref=device_pref)
    except Exception as e:
        return {"ok": False, "error": str(e)}

    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_asr_"))
    try:
        if not ffmpeg_bin:
            from .options import find_ffmpeg
            ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin:
            return {"ok": False, "error": "未找到 FFmpeg，无法提取视频音轨进行语音识别"}

        if on_progress:
            on_progress(12, "正在提取音频轨进行语音识别...")
        wav = tmp_dir / "audio.wav"
        if not _extract_wav_16k(vp, ffmpeg_bin, wav):
            return {"ok": False, "error": "FFmpeg 无法从该视频提取音频（可能无音轨）"}
        audio_input = _load_wav_as_float32(wav)
        if len(audio_input) < 1600:
            return {"ok": False, "no_speech": True, "error": "视频音轨为空或时长过短"}

        if on_progress:
            on_progress(18, "正在 AI 识别视频语音...")

        req_lang = (language or "").strip() or None
        if req_lang in ("auto", "all"):
            req_lang = None

        # Use word_timestamps=True + condition_on_previous_text=False + vad_filter=False so Whisper
        # NEVER drops subsequent sentences after sentence #1 even over loud BGM!
        segments, info = model.transcribe(
            audio_input,
            language=req_lang,
            beam_size=5,
            vad_filter=False,
            condition_on_previous_text=False,
            word_timestamps=True,
            no_speech_threshold=0.75,
        )
        total_dur = float(getattr(info, "duration", 0.0) or 0.0)
        detected_lang = str(getattr(info, "language", "") or req_lang or "auto")
        lang_prob = round(float(getattr(info, "language_probability", 0.0) or 0.0), 3)

        cues: list[Cue] = []
        for seg in segments:
            # Skip obvious pure-music hallucination segments
            ns_prob = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
            avg_lp = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
            if ns_prob > 0.78 and avg_lp < -1.0:
                continue
            seg_cues = _cues_from_segment(seg)
            cues.extend(seg_cues)
            if on_progress and total_dur > 0:
                pct = min(98, 18 + int((seg.end / total_dur) * 80))
                on_progress(pct, f"AI 语音识别中 {pct}% ({detected_lang})...")

        if not cues:
            return {"ok": False, "no_speech": True, "error": "未在视频音轨中检测到清晰人声（可能为纯音乐或静音视频）"}

        if out_srt is None:
            out_file = vp.with_name(f"{vp.stem}.{detected_lang}.srt")
        else:
            out_file = Path(out_srt)

        write_srt(cues, out_file)
        if on_progress:
            on_progress(100, f"语音识别完成（识别到 {len(cues)} 条 {detected_lang} 字幕）")
        return {
            "ok": True,
            "output_path": str(out_file),
            "language": detected_lang,
            "language_label": WHISPER_LANG_LABELS.get(detected_lang, detected_lang),
            "language_probability": lang_prob,
            "cue_count": len(cues),
            "cues": [
                {"id": i + 1, "start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text}
                for i, c in enumerate(cues)
            ],
        }
    except Exception as e:
        return {"ok": False, "error": f"AI 语音识别失败：{e}"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ------------------------------------------------------------------ Translation Engines
class _EdgeTranslator:
    """Microsoft Edge free web translator (fast in China & worldwide, exact JSON batch alignment)."""

    def __init__(self, opener: urllib.request.OpenerDirector):
        self._opener = opener
        self._token = ""
        self._token_exp = 0.0

    def _get_token(self) -> str:
        now = time.monotonic()
        if self._token and now < self._token_exp:
            return self._token
        req = urllib.request.Request(
            "https://edge.microsoft.com/translate/auth",
            headers={"User-Agent": UA},
        )
        with self._opener.open(req, timeout=12) as resp:
            tok = resp.read().decode("utf-8").strip()
        if not tok:
            raise RuntimeError("Empty Edge translate token")
        self._token = tok
        self._token_exp = now + 480
        return tok

    def translate_batch(self, texts: list[str], target_code: str) -> list[str]:
        meta = TARGET_BY_CODE.get(target_code, TRANSLATE_TARGETS[0])
        edge_to = meta["edge"]
        tok = self._get_token()
        url = (
            "https://api-edge.cognitive.microsofttranslator.com/translate"
            f"?from=&to={urllib.parse.quote(edge_to)}&api-version=3.0&includeSentenceLength=false"
        )
        payload = json.dumps([{"Text": t} for t in texts], ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": UA,
            },
        )
        with self._opener.open(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("Unexpected Edge translator response shape")
        return [str((item.get("translations") or [{}])[0].get("text") or "") for item in data]


class _GoogleTranslator:
    """Google Translate public gtx endpoint fallback."""

    def __init__(self, opener: urllib.request.OpenerDirector):
        self._opener = opener

    def _call(self, text: str, target_code: str) -> str:
        qs = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": target_code, "dt": "t", "q": text})
        req = urllib.request.Request(
            f"https://translate.googleapis.com/translate_a/single?{qs}",
            headers={"User-Agent": UA},
        )
        with self._opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])

    def translate_batch(self, texts: list[str], target_code: str) -> list[str]:
        flat = [t.replace("\n", " ") for t in texts]
        joined = "\n".join(flat)
        out = self._call(joined, target_code)
        lines = [ln.strip() for ln in out.splitlines()]
        if len(lines) == len(texts):
            return lines
        return [self._call(t, target_code).strip() for t in flat]


def _make_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    handlers = []
    if proxy and proxy.strip():
        p = proxy.strip()
        handlers.append(urllib.request.ProxyHandler({"http": p, "https": p}))
    return urllib.request.build_opener(*handlers)


def translate_subtitle_file(
    src_path: str | Path,
    target_lang: str = "zh-CN",
    mode: str = "bilingual",  # "bilingual" | "translated"
    proxy: str = "",
    out_path: str | Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Parse a .srt/.vtt file, translate all cues, and save a clean UTF-8 .srt file."""
    src = Path(src_path)
    if not src.is_file():
        return {"ok": False, "error": f"字幕文件不存在：{src}"}

    cues = parse_subtitle_file(src)
    if not cues:
        return {"ok": False, "error": "字幕文件内容为空或格式无法识别"}

    opener = _make_opener(proxy)
    edge_tr = _EdgeTranslator(opener)
    google_tr = _GoogleTranslator(opener)
    use_google = False

    translated_texts: list[str] = []
    total = len(cues)

    idx = 0
    while idx < total:
        batch: list[str] = []
        chars = 0
        while idx < total and len(batch) < 25 and (chars + len(cues[idx].text) < 2400 or not batch):
            batch.append(cues[idx].text.replace("\n", " "))
            chars += len(cues[idx].text)
            idx += 1

        res_batch: list[str] | None = None
        if not use_google:
            try:
                res_batch = edge_tr.translate_batch(batch, target_lang)
            except Exception:
                use_google = True
        if res_batch is None:
            try:
                res_batch = google_tr.translate_batch(batch, target_lang)
            except Exception as e:
                try:
                    res_batch = edge_tr.translate_batch(batch, target_lang)
                    use_google = False
                except Exception:
                    return {"ok": False, "error": f"字幕翻译网络请求失败（请检查网络或代理设置）：{e}"}

        translated_texts.extend(res_batch)
        if on_progress:
            pct = int((len(translated_texts) / total) * 100)
            on_progress(pct, f"正在翻译字幕 ({len(translated_texts)}/{total})...")

    out_cues: list[Cue] = []
    for orig, tr in zip(cues, translated_texts):
        tr_clean = (tr or "").strip()
        if mode == "bilingual" and tr_clean and tr_clean.lower() != orig.text.replace("\n", " ").strip().lower():
            combined = f"{tr_clean}\n{orig.text}"
        else:
            combined = tr_clean or orig.text
        out_cues.append(Cue(start_ms=orig.start_ms, end_ms=orig.end_ms, text=combined))

    if out_path is None:
        suffix_tag = f"bilingual.{target_lang}" if mode == "bilingual" else target_lang
        out_file = src.with_name(f"{src.stem}.{suffix_tag}.srt")
    else:
        out_file = Path(out_path)

    write_srt(out_cues, out_file)
    return {
        "ok": True,
        "output_path": str(out_file),
        "cue_count": len(out_cues),
        "target_lang": target_lang,
        "mode": mode,
        "engine": "Google" if use_google else "Edge",
    }


def find_downloaded_subtitles(video_filepath: str) -> list[Path]:
    """Find .srt/.vtt subtitle files downloaded alongside a video file."""
    vp = Path(video_filepath)
    if not vp.parent.is_dir():
        return []
    stem = vp.stem
    found: list[Path] = []
    for p in vp.parent.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in (".srt", ".vtt"):
            continue
        if p.name.startswith(stem + ".") and ".bilingual." not in p.name:
            found.append(p)
    found.sort(key=lambda x: (0 if x.suffix.lower() == ".srt" else 1, len(x.name)))
    return found


# ------------------------------------------------------------------ FFmpeg Hard-Sub & Soft-Sub Embedding
def _probe_video_dimensions(video_path: Path, ffmpeg_bin: str) -> tuple[int, int]:
    ffprobe = str(Path(ffmpeg_bin).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))
    if not os.path.isfile(ffprobe):
        ffprobe = shutil.which("ffprobe") or ""
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    if ffprobe:
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(video_path)],
                capture_output=True, text=True, creationflags=cf, timeout=15,
            )
            txt = r.stdout.strip().splitlines()[0] if r.stdout.strip() else ""
            if "x" in txt:
                w, h = txt.split("x", 1)
                return int(w), int(h)
        except Exception:
            pass
    return 1920, 1080


def _ass_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _hex_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    """Convert #RRGGBB to ASS &HAABBGGRR."""
    c = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in c):
        c = "FFFFFF"
    r, g, b = c[0:2], c[2:4], c[4:6]
    return f"&H{alpha_hex}{b.upper()}{g.upper()}{r.upper()}"


def _write_styled_ass(
    cues: list[Cue],
    out_ass: Path,
    width: int,
    height: int,
    style: dict[str, Any] | None = None,
) -> None:
    """Create a custom-styled ASS subtitle file (defaulting to DouyinSans / 抖音美好体)."""
    st = style or {}
    font_name = str(st.get("font_name") or "DouyinSans").strip() or "DouyinSans"
    base_size_ref = int(st.get("font_size") or 50)  # reference size at min(w,h)=1080
    position = str(st.get("position") or "bottom")
    margin_v_pct = int(st.get("margin_v") if st.get("margin_v") is not None else 12)
    primary_hex = str(st.get("color") or "#FFFFFF")
    secondary_hex = str(st.get("secondary_color") or "#FFE64D")
    outline_hex = str(st.get("outline_color") or "#12141A")
    outline_w_ref = int(st.get("outline_width") if st.get("outline_width") is not None else 3)
    bg_box = bool(st.get("bg_box", False))

    scale = min(width, height) / 1080.0
    font_primary = max(20, int(round(base_size_ref * scale)))
    font_secondary = max(16, int(round(font_primary * 0.78)))
    outline = round(max(0.0, outline_w_ref * scale), 1)
    margin_lr = max(24, int(round(width * 0.055)))

    if position == "top":
        alignment = 8
        margin_v = max(24, int(round(height * (margin_v_pct / 100.0))))
    elif position == "center":
        alignment = 5
        margin_v = 20
    elif position == "lower_mid":
        alignment = 2
        margin_v = max(40, int(round(height * (max(margin_v_pct, 22) / 100.0))))
    else:  # "bottom"
        alignment = 2
        margin_v = max(24, int(round(height * (margin_v_pct / 100.0))))

    primary_ass = _hex_to_ass_color(primary_hex, "00")
    secondary_ass = _hex_to_ass_color(secondary_hex, "00")
    outline_ass = _hex_to_ass_color(outline_hex, "00")
    back_ass = "&H78000000" if bg_box else "&H80000000"
    border_style = 3 if bg_box else 1
    shadow = 0.0 if bg_box else round(max(0.8, 1.4 * scale), 1)
    if bg_box and outline < 4.0:
        outline = round(max(4.0, 6.0 * scale), 1)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_primary},{primary_ass},{primary_ass},{outline_ass},{back_ass},-1,0,0,0,100,100,0,0,{border_style},{outline},{shadow},{alignment},{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for c in cues:
        raw_lines = [ln.strip() for ln in c.text.split("\n") if ln.strip()]
        if not raw_lines:
            continue
        if len(raw_lines) >= 2:
            top = _ass_escape(raw_lines[0])
            bottom = _ass_escape(" ".join(raw_lines[1:]))
            body = f"{top}\\N{{\\fs{font_secondary}\\c{secondary_ass}&}}{bottom}"
        else:
            body = _ass_escape(raw_lines[0])
        lines.append(f"Dialogue: 0,{_fmt_ass_time(c.start_ms)},{_fmt_ass_time(c.end_ms)},Default,,0,0,0,,{body}\n")
    out_ass.write_text("".join(lines), encoding="utf-8")


def burn_srt_into_video(
    video_filepath: str,
    srt_filepath: str,
    ffmpeg_bin: str,
    style: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Burn custom-styled hard subtitles directly onto video frames using FFmpeg libass + bundled DouyinSans."""
    vp = Path(video_filepath)
    sp = Path(srt_filepath)
    if not (vp.is_file() and sp.is_file() and ffmpeg_bin):
        return False, "缺少视频、字幕或 FFmpeg"

    cues = parse_subtitle_file(sp)
    if not cues:
        return False, "字幕内容为空"

    w, h = _probe_video_dimensions(vp, ffmpeg_bin)
    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_burn_"))
    try:
        # Copy bundled DouyinSansBold.ttf into tmp_dir so `ass=sub.ass:fontsdir=.` always finds it cleanly
        fdir = bundled_fonts_dir()
        has_local_fonts = False
        if fdir.is_dir():
            for fp in fdir.glob("*.[to]tf"):
                try:
                    shutil.copy2(fp, tmp_dir / fp.name)
                    has_local_fonts = True
                except OSError:
                    pass

        ass_file = tmp_dir / "sub.ass"
        _write_styled_ass(cues, ass_file, w, h, style=style)
        ext = vp.suffix.lower() if vp.suffix.lower() in (".mp4", ".mkv", ".mov") else ".mp4"
        tmp_out = tmp_dir / f"out{ext}"

        vf = "ass=sub.ass:fontsdir=." if has_local_fonts else "ass=sub.ass"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(vp),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "copy",
        ]
        if ext in (".mp4", ".mov"):
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(tmp_out))

        cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        r = subprocess.run(
            cmd,
            cwd=str(tmp_dir),
            capture_output=True,
            text=True,
            creationflags=cf,
            timeout=600,
        )
        if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 10_000:
            shutil.move(str(tmp_out), str(vp))
            return True, ""
        return False, (r.stderr or f"FFmpeg 退出码 {r.returncode}").strip()[:300]
    except Exception as e:
        return False, str(e)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def embed_srt_into_video(
    video_filepath: str,
    srt_filepath: str,
    ffmpeg_bin: str,
    target_lang: str = "zh-CN",
) -> bool:
    """Losslessly remux a soft SRT subtitle track into MP4/MKV using FFmpeg."""
    vp = Path(video_filepath)
    sp = Path(srt_filepath)
    if not (vp.is_file() and sp.is_file() and ffmpeg_bin):
        return False
    ext = vp.suffix.lower()
    if ext not in (".mp4", ".mkv", ".mov", ".m4v"):
        return False

    iso3 = TARGET_BY_CODE.get(target_lang, TRANSLATE_TARGETS[0])["iso3"]
    sub_codec = "mov_text" if ext in (".mp4", ".mov", ".m4v") else "srt"
    tmp_out = vp.with_name(f"{vp.stem}.__subtmp{vp.suffix}")

    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(vp),
        "-i", str(sp),
        "-map", "0:v?", "-map", "0:a?", "-map", "1:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", sub_codec,
        "-metadata:s:s:0", f"language={iso3}",
        "-disposition:s:0", "default",
        str(tmp_out),
    ]
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=cf, timeout=180)
        if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 0:
            tmp_out.replace(vp)
            return True
    except Exception:
        pass
    try:
        if tmp_out.exists():
            tmp_out.unlink()
    except OSError:
        pass
    return False
