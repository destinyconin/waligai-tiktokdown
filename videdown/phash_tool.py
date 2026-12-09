"""Perceptual Hashing (aetilius/pHash DCT image/video + Bark audio fingerprint) & FFmpeg shift engine.

Algorithms follow aetilius/pHash (https://github.com/aetilius/pHash):
- Image / Video frames (`ph_dct_imagehash` / `ph_dct_videohash`):
  32x32 grayscale -> 2D DCT-II -> top-left 8x8 low-frequency submatrix -> median threshold -> 64-bit hash.
  Distance is Hamming distance in [0, 64] (aetilius/pHash similarity threshold <= 15; > 18-22 is dissimilar).
- Audio (`ph_audiohash`):
  8 kHz mono PCM -> overlapping Hann-windowed FFT -> 33 Bark-scale critical bands ->
  32-bit temporal-spectral energy difference hash per frame.
  Distance is normalized Bit Error Rate (BER) in [0.0, 1.0] (similar < 0.25-0.30; >= 0.35 is dissimilar).
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".webm", ".avi", ".flv", ".ts"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma"}

# Precompute 32x32 orthonormal DCT-II matrix (matches aetilius/pHash `ph_dct_matrix(32)`)
_N = 32
_K = np.arange(_N, dtype=np.float64)[:, None]
_I = np.arange(_N, dtype=np.float64)[None, :]
_DCT32 = np.cos(math.pi * (2.0 * _I + 1.0) * _K / (2.0 * _N)) * math.sqrt(2.0 / _N)
_DCT32[0, :] = 1.0 / math.sqrt(_N)

# 33 Bark-scale band edge frequencies (Hz) up to 4000 Hz Nyquist (8 kHz sample rate)
_BARK_EDGES_HZ = np.array([
    50, 100, 150, 200, 250, 300, 350, 400, 450, 510, 570, 630, 700, 770, 840, 920,
    1000, 1080, 1170, 1270, 1370, 1480, 1600, 1720, 1850, 2000, 2150, 2320, 2500,
    2700, 2900, 3150, 3400, 3850,
], dtype=np.float64)


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def detect_media_kind(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    return "video"


def file_sha256_short(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(131072)
            if not b:
                break
            h.update(b)
    return h.hexdigest()[:16]


def _probe_duration_and_streams(path: Path, ffmpeg_bin: str) -> dict[str, Any]:
    ffprobe = str(Path(ffmpeg_bin).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))
    if not os.path.isfile(ffprobe):
        ffprobe = shutil.which("ffprobe") or ""
    info = {"duration": 0.0, "has_video": False, "has_audio": False, "width": 0, "height": 0}
    if not ffprobe:
        return info
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
             "-of", "json", str(path)],
            capture_output=True, text=True, creationflags=_no_window_flag(), timeout=20,
        )
        if r.returncode == 0 and r.stdout.strip():
            import json
            d = json.loads(r.stdout)
            dur = (d.get("format") or {}).get("duration")
            if dur:
                info["duration"] = float(dur)
            for s in d.get("streams") or []:
                ct = s.get("codec_type")
                if ct == "video":
                    info["has_video"] = True
                    info["width"] = int(s.get("width") or info["width"] or 0)
                    info["height"] = int(s.get("height") or info["height"] or 0)
                elif ct == "audio":
                    info["has_audio"] = True
    except Exception:
        pass
    return info


# ------------------------------------------------------------------ DCT Image / Video pHash
def dct_hash_from_gray32(gray32: np.ndarray) -> int:
    """Compute aetilius/pHash 64-bit DCT perceptual hash from a 32x32 grayscale array."""
    img = gray32.astype(np.float64)
    dct = _DCT32 @ img @ _DCT32.T
    # aetilius/pHash uses top-left 8x8 low-frequency block (rows 1..8, cols 1..8 skip DC (0,0))
    sub = dct[1:9, 1:9].ravel()
    med = float(np.median(sub))
    bits = 0
    for i, v in enumerate(sub):
        if v > med:
            bits |= 1 << i
    return bits


def hamming64(a: int, b: int) -> int:
    return (int(a) ^ int(b)).bit_count()


def compute_image_phash(path: Path, ffmpeg_bin: str) -> list[int]:
    cmd = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-i", str(path),
        "-vframes", "1",
        "-vf", "scale=32:32:flags=area,format=gray",
        "-f", "rawvideo", "pipe:1",
    ]
    r = subprocess.run(cmd, capture_output=True, creationflags=_no_window_flag(), timeout=30)
    if r.returncode != 0 or len(r.stdout) < 1024:
        return []
    arr = np.frombuffer(r.stdout[:1024], dtype=np.uint8).reshape((32, 32))
    return [dct_hash_from_gray32(arr)]


def compute_video_phash(path: Path, ffmpeg_bin: str, duration: float = 0.0, num_frames: int = 12) -> list[int]:
    """Sample frames across the video and compute 64-bit DCT pHash per frame (ph_dct_videohash)."""
    fps_val = max(0.05, num_frames / max(1.0, duration)) if duration > 1.0 else 2.0
    vf = f"fps={fps_val:.4f},scale=32:32:flags=area,format=gray"
    cmd = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-i", str(path),
        "-an", "-sn",
        "-vf", vf,
        "-vframes", str(num_frames),
        "-f", "rawvideo", "pipe:1",
    ]
    r = subprocess.run(cmd, capture_output=True, creationflags=_no_window_flag(), timeout=90)
    if r.returncode != 0 or len(r.stdout) < 1024:
        # Fallback: grab first frame
        return compute_image_phash(path, ffmpeg_bin)
    raw = r.stdout
    count = len(raw) // 1024
    hashes: list[int] = []
    for i in range(count):
        frame = np.frombuffer(raw[i * 1024 : (i + 1) * 1024], dtype=np.uint8).reshape((32, 32))
        hashes.append(dct_hash_from_gray32(frame))
    return hashes


# ------------------------------------------------------------------ Bark Audio pHash
def compute_audio_phash(path: Path, ffmpeg_bin: str, max_seconds: int = 90) -> list[int]:
    """Compute aetilius/pHash-style 32-bit Bark-band spectral energy difference audio hashes."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_aph_"))
    try:
        wav = tmp_dir / "a.wav"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path),
            "-t", str(max_seconds),
            "-vn", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le",
            str(wav),
        ]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=_no_window_flag(), timeout=60)
        if r.returncode != 0 or not wav.is_file() or wav.stat().st_size < 4000:
            return []
        with wave.open(str(wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
        # 8 kHz -> frame_len = 2048 (~256ms), hop = 512 (~64ms)
        frame_len = 2048
        hop = 512
        if len(samples) < frame_len + hop:
            return []
        n_frames = min(400, (len(samples) - frame_len) // hop + 1)
        win = np.hanning(frame_len)
        freqs = np.fft.rfftfreq(frame_len, d=1.0 / 8000.0)
        band_masks = [(freqs >= _BARK_EDGES_HZ[b]) & (freqs < _BARK_EDGES_HZ[b + 1]) for b in range(33)]

        energies = np.zeros((n_frames, 33), dtype=np.float64)
        for idx in range(n_frames):
            seg = samples[idx * hop : idx * hop + frame_len] * win
            mag2 = np.abs(np.fft.rfft(seg)) ** 2
            for b, mask in enumerate(band_masks):
                energies[idx, b] = float(np.sum(mag2[mask]))

        # Energy diff across time & adjacent Bark bands -> 32-bit hash per frame
        hashes: list[int] = []
        for idx in range(1, n_frames):
            h32 = 0
            for b in range(32):
                diff = (energies[idx, b] - energies[idx, b + 1]) - (energies[idx - 1, b] - energies[idx - 1, b + 1])
                if diff > 0.0:
                    h32 |= 1 << b
            hashes.append(h32)
        return hashes
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def compute_media_phash(filepath: str | Path, ffmpeg_bin: str) -> dict[str, Any]:
    """Compute complete perceptual hashes (video/image DCT + audio Bark + file SHA256)."""
    p = Path(filepath)
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在：{p}"}
    kind = detect_media_kind(p)
    meta = _probe_duration_and_streams(p, ffmpeg_bin) if kind != "image" else {
        "duration": 0.0, "has_video": True, "has_audio": False, "width": 0, "height": 0
    }

    v_hashes: list[int] = []
    a_hashes: list[int] = []
    if kind == "image":
        v_hashes = compute_image_phash(p, ffmpeg_bin)
    elif kind == "audio":
        a_hashes = compute_audio_phash(p, ffmpeg_bin)
    else:
        if meta.get("has_video", True):
            v_hashes = compute_video_phash(p, ffmpeg_bin, duration=meta.get("duration", 0.0))
        if meta.get("has_audio", False):
            a_hashes = compute_audio_phash(p, ffmpeg_bin)

    v_hex = f"{v_hashes[len(v_hashes) // 2]:016x}" if v_hashes else ""
    a_hex = f"{a_hashes[len(a_hashes) // 2]:08x}" if a_hashes else ""
    return {
        "ok": True,
        "kind": kind,
        "path": str(p),
        "duration": meta.get("duration", 0.0),
        "width": meta.get("width", 0),
        "height": meta.get("height", 0),
        "has_video": bool(v_hashes),
        "has_audio": bool(a_hashes),
        "video_hashes": v_hashes,
        "audio_hashes": a_hashes,
        "video_hex": v_hex,
        "audio_hex": a_hex,
        "sha256": file_sha256_short(p),
    }


def compare_media_phash(
    orig: dict[str, Any],
    proc: dict[str, Any],
    video_threshold: int = 20,
    audio_threshold: float = 0.35,
) -> dict[str, Any]:
    """Compare original vs processed perceptual hashes against similarity thresholds."""
    v1 = orig.get("video_hashes") or []
    v2 = proc.get("video_hashes") or []
    a1 = orig.get("audio_hashes") or []
    a2 = proc.get("audio_hashes") or []

    v_avg = None
    v_min = None
    v_passed = True
    if v1 and v2:
        # Compare aligned frames AND best sliding match (strictest check, just like ph_dct_videohash_dist)
        n = min(len(v1), len(v2))
        aligned = [hamming64(v1[i], v2[i]) for i in range(n)]
        # Also compute cross-frame minimum distance to ensure simple trimming didn't fool aligned check
        cross_mins = [min(hamming64(h1, h2) for h2 in v2) for h1 in v1]
        v_avg = round(float(np.mean(cross_mins)), 1)
        v_min = int(min(aligned))
        v_passed = v_avg >= float(video_threshold)

    a_ber = None
    a_passed = True
    if a1 and a2:
        # Slide up to +/- 12 frames (~0.75s) to find minimum BER (strictest similarity check!)
        best_ber = 1.0
        max_shift = min(12, max(0, min(len(a1), len(a2)) // 4))
        for shift in range(-max_shift, max_shift + 1):
            s1 = max(0, shift)
            s2 = max(0, -shift)
            m = min(len(a1) - s1, len(a2) - s2)
            if m < 8:
                continue
            diffs = sum((a1[s1 + i] ^ a2[s2 + i]).bit_count() for i in range(m))
            ber = diffs / (m * 32.0)
            if ber < best_ber:
                best_ber = ber
        a_ber = round(best_ber, 3)
        a_passed = a_ber >= float(audio_threshold)

    return {
        "video_hamming": v_avg,
        "video_min_hamming": v_min,
        "video_threshold": int(video_threshold),
        "video_passed": v_passed,
        "audio_ber": a_ber,
        "audio_threshold": round(float(audio_threshold), 2),
        "audio_passed": a_passed,
        "passed": bool(v_passed and a_passed),
        "orig_video_hex": orig.get("video_hex", ""),
        "new_video_hex": proc.get("video_hex", ""),
        "orig_audio_hex": orig.get("audio_hex", ""),
        "new_audio_hex": proc.get("audio_hex", ""),
        "orig_sha256": orig.get("sha256", ""),
        "new_sha256": proc.get("sha256", ""),
    }


# ------------------------------------------------------------------ FFmpeg Mirror & pHash Shift Builder
def _build_transform_filters(
    *,
    kind: str,
    mirror: bool,
    phash_shift: bool,
    level: int,  # 1=light, 2=standard, 3=strong
    seed: int,
    has_audio: bool,
) -> tuple[list[str], list[str], float, float]:
    """Return (video_filters, audio_filters, trim_start_sec, speed)."""
    rng = random.Random(seed)
    vf: list[str] = []
    af: list[str] = []
    trim_start = 0.0
    speed_used = 1.0

    # Mirror (horizontal flip): strictly respect user's mirror checkbox on levels 1-2;
    # only fall back to hflip at level 3 escalation if needed to break high visual similarity.
    do_hflip = mirror or (phash_shift and level >= 3)

    if kind in ("video", "image"):
        if do_hflip:
            vf.append("hflip")

        if phash_shift:
            if level <= 1:
                crop_f = rng.uniform(0.92, 0.94)
                x_bias = rng.uniform(0.25, 0.75)
                y_bias = rng.uniform(0.25, 0.75)
                vf.append(
                    f"crop=trunc(iw*{crop_f:.3f}/2)*2:trunc(ih*{crop_f:.3f}/2)*2:"
                    f"trunc((iw-ow)*{x_bias:.2f}):trunc((ih-oh)*{y_bias:.2f})"
                )
                vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
                br = rng.choice([-0.035, 0.035])
                ct = rng.uniform(1.04, 1.08)
                sat = rng.uniform(1.06, 1.14)
                hue_deg = rng.choice([-7, -5, 5, 7])
                vf.append(f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={sat:.3f}")
                vf.append(f"hue=h={hue_deg}")
            elif level == 2:
                crop_f = rng.uniform(0.85, 0.88) if not do_hflip else rng.uniform(0.89, 0.92)
                x_bias = rng.choice([0.15, 0.85]) if not do_hflip else rng.uniform(0.2, 0.8)
                y_bias = rng.choice([0.18, 0.82]) if not do_hflip else rng.uniform(0.2, 0.8)
                rot_rad = rng.choice([-0.042, 0.042]) if not do_hflip else rng.choice([-0.026, 0.026])
                vf.append(f"rotate={rot_rad:.4f}:fillcolor=black@0")
                vf.append(
                    f"crop=trunc(iw*{crop_f:.3f}/2)*2:trunc(ih*{crop_f:.3f}/2)*2:"
                    f"trunc((iw-ow)*{x_bias:.2f}):trunc((ih-oh)*{y_bias:.2f})"
                )
                br = rng.choice([-0.045, 0.045])
                ct = rng.uniform(1.08, 1.15)
                sat = rng.uniform(1.10, 1.20)
                hue_deg = rng.choice([-12, -9, 9, 12])
                vf.append(f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={sat:.3f}:gamma={rng.uniform(0.93, 1.07):.3f}")
                vf.append(f"hue=h={hue_deg}")
                vf.append("unsharp=3:3:0.35:3:3:0.0")
            else:
                crop_f = rng.uniform(0.86, 0.89)
                x_bias = rng.uniform(0.15, 0.85)
                y_bias = rng.uniform(0.15, 0.85)
                rot_rad = rng.choice([-0.042, 0.042])
                vf.append(f"rotate={rot_rad:.4f}:fillcolor=black@0")
                vf.append(
                    f"crop=trunc(iw*{crop_f:.3f}/2)*2:trunc(ih*{crop_f:.3f}/2)*2:"
                    f"trunc((iw-ow)*{x_bias:.2f}):trunc((ih-oh)*{y_bias:.2f})"
                )
                br = rng.choice([-0.05, 0.05])
                ct = rng.uniform(1.10, 1.18)
                sat = rng.uniform(1.12, 1.24)
                hue_deg = rng.choice([-16, -12, 12, 16])
                vf.append(f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={sat:.3f}:gamma={rng.uniform(0.92, 1.10):.3f}")
                vf.append(f"hue=h={hue_deg}")
                vf.append("vignette=PI/6")

            if kind == "video":
                speed_used = {1: 1.025, 2: 1.045, 3: 1.07}.get(level, 1.045)
                vf.append(f"setpts=PTS/{speed_used:.4f}")
                trim_start = 0.08 if level == 1 else (0.14 if level == 2 else 0.22)

    if phash_shift and (kind == "audio" or (kind == "video" and has_audio)):
        pitch = {1: rng.choice([0.975, 1.025]), 2: rng.choice([0.955, 1.045]), 3: rng.choice([0.93, 1.07])}.get(level, 1.045)
        speed = speed_used if kind == "video" else {1: 1.02, 2: 1.04, 3: 1.06}.get(level, 1.04)
        tempo_comp = max(0.5, min(2.0, speed / pitch))
        af.append(f"asetrate=44100*{pitch:.4f}")
        af.append("aresample=44100")
        af.append(f"atempo={tempo_comp:.4f}")
        g1 = rng.choice([-4, 4]) if level >= 2 else rng.choice([-2.5, 2.5])
        g2 = -g1
        g3 = rng.choice([-3.5, 3.5]) if level >= 2 else rng.choice([-2, 2])
        af.append(f"equalizer=f=320:t=q:w=1.2:g={g1:.1f}")
        af.append(f"equalizer=f=1200:t=q:w=1.2:g={g2:.1f}")
        af.append(f"equalizer=f=3200:t=q:w=1.2:g={g3:.1f}")
        if level >= 3:
            af.append("aecho=0.8:0.88:18:0.15")

    return vf, af, trim_start, speed_used


def process_media_ffmpeg(
    src_path: str | Path,
    ffmpeg_bin: str,
    *,
    mirror: bool = False,
    phash_shift: bool = False,
    strength: str = "standard",  # "light" | "standard" | "strong"
    video_threshold: int = 20,
    audio_threshold: float = 0.35,
    in_place: bool = True,
    out_path: str | Path | None = None,
    verify_comparison: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Apply FFmpeg mirror and/or closed-loop aetilius/pHash shift with automatic verification."""
    src = Path(src_path)
    if not src.is_file():
        return {"ok": False, "error": f"文件不存在：{src}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}
    if not mirror and not phash_shift:
        return {"ok": True, "output_path": str(src), "skipped": True}

    kind = detect_media_kind(src)
    meta = _probe_duration_and_streams(src, ffmpeg_bin) if kind != "image" else {
        "duration": 0.0, "has_video": True, "has_audio": False
    }
    has_audio = bool(meta.get("has_audio", kind == "audio"))
    dur = float(meta.get("duration", 0.0) or 0.0)

    # Compute original perceptual hash BEFORE transforming (if phash_shift or verify_comparison enabled)
    orig_ph: dict[str, Any] = {}
    if phash_shift or verify_comparison:
        if on_progress:
            on_progress("正在计算原始感知哈希 (aetilius/pHash)...")
        orig_ph = compute_media_phash(src, ffmpeg_bin)

    level_map = {"light": 1, "standard": 2, "strong": 3}
    start_level = level_map.get(strength, 2)
    levels_to_try = [start_level] if not phash_shift else list(range(start_level, 4))

    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_ph_"))
    try:
        best_tmp: Path | None = None
        best_cmp: dict[str, Any] | None = None
        final_level = start_level
        final_trim = 0.0
        final_speed = 1.0

        for lvl in levels_to_try:
            final_level = lvl
            if on_progress:
                if phash_shift:
                    lvl_name = {1: "轻度", 2: "标准", 3: "强力"}[lvl]
                    on_progress(f"FFmpeg 正在处理 ({'镜像 + ' if mirror else ''}pHash {lvl_name}调整)...")
                else:
                    on_progress("FFmpeg 正在执行视频镜像翻转...")

            seed = int.from_bytes(os.urandom(4), "little")
            vf, af, trim_start, speed_used = _build_transform_filters(
                kind=kind,
                mirror=mirror,
                phash_shift=phash_shift,
                level=lvl,
                seed=seed,
                has_audio=has_audio,
            )
            final_trim = trim_start if (kind == "video" and trim_start > 0 and dur > 3.0) else 0.0
            final_speed = speed_used

            ext = src.suffix.lower() or ".mp4"
            cand_out = tmp_dir / f"out_l{lvl}{ext}"
            cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
            if kind == "video" and trim_start > 0 and dur > 3.0:
                cmd += ["-ss", f"{trim_start:.2f}"]
            cmd += ["-i", str(src)]

            if kind == "image":
                if vf:
                    cmd += ["-vf", ",".join(vf)]
                cmd += ["-map_metadata", "-1", str(cand_out)]
            elif kind == "audio":
                if af:
                    cmd += ["-af", ",".join(af)]
                cmd += ["-map_metadata", "-1", str(cand_out)]
            else:
                if vf:
                    cmd += ["-vf", ",".join(vf)]
                if af and has_audio:
                    cmd += ["-af", ",".join(af), "-c:a", "aac", "-b:a", "192k"]
                elif has_audio:
                    cmd += ["-c:a", "copy"]
                cmd += [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-map_metadata", "-1",
                ]
                if ext in (".mp4", ".mov", ".m4v"):
                    cmd += ["-movflags", "+faststart"]
                cmd.append(str(cand_out))

            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_no_window_flag(), timeout=600)
            if r.returncode != 0 or not cand_out.is_file() or cand_out.stat().st_size < 500:
                return {"ok": False, "error": f"FFmpeg 处理失败：{(r.stderr or f'退出码 {r.returncode}').strip()[:260]}"}

            best_tmp = cand_out
            if not phash_shift:
                if verify_comparison and orig_ph.get("ok"):
                    if on_progress:
                        on_progress("正在校验新文件感知哈希距离...")
                    new_ph = compute_media_phash(cand_out, ffmpeg_bin)
                    best_cmp = compare_media_phash(
                        orig_ph,
                        new_ph,
                        video_threshold=video_threshold,
                        audio_threshold=audio_threshold,
                    )
                break

            if on_progress:
                on_progress("正在校验新文件感知哈希距离...")
            new_ph = compute_media_phash(cand_out, ffmpeg_bin)
            cmp_res = compare_media_phash(
                orig_ph,
                new_ph,
                video_threshold=video_threshold,
                audio_threshold=audio_threshold,
            )
            best_cmp = cmp_res
            if cmp_res["passed"]:
                break

        if best_tmp is None:
            return {"ok": False, "error": "未能生成处理后的文件"}

        if in_place and out_path is None:
            dest = src
            shutil.move(str(best_tmp), str(dest))
        else:
            if out_path is not None:
                dest = Path(out_path)
            else:
                tag = "_镜像_改哈希" if (mirror and phash_shift) else ("_镜像" if mirror else "_改哈希")
                dest = src.with_name(f"{src.stem}{tag}{src.suffix}")
                if dest.exists():
                    idx = 2
                    while True:
                        cand = src.with_name(f"{src.stem}{tag} ({idx}){src.suffix}")
                        if not cand.exists():
                            dest = cand
                            break
                        idx += 1
            shutil.move(str(best_tmp), str(dest))

        return {
            "ok": True,
            "kind": kind,
            "output_path": str(dest),
            "mirror": mirror,
            "phash_shift": phash_shift,
            "used_level": final_level,
            "trim_start": final_trim,
            "speed": final_speed,
            "comparison": best_cmp,
        }
    except Exception as e:
        return {"ok": False, "error": f"媒体处理异常：{e}"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
