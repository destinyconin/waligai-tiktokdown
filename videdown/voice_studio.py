"""Offline Zero-Shot Voice Cloning (sherpa-onnx ZipVoice), Voice Library, and AI Vocal/BGM Separation (UVR)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .storage import app_data_dir
from .studio_export import extract_waveform_peaks
from .subtitles import transcribe_video_to_srt

_TTS_LOCK = threading.Lock()
_TTS_ENGINE: Any = None
_SEP_LOCK = threading.Lock()
_SEP_ENGINE: Any = None

ZIPVOICE_DIR_NAME = "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia"
ZIPVOICE_TAR_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
    "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2"
)
VOCOS_NAME = "vocos_24khz.onnx"
VOCOS_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/vocos_24khz.onnx"

UVR_NAME = "UVR_MDXNET_9482.onnx"
UVR_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/source-separation-models/"
    "UVR_MDXNET_9482.onnx"
)


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def sherpa_models_dir() -> Path:
    p = app_data_dir() / "sherpa_models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def voices_dir() -> Path:
    p = app_data_dir() / "voices"
    p.mkdir(parents=True, exist_ok=True)
    return p


def studio_cache_dir() -> Path:
    p = app_data_dir() / "studio_cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _zipvoice_paths() -> dict[str, Path]:
    root = sherpa_models_dir()
    zdir = root / ZIPVOICE_DIR_NAME
    return {
        "dir": zdir,
        "tokens": zdir / "tokens.txt",
        "lexicon": zdir / "lexicon.txt",
        "encoder": zdir / "encoder-epoch-20-avg-4.int8.onnx",
        "decoder": zdir / "decoder-epoch-20-avg-4.int8.onnx",
        "data_dir": zdir / "espeak-ng-data",
        "vocoder": root / VOCOS_NAME,
    }


def _resolve_zipvoice_files() -> dict[str, str] | None:
    root = sherpa_models_dir()
    zdir = root / ZIPVOICE_DIR_NAME
    vocoder = root / VOCOS_NAME
    if not (zdir.is_dir() and vocoder.is_file() and vocoder.stat().st_size > 1_000_000):
        return None
    tokens = zdir / "tokens.txt"
    lexicon = zdir / "lexicon.txt"
    if not tokens.is_file():
        return None
    encoders = sorted(zdir.glob("*encoder*.onnx"))
    decoders = sorted(zdir.glob("*decoder*.onnx"))
    if not (encoders and decoders):
        return None
    # Prefer int8 files if multiple exist
    enc = next((p for p in encoders if "int8" in p.name), encoders[0])
    dec = next((p for p in decoders if "int8" in p.name), decoders[0])
    data_dir = zdir / "espeak-ng-data"
    return {
        "tokens": str(tokens),
        "lexicon": str(lexicon) if lexicon.is_file() else "",
        "encoder": str(enc),
        "decoder": str(dec),
        "vocoder": str(vocoder),
        "data_dir": str(data_dir) if data_dir.is_dir() else "",
    }


def get_studio_model_status() -> dict[str, Any]:
    uvr = sherpa_models_dir() / UVR_NAME
    return {
        "zipvoice_ready": _resolve_zipvoice_files() is not None,
        "uvr_ready": uvr.is_file() and uvr.stat().st_size > 1_000_000,
        "models_dir": str(sherpa_models_dir()),
    }


# ------------------------------------------------------------------ Model Downloader
def _download_file(
    url: str,
    dest: Path,
    *,
    proxy: str = "",
    label: str = "",
    on_progress: Callable[[int, str], None] | None = None,
    pct_base: int = 0,
    pct_span: int = 100,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    handlers: list[Any] = []
    if proxy and proxy.strip():
        handlers.append(urllib.request.ProxyHandler({"http": proxy.strip(), "https": proxy.strip()}))
    else:
        sys_p = urllib.request.getproxies()
        if sys_p:
            handlers.append(urllib.request.ProxyHandler(sys_p))
    opener = urllib.request.build_opener(*handlers)

    total = 0
    last_err: Exception | None = None
    for attempt in range(1, 8):
        existing = tmp.stat().st_size if tmp.is_file() else 0
        headers = {"User-Agent": "Mozilla/5.0 TikTokDown/1.0"}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(req, timeout=30) as resp:
                status = getattr(resp, "status", 200)
                cl = int(resp.headers.get("Content-Length") or 0)
                if status == 206 and existing > 0:
                    total = existing + cl
                    mode = "ab"
                    done = existing
                else:
                    total = cl
                    mode = "wb"
                    done = 0
                last_emit = 0.0
                with open(tmp, mode) as f:
                    while True:
                        chunk = resp.read(128 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if on_progress and (now - last_emit >= 0.25 or (total and done >= total)):
                            last_emit = now
                            if total > 0:
                                frac = min(1.0, done / total)
                                pct = pct_base + int(frac * pct_span)
                                on_progress(pct, f"正在下载 {label} ({done / 1e6:.1f}/{total / 1e6:.1f} MB)...")
                            else:
                                on_progress(pct_base + pct_span // 2, f"正在下载 {label} ({done / 1e6:.1f} MB)...")
            if total > 0 and tmp.stat().st_size < total:
                last_err = RuntimeError("连接提前中断，准备断点续传")
                time.sleep(1.0)
                continue
            break
        except Exception as e:
            last_err = e
            if attempt >= 7:
                raise RuntimeError(f"下载 {label} 失败（已重试多次）：{e}") from e
            if on_progress:
                on_progress(pct_base, f"{label} 网络波动，正在第 {attempt + 1} 次断点续传...")
            time.sleep(1.5)

    if not tmp.is_file() or tmp.stat().st_size < 100_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"下载模型文件不完整：{label} ({last_err})")
    tmp.replace(dest)


def ensure_zipvoice_models(
    proxy: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, str]:
    files = _resolve_zipvoice_files()
    if files is not None:
        return files

    root = sherpa_models_dir()
    vocoder = root / VOCOS_NAME
    if not (vocoder.is_file() and vocoder.stat().st_size > 1_000_000):
        _download_file(
            VOCOS_URL,
            vocoder,
            proxy=proxy,
            label="声码器 Vocos 24kHz",
            on_progress=on_progress,
            pct_base=2,
            pct_span=30,
        )

    zdir = root / ZIPVOICE_DIR_NAME
    if not (zdir.is_dir() and any(zdir.glob("*decoder*.onnx"))):
        tar_path = root / f"{ZIPVOICE_DIR_NAME}.tar.bz2"
        _download_file(
            ZIPVOICE_TAR_URL,
            tar_path,
            proxy=proxy,
            label="声音克隆模型 ZipVoice-Int8",
            on_progress=on_progress,
            pct_base=32,
            pct_span=58,
        )
        if on_progress:
            on_progress(92, "正在解压声音克隆模型...")
        with tarfile.open(tar_path, "r:bz2") as tf:
            tf.extractall(root)
        tar_path.unlink(missing_ok=True)

    files = _resolve_zipvoice_files()
    if files is None:
        raise RuntimeError("ZipVoice 声音克隆模型解压后缺少必要文件，请重试下载")
    return files


def ensure_uvr_model(
    proxy: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    uvr = sherpa_models_dir() / UVR_NAME
    if uvr.is_file() and uvr.stat().st_size > 1_000_000:
        return uvr
    _download_file(
        UVR_URL,
        uvr,
        proxy=proxy,
        label="AI 人声伴奏分离模型 UVR",
        on_progress=on_progress,
        pct_base=4,
        pct_span=76,
    )
    return uvr


# ------------------------------------------------------------------ WAV Helpers (stdlib wave + numpy)
def _read_wav_float32(wav_path: Path) -> tuple[np.ndarray, int]:
    """Read PCM16 WAV into float32 array shape (samples,) for mono or (channels, samples) for multi."""
    with wave.open(str(wav_path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw}")
    if ch > 1:
        data = data.reshape(-1, ch).T  # (channels, samples)
    return np.ascontiguousarray(data, dtype=np.float32), int(sr)


def _write_wav_float32(wav_path: Path, samples: np.ndarray, sample_rate: int) -> None:
    """Write float32 mono (N,) or multi-channel (C, N) array to 16-bit PCM WAV."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 2:
        # Expect (channels, samples) -> interleave (samples, channels)
        ch = arr.shape[0]
        interleaved = np.transpose(arr).reshape(-1)
    else:
        ch = 1
        interleaved = arr.reshape(-1)
    clipped = np.clip(interleaved, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())


def _wav_duration(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate() or 1)
    except Exception:
        return 0.0


# ------------------------------------------------------------------ Audio Extraction & UVR Separation
def extract_original_audio(
    video_path: str | Path,
    ffmpeg_bin: str,
    *,
    out_format: str = "mp3",
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Extract the full original audio track from a video using FFmpeg."""
    vp = Path(video_path)
    if not vp.is_file():
        return {"ok": False, "error": f"视频文件不存在：{vp}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    fmt = "wav" if out_format.lower() == "wav" else "mp3"
    target_dir = Path(out_dir) if out_dir else vp.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{vp.stem}_分离音频.{fmt}"
    if dest.exists():
        idx = 2
        while True:
            cand = target_dir / f"{vp.stem}_分离音频 ({idx}).{fmt}"
            if not cand.exists():
                dest = cand
                break
            idx += 1

    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(vp), "-vn"]
    if fmt == "wav":
        cmd += ["-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(dest)]
    else:
        cmd += ["-c:a", "libmp3lame", "-b:a", "320k", str(dest)]

    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_no_window_flag(), timeout=180)
    if r.returncode != 0 or not dest.is_file() or dest.stat().st_size < 1000:
        return {"ok": False, "error": f"音频分离失败：{(r.stderr or f'退出码 {r.returncode}').strip()[:260]}"}

    return {
        "ok": True,
        "output_path": str(dest),
        "format": fmt,
        "size_bytes": dest.stat().st_size,
    }


def _get_uvr_separator(model_path: Path):
    global _SEP_ENGINE
    with _SEP_LOCK:
        if _SEP_ENGINE is not None:
            return _SEP_ENGINE
        import sherpa_onnx

        threads = max(2, min(6, os.cpu_count() or 4))
        cfg = sherpa_onnx.OfflineSourceSeparationConfig(
            model=sherpa_onnx.OfflineSourceSeparationModelConfig(
                uvr=sherpa_onnx.OfflineSourceSeparationUvrModelConfig(model=str(model_path)),
                num_threads=threads,
                debug=False,
                provider="cpu",
            )
        )
        if not cfg.validate():
            raise RuntimeError("UVR 音频分离模型配置校验失败")
        _SEP_ENGINE = sherpa_onnx.OfflineSourceSeparation(cfg)
        return _SEP_ENGINE


def separate_vocals_and_bgm(
    media_path: str | Path,
    ffmpeg_bin: str,
    *,
    proxy: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Split a video/audio file into clean Vocals (人声) and Accompaniment/BGM (伴奏) using sherpa-onnx UVR."""
    src = Path(media_path)
    if not src.is_file():
        return {"ok": False, "error": f"文件不存在：{src}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    # Cache by file path + mtime + size
    st = src.stat()
    key = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8", errors="ignore")).hexdigest()[:14]
    out_dir = studio_cache_dir() / f"sep_{key}"
    vocals_wav = out_dir / "vocals.wav"
    bgm_wav = out_dir / "accompaniment.wav"

    if vocals_wav.is_file() and bgm_wav.is_file() and vocals_wav.stat().st_size > 1000:
        if on_progress:
            on_progress(100, "已命中缓存的人声与伴奏分离结果")
        return {
            "ok": True,
            "vocals_path": str(vocals_wav),
            "bgm_path": str(bgm_wav),
            "duration": round(_wav_duration(vocals_wav), 3),
            "vocals_peaks": extract_waveform_peaks(vocals_wav, ffmpeg_bin, 96),
            "bgm_peaks": extract_waveform_peaks(bgm_wav, ffmpeg_bin, 96),
            "cached": True,
        }

    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_uvr_"))
    try:
        if on_progress:
            on_progress(5, "正在检查 AI 人声分离模型 (UVR MDX-NET)...")
        uvr_path = ensure_uvr_model(proxy=proxy, on_progress=on_progress)

        if on_progress:
            on_progress(82, "正在解码音轨为 44.1kHz 立体声...")
        in_wav = tmp_dir / "input_44k.wav"
        r = subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src), "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(in_wav),
            ],
            capture_output=True,
            text=True,
            creationflags=_no_window_flag(),
            timeout=120,
        )
        if r.returncode != 0 or not in_wav.is_file() or in_wav.stat().st_size < 1000:
            return {"ok": False, "error": "无法从视频提取音频轨（视频可能静音或无音轨）"}

        samples, sr = _read_wav_float32(in_wav)
        if samples.ndim == 1:
            samples = np.vstack([samples, samples])
        samples = np.ascontiguousarray(samples, dtype=np.float32)

        if on_progress:
            on_progress(88, "AI 正在分离人声与背景伴奏（CPU 推理中）...")
        sep = _get_uvr_separator(uvr_path)
        output = sep.process(sample_rate=sr, samples=samples)
        stems = list(output.stems)
        if len(stems) < 2:
            return {"ok": False, "error": f"分离结果异常（仅返回 {len(stems)} 轨）"}

        def _stem_arr(stem: Any) -> np.ndarray:
            arr = getattr(stem, "data", stem)
            return np.asarray(arr, dtype=np.float32)

        voc_arr = _stem_arr(stems[0])
        bgm_arr = _stem_arr(stems[1])

        out_dir.mkdir(parents=True, exist_ok=True)
        _write_wav_float32(vocals_wav, voc_arr, int(output.sample_rate))
        _write_wav_float32(bgm_wav, bgm_arr, int(output.sample_rate))

        if on_progress:
            on_progress(100, "人声与伴奏分离完成")
        return {
            "ok": True,
            "vocals_path": str(vocals_wav),
            "bgm_path": str(bgm_wav),
            "duration": round(_wav_duration(vocals_wav), 3),
            "vocals_peaks": extract_waveform_peaks(vocals_wav, ffmpeg_bin, 96),
            "bgm_peaks": extract_waveform_peaks(bgm_wav, ffmpeg_bin, 96),
            "cached": False,
        }
    except Exception as e:
        return {"ok": False, "error": f"AI 音频分离失败：{e}"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def export_stem_file(stem_path: str | Path, out_dir: str | Path, source_stem: str, tag: str) -> dict[str, Any]:
    src = Path(stem_path)
    if not src.is_file():
        return {"ok": False, "error": "请先执行音频分离"}
    dest_dir = Path(out_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{source_stem}_{tag}{src.suffix}"
    if dest.exists():
        idx = 2
        while True:
            cand = dest_dir / f"{source_stem}_{tag} ({idx}){src.suffix}"
            if not cand.exists():
                dest = cand
                break
            idx += 1
    shutil.copy2(src, dest)
    return {"ok": True, "output_path": str(dest)}


# ------------------------------------------------------------------ Voice Profile Library
def _voices_index_path() -> Path:
    return voices_dir() / "voices.json"


def list_voice_profiles() -> list[dict[str, Any]]:
    idx_path = _voices_index_path()
    if not idx_path.is_file():
        return []
    try:
        items = json.loads(idx_path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return []
        valid = []
        for it in items:
            wp = str(it.get("wav_path") or "")
            if wp and os.path.isfile(wp):
                valid.append(it)
        return valid
    except Exception:
        return []


def _save_voices_index(items: list[dict[str, Any]]) -> None:
    tmp = _voices_index_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(_voices_index_path())


def prepare_voice_reference(
    src_path: str | Path,
    ffmpeg_bin: str,
    *,
    start_sec: float = 0.0,
    duration_sec: float = 12.0,
    whisper_model: str = "base",
    proxy: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Normalize uploaded voice audio to 24kHz mono WAV (3-15s) and auto-transcribe prompt text."""
    src = Path(src_path)
    if not src.is_file():
        return {"ok": False, "error": f"音频文件不存在：{src}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    if on_progress:
        on_progress(15, "正在提取并标准化参考人声（24kHz 单声道）...")

    cache_wav = studio_cache_dir() / f"voice_ref_tmp_{int(time.time() * 1000)}.wav"
    dur_cap = max(3.0, min(15.0, float(duration_sec or 12.0)))
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec > 0.01:
        cmd += ["-ss", f"{start_sec:.2f}"]
    cmd += [
        "-i", str(src),
        "-t", f"{dur_cap:.2f}",
        "-vn", "-ac", "1", "-ar", "24000",
        "-af", "highpass=f=70,dynaudnorm=f=150:g=15:p=0.9",
        "-c:a", "pcm_s16le",
        str(cache_wav),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_no_window_flag(), timeout=90)
    if r.returncode != 0 or not cache_wav.is_file() or cache_wav.stat().st_size < 4000:
        return {"ok": False, "error": f"音频预处理失败：{(r.stderr or '无效音频').strip()[:220]}"}

    actual_dur = round(_wav_duration(cache_wav), 2)
    if actual_dur < 1.2:
        cache_wav.unlink(missing_ok=True)
        return {"ok": False, "error": "参考音频过短（建议上传 3~15 秒清晰人声）"}

    if on_progress:
        on_progress(45, "正在使用本地 Whisper 自动识别参考音频文本...")

    asr_srt = cache_wav.with_suffix(".srt")
    asr = transcribe_video_to_srt(
        cache_wav,
        ffmpeg_bin=ffmpeg_bin,
        model_size=whisper_model or "base",
        proxy=proxy,
        out_srt=asr_srt,
    )
    prompt_text = ""
    lang = "zh"
    if asr.get("ok"):
        cues = asr.get("cues") or []
        prompt_text = "，".join(c["text"].strip() for c in cues if c.get("text")) if asr.get("language") == "zh" else " ".join(c["text"].strip() for c in cues if c.get("text"))
        lang = str(asr.get("language") or "zh")
    asr_srt.unlink(missing_ok=True)

    if on_progress:
        on_progress(100, "参考人声准备完成，可校对参考文本后保存音色")
    return {
        "ok": True,
        "wav_path": str(cache_wav),
        "duration": actual_dur,
        "prompt_text": prompt_text,
        "language": lang,
        "source_name": src.stem,
    }


def save_voice_profile(
    name: str,
    ref_wav_path: str | Path,
    prompt_text: str,
    language: str = "zh",
) -> dict[str, Any]:
    """Persist a cloned voice reference profile into the permanent voice library."""
    clean_name = (name or "").strip() or f"自定义音色 {time.strftime('%m%d-%H%M')}"
    clean_prompt = (prompt_text or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "请填写参考音频对应的文字内容（用于高保真声音克隆对齐）"}
    src = Path(ref_wav_path)
    if not src.is_file():
        return {"ok": False, "error": "参考音频文件不存在，请重新上传"}

    vid = f"v_{int(time.time() * 1000)}_{os.urandom(2).hex()}"
    dest_wav = voices_dir() / f"{vid}.wav"
    shutil.copy2(src, dest_wav)
    dur = round(_wav_duration(dest_wav), 2)

    rec = {
        "id": vid,
        "name": clean_name,
        "wav_path": str(dest_wav),
        "prompt_text": clean_prompt,
        "language": language or "zh",
        "duration": dur,
        "created_at": int(time.time()),
    }
    items = list_voice_profiles()
    items.insert(0, rec)
    _save_voices_index(items)
    return {"ok": True, "voice": rec, "voices": items}


def rename_voice_profile(voice_id: str, new_name: str) -> dict[str, Any]:
    items = list_voice_profiles()
    nm = (new_name or "").strip()
    if not nm:
        return {"ok": False, "error": "音色名称不能为空"}
    for it in items:
        if it.get("id") == voice_id:
            it["name"] = nm
            _save_voices_index(items)
            return {"ok": True, "voices": items}
    return {"ok": False, "error": "未找到该音色"}


def delete_voice_profile(voice_id: str) -> dict[str, Any]:
    items = list_voice_profiles()
    kept = []
    for it in items:
        if it.get("id") == voice_id:
            wp = Path(str(it.get("wav_path") or ""))
            wp.unlink(missing_ok=True)
        else:
            kept.append(it)
    _save_voices_index(kept)
    return {"ok": True, "voices": kept}


# ------------------------------------------------------------------ Zero-Shot Voice Cloning Synthesis (ZipVoice)
def _get_zipvoice_tts(model_files: dict[str, str]):
    global _TTS_ENGINE
    with _TTS_LOCK:
        if _TTS_ENGINE is not None:
            return _TTS_ENGINE
        import sherpa_onnx

        threads = max(2, min(6, os.cpu_count() or 4))
        zv = sherpa_onnx.OfflineTtsZipvoiceModelConfig(
            tokens=model_files["tokens"],
            encoder=model_files["encoder"],
            decoder=model_files["decoder"],
            vocoder=model_files["vocoder"],
            data_dir="",
            lexicon=model_files["lexicon"],
            feat_scale=0.1,
            t_shift=0.5,
            target_rms=0.1,
            guidance_scale=1.0,
        )
        mcfg = sherpa_onnx.OfflineTtsModelConfig(
            zipvoice=zv,
            num_threads=threads,
            debug=False,
            provider="cpu",
        )
        tcfg = sherpa_onnx.OfflineTtsConfig(
            model=mcfg,
            max_num_sentences=1,
        )
        if not tcfg.validate():
            raise RuntimeError("ZipVoice 声音克隆引擎配置校验失败")
        _TTS_ENGINE = sherpa_onnx.OfflineTts(tcfg)
        return _TTS_ENGINE


def _split_tts_sentences(text: str) -> list[str]:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return []
    pieces = [p.strip() for p in re.split(r"(?<=[。！？!?；;\n])\s*", raw) if p.strip()]
    out: list[str] = []
    for p in pieces:
        if len(p) <= 55:
            out.append(p)
        else:
            sub = [s.strip() for s in re.split(r"(?<=[，,;；])\s*", p) if s.strip()]
            buf = ""
            for s in sub:
                if buf and len(buf) + len(s) > 50:
                    out.append(buf)
                    buf = s
                else:
                    buf = (buf + s) if buf else s
            if buf:
                out.append(buf)
    return out or [raw]


def synthesize_with_voice(
    voice_id: str,
    text: str,
    *,
    speed: float = 1.0,
    num_steps: int = 4,
    proxy: str = "",
    ffmpeg_bin: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Generate cloned-voice speech WAV for arbitrary text using a saved voice profile."""
    clean_text = (text or "").strip()
    if not clean_text:
        return {"ok": False, "error": "请输入需要合成的配音文字"}

    profiles = list_voice_profiles()
    prof = next((v for v in profiles if v.get("id") == voice_id), None)
    if not prof:
        return {"ok": False, "error": "请先选择或克隆保存一个音色"}

    ref_wav = Path(prof["wav_path"])
    if not ref_wav.is_file():
        return {"ok": False, "error": "该音色的参考音频文件已丢失"}

    try:
        if on_progress:
            on_progress(5, "正在检查声音克隆引擎 (ZipVoice)...")
        model_files = ensure_zipvoice_models(proxy=proxy, on_progress=on_progress)

        if on_progress:
            on_progress(92 if not _TTS_ENGINE else 18, "正在加载声音克隆模型...")
        tts = _get_zipvoice_tts(model_files)

        prompt_samples, prompt_sr = _read_wav_float32(ref_wav)
        if prompt_samples.ndim == 2:
            prompt_samples = prompt_samples[0]
        prompt_text = str(prof.get("prompt_text") or "").strip()

        chunks = _split_tts_sentences(clean_text)
        spd = max(0.6, min(1.8, float(speed or 1.0)))
        steps = max(2, min(8, int(num_steps or 4)))

        all_pcm: list[np.ndarray] = []
        out_sr = 24000
        for i, sent in enumerate(chunks):
            if on_progress:
                pct = 20 + int((i / max(1, len(chunks))) * 74)
                on_progress(pct, f"正在用「{prof['name']}」克隆合成第 {i + 1}/{len(chunks)} 句...")
            audio = tts.generate(
                sent,
                prompt_text=prompt_text,
                prompt_samples=prompt_samples.tolist(),
                sample_rate=prompt_sr,
                speed=spd,
                num_steps=steps,
            )
            out_sr = int(audio.sample_rate or 24000)
            seg = np.asarray(audio.samples, dtype=np.float32)
            if len(seg) > 0:
                all_pcm.append(seg)
                if i < len(chunks) - 1:
                    all_pcm.append(np.zeros(int(out_sr * 0.14), dtype=np.float32))

        if not all_pcm:
            return {"ok": False, "error": "未能生成有效语音，请检查输入文本"}

        merged = np.concatenate(all_pcm)
        peak = float(np.max(np.abs(merged))) if len(merged) else 0.0
        if peak > 0.01:
            merged = merged * min(1.0, 0.92 / peak)

        out_wav = studio_cache_dir() / f"tts_{voice_id}_{int(time.time() * 1000)}.wav"
        _write_wav_float32(out_wav, merged, out_sr)
        dur = round(len(merged) / float(out_sr), 3)
        peaks = extract_waveform_peaks(out_wav, ffmpeg_bin, 64) if ffmpeg_bin else []

        if on_progress:
            on_progress(100, f"声音克隆合成完成（时长 {dur:.1f}s）")
        return {
            "ok": True,
            "path": str(out_wav),
            "duration": dur,
            "sample_rate": out_sr,
            "voice_id": voice_id,
            "voice_name": prof["name"],
            "text": clean_text,
            "peaks": peaks,
        }
    except Exception as e:
        return {"ok": False, "error": f"声音克隆合成失败：{e}"}


def synthesize_subtitles_batch(
    voice_id: str,
    cues: list[dict[str, Any]],
    *,
    speed: float = 1.0,
    num_steps: int = 4,
    auto_fit_timing: bool = True,
    proxy: str = "",
    ffmpeg_bin: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Synthesize cloned voice clips for each subtitle cue and auto-align them to the video timeline."""
    valid_cues = [c for c in (cues or []) if str(c.get("text") or "").strip()]
    if not valid_cues:
        return {"ok": False, "error": "字幕列表为空，请先识别或添加字幕"}
    valid_cues.sort(key=lambda x: int(x.get("start_ms", 0)))

    profiles = list_voice_profiles()
    prof = next((v for v in profiles if v.get("id") == voice_id), None)
    if not prof:
        return {"ok": False, "error": "请先选择或保存一个音色"}

    try:
        model_files = ensure_zipvoice_models(proxy=proxy, on_progress=on_progress)
        tts = _get_zipvoice_tts(model_files)
        prompt_samples, prompt_sr = _read_wav_float32(Path(prof["wav_path"]))
        if prompt_samples.ndim == 2:
            prompt_samples = prompt_samples[0]
        prompt_text = str(prof.get("prompt_text") or "").strip()
        base_spd = max(0.6, min(1.8, float(speed or 1.0)))
        steps = max(2, min(8, int(num_steps or 4)))

        clips: list[dict[str, Any]] = []
        for i, cue in enumerate(valid_cues):
            txt = str(cue["text"]).strip()
            s_sec = max(0.0, int(cue.get("start_ms", 0)) / 1000.0)
            e_sec = max(s_sec + 0.3, int(cue.get("end_ms", 1000)) / 1000.0)
            next_s = (
                int(valid_cues[i + 1].get("start_ms", 0)) / 1000.0
                if i + 1 < len(valid_cues)
                else (e_sec + 1.5)
            )
            slot_dur = max(0.4, next_s - s_sec - 0.05)

            if on_progress:
                pct = 10 + int((i / len(valid_cues)) * 88)
                on_progress(pct, f"正在按时间线生成配音 {i + 1}/{len(valid_cues)}...")

            audio = tts.generate(
                txt,
                prompt_text=prompt_text,
                prompt_samples=prompt_samples.tolist(),
                sample_rate=prompt_sr,
                speed=base_spd,
                num_steps=steps,
            )
            sr = int(audio.sample_rate or 24000)
            seg = np.asarray(audio.samples, dtype=np.float32)
            if len(seg) < 100:
                continue
            peak = float(np.max(np.abs(seg)))
            if peak > 0.01:
                seg = seg * min(1.0, 0.92 / peak)
            out_wav = studio_cache_dir() / f"tts_cue_{i:03d}_{int(time.time() * 1000)}.wav"
            _write_wav_float32(out_wav, seg, sr)
            raw_dur = round(len(seg) / float(sr), 3)

            # Gently fit clip speed if slightly longer than available slot before next subtitle
            fit_spd = 1.0
            if auto_fit_timing and raw_dur > slot_dur and slot_dur > 0.35:
                fit_spd = round(min(1.45, raw_dur / slot_dur), 2)

            clips.append({
                "id": f"vc_{int(time.time() * 1000)}_{i}",
                "path": str(out_wav),
                "voice_id": voice_id,
                "voice_name": prof["name"],
                "text": txt,
                "duration": raw_dur,
                "offset_sec": round(s_sec, 3),
                "speed": fit_spd,
                "volume": 1.0,
                "peaks": extract_waveform_peaks(out_wav, ffmpeg_bin, 48) if ffmpeg_bin else [],
            })

        if on_progress:
            on_progress(100, f"已完成 {len(clips)} 条字幕配音并自动对齐时间线")
        return {"ok": True, "clips": clips}
    except Exception as e:
        return {"ok": False, "error": f"批量配音失败：{e}"}
