"""Media probing, waveform extraction, SRT I/O, and WYSIWYG FFmpeg video+subtitle+audio compositor."""
from __future__ import annotations

import base64
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .subtitles import Cue, write_srt


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def _make_transparent_png(w: int, h: int) -> bytes:
    """Create a valid WxH fully transparent RGBA PNG using only stdlib zlib/struct."""
    w = max(2, int(w))
    h = max(2, int(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    # Use a single zeroed scanline repeated h times; zlib compresses this to a few hundred bytes
    row = b"\x00" + (b"\x00\x00\x00\x00" * w)
    comp = zlib.compressobj(level=6)
    idat_parts = [comp.compress(row) for _ in range(h)]
    idat_parts.append(comp.flush())
    idat = b"".join(idat_parts)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def extract_waveform_peaks(media_path: str | Path, ffmpeg_bin: str, num_bars: int = 96) -> list[float]:
    """Compute normalized RMS waveform bars (0.05..1.0) quickly using FFmpeg 8kHz PCM pipe."""
    p = Path(media_path)
    if not p.is_file() or not ffmpeg_bin:
        return []
    cmd = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-i", str(p),
        "-vn", "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=_no_window_flag(), timeout=45)
        if r.returncode != 0 or len(r.stdout) < 64:
            return []
        samples = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        n = len(samples)
        bars = max(16, min(200, int(num_bars)))
        if n < bars:
            bars = max(1, n)
        chunks = np.array_split(samples, bars)
        rms = np.array([float(np.sqrt(np.mean(c * c))) if len(c) else 0.0 for c in chunks], dtype=np.float32)
        peak = float(np.max(rms)) if len(rms) else 0.0
        if peak < 1e-6:
            return [0.05] * bars
        norm = np.clip(rms / peak, 0.05, 1.0)
        return [round(float(x), 3) for x in norm]
    except Exception:
        return []


def probe_media_info(media_path: str | Path, ffmpeg_bin: str, with_peaks: bool = True) -> dict[str, Any]:
    """Probe resolution, fps, duration, audio presence, and waveform peaks for the editor."""
    p = Path(media_path)
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在：{p}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    cmd = [ffmpeg_bin, "-hide_banner", "-i", str(p)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore",
                           creationflags=_no_window_flag(), timeout=20)
        err = r.stderr or ""
    except Exception as e:
        return {"ok": False, "error": f"无法解析媒体信息：{e}"}

    dur = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m_dur:
        dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    w, h = 0, 0
    fps = 30.0
    has_video = False
    has_audio = "Audio:" in err
    for line in err.splitlines():
        if "Video:" in line and not has_video:
            has_video = True
            m_wh = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if m_wh:
                w, h = int(m_wh.group(1)), int(m_wh.group(2))
            m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if m_fps:
                try:
                    fps = max(10.0, min(60.0, float(m_fps.group(1))))
                except ValueError:
                    fps = 30.0

    # Account for display rotation metadata (e.g. vertical smartphone videos stored sideways)
    m_rot = re.search(r"displaymatrix:\s*rotation of\s*(-?\d+(?:\.\d+)?)\s*degrees", err)
    if m_rot and w and h:
        rot = abs(int(round(float(m_rot.group(1))))) % 360
        if rot in (90, 270):
            w, h = h, w

    peaks = extract_waveform_peaks(p, ffmpeg_bin, num_bars=96) if (with_peaks and has_audio) else []
    return {
        "ok": True,
        "path": str(p),
        "name": p.name,
        "width": w or 1280,
        "height": h or 720,
        "fps": round(fps, 2),
        "duration": round(dur, 3),
        "has_video": has_video,
        "has_audio": has_audio,
        "size_bytes": p.stat().st_size,
        "peaks": peaks,
    }


def _atempo_chain(speed: float) -> str:
    spd = max(0.25, min(4.0, float(speed or 1.0)))
    parts: list[str] = []
    while spd > 2.0:
        parts.append("atempo=2.0")
        spd /= 2.0
    while spd < 0.5:
        parts.append("atempo=0.5")
        spd /= 0.5
    parts.append(f"atempo={spd:.4f}")
    return ",".join(parts)


def _unique_dest(out_dir: Path, stem: str, suffix: str, ext: str = ".mp4") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    cand = out_dir / f"{stem}{suffix}{ext}"
    if not cand.exists():
        return cand
    idx = 2
    while True:
        cand = out_dir / f"{stem}{suffix} ({idx}){ext}"
        if not cand.exists():
            return cand
        idx += 1


def export_studio_srt(cues_data: list[dict[str, Any]], out_dir: str | Path, stem: str) -> dict[str, Any]:
    """Export edited subtitle cues from the studio into a clean UTF-8 .srt file."""
    cues: list[Cue] = []
    for item in sorted(cues_data or [], key=lambda x: int(x.get("start_ms", 0))):
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        s = max(0, int(item.get("start_ms", 0)))
        e = max(s + 200, int(item.get("end_ms", s + 1000)))
        cues.append(Cue(s, e, txt))
    if not cues:
        return {"ok": False, "error": "没有可导出的字幕内容"}
    dest = _unique_dest(Path(out_dir), stem, "_字幕编辑", ".srt")
    write_srt(cues, dest)
    return {"ok": True, "output_path": str(dest), "cue_count": len(cues)}


def export_studio_video(
    *,
    video_path: str | Path,
    ffmpeg_bin: str,
    out_dir: str | Path,
    subtitle_overlays: list[dict[str, Any]] | None = None,
    cues_for_srt: list[dict[str, Any]] | None = None,
    export_srt_alongside: bool = True,
    orig_audio_mode: str = "original",  # "original" | "bgm" | "vocals" | "mute"
    orig_audio_path: str = "",          # separated bgm or vocals WAV path when mode is bgm/vocals
    orig_audio_volume: float = 1.0,
    voice_clips: list[dict[str, Any]] | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Composite source video + pixel-exact WYSIWYG subtitle PNG overlays + mixed/aligned audio tracks."""
    vp = Path(video_path)
    if not vp.is_file():
        return {"ok": False, "error": f"源视频不存在：{vp}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    if on_progress:
        on_progress(5, "正在读取视频参数...")
    info = probe_media_info(vp, ffmpeg_bin, with_peaks=False)
    if not info.get("ok"):
        return info
    vid_w = int(info["width"])
    vid_h = int(info["height"])
    vid_fps = float(info["fps"] or 30.0)
    vid_dur = max(0.5, float(info["duration"] or 0.0))
    vid_has_audio = bool(info["has_audio"])

    overlays = sorted(
        [o for o in (subtitle_overlays or []) if o.get("png_b64") and int(o.get("end_ms", 0)) > int(o.get("start_ms", 0))],
        key=lambda o: int(o.get("start_ms", 0)),
    )
    active_voice_clips = [
        c for c in (voice_clips or [])
        if c.get("path") and os.path.isfile(str(c["path"])) and float(c.get("volume", 1.0)) > 0.001
    ]

    tmp_dir = Path(tempfile.mkdtemp(prefix="ttd_studio_exp_"))
    try:
        cmd: list[str] = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(vp)]
        input_idx = 1
        filter_parts: list[str] = []

        # --- 1) Video + WYSIWYG PNG Overlay Stream ---
        v_map = "0:v:0"
        if overlays:
            if on_progress:
                on_progress(15, f"正在准备 {len(overlays)} 张高清字幕图层...")
            blank_png = tmp_dir / "blank.png"
            blank_png.write_bytes(_make_transparent_png(vid_w, vid_h))

            ffconcat_lines = ["ffconcat version 1.0"]
            cursor_ms = 0
            dur_ms_total = int(round(vid_dur * 1000))

            for idx, ov in enumerate(overlays):
                s_ms = max(cursor_ms, int(ov["start_ms"]))
                e_ms = min(dur_ms_total + 500, int(ov["end_ms"]))
                if e_ms <= s_ms:
                    continue
                if s_ms > cursor_ms:
                    gap_sec = (s_ms - cursor_ms) / 1000.0
                    ffconcat_lines.append("file 'blank.png'")
                    ffconcat_lines.append(f"duration {gap_sec:.3f}")
                raw_b64 = str(ov["png_b64"])
                if "," in raw_b64:
                    raw_b64 = raw_b64.split(",", 1)[1]
                cue_png = tmp_dir / f"cue_{idx:04d}.png"
                cue_png.write_bytes(base64.b64decode(raw_b64))
                dur_sec = (e_ms - s_ms) / 1000.0
                ffconcat_lines.append(f"file '{cue_png.name}'")
                ffconcat_lines.append(f"duration {dur_sec:.3f}")
                cursor_ms = e_ms

            tail_ms = max(200, dur_ms_total - cursor_ms + 250)
            ffconcat_lines.append("file 'blank.png'")
            ffconcat_lines.append(f"duration {tail_ms / 1000.0:.3f}")
            ffconcat_lines.append("file 'blank.png'")

            concat_file = tmp_dir / "cues.ffconcat"
            concat_file.write_text("\n".join(ffconcat_lines) + "\n", encoding="utf-8")

            ov_idx = input_idx
            cmd += ["-f", "concat", "-safe", "0", "-i", str(concat_file)]
            input_idx += 1

            # Scale overlay if needed to exact source resolution & composite
            filter_parts.append(
                f"[{ov_idx}:v]fps={vid_fps:.2f},scale={vid_w}:{vid_h}:flags=lanczos,format=rgba[subov]"
            )
            filter_parts.append(
                "[0:v][subov]overlay=0:0:shortest=1:eof_action=pass[vout]"
            )
            v_map = "[vout]"

        # --- 2) Audio Mixing & Alignment ---
        # Base track (video original, separated BGM/vocals, or silence) padded/trimmed to exact video duration
        a_inputs: list[str] = []
        orig_vol = max(0.0, min(3.0, float(orig_audio_volume)))
        use_sep_file = orig_audio_mode in ("bgm", "vocals") and orig_audio_path and os.path.isfile(orig_audio_path)

        if orig_audio_mode == "mute" or orig_vol <= 0.001 or (orig_audio_mode == "original" and not vid_has_audio and not use_sep_file):
            filter_parts.append(
                f"anullsrc=r=44100:cl=stereo,atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS[abase]"
            )
            a_inputs.append("[abase]")
        elif use_sep_file:
            sep_idx = input_idx
            cmd += ["-i", str(orig_audio_path)]
            input_idx += 1
            filter_parts.append(
                f"[{sep_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                f"volume={orig_vol:.3f},apad,atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS[abase]"
            )
            a_inputs.append("[abase]")
        else:
            filter_parts.append(
                f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                f"volume={orig_vol:.3f},apad,atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS[abase]"
            )
            a_inputs.append("[abase]")

        for ci, clip in enumerate(active_voice_clips):
            c_idx = input_idx
            cmd += ["-i", str(clip["path"])]
            input_idx += 1

            c_vol = max(0.0, min(3.0, float(clip.get("volume", 1.0))))
            c_spd = float(clip.get("speed", 1.0) or 1.0)
            c_off_ms = max(0, int(round(float(clip.get("offset_sec", 0.0) or 0.0) * 1000)))
            c_trim_s = max(0.0, float(clip.get("trim_start", 0.0) or 0.0))
            c_trim_e = float(clip.get("trim_end", 0.0) or 0.0)

            chain = [f"[{c_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo"]
            if c_trim_e > c_trim_s + 0.05:
                chain.append(f"atrim=start={c_trim_s:.3f}:end={c_trim_e:.3f},asetpts=PTS-STARTPTS")
            elif c_trim_s > 0.01:
                chain.append(f"atrim=start={c_trim_s:.3f},asetpts=PTS-STARTPTS")
            if abs(c_spd - 1.0) > 0.01:
                chain.append(_atempo_chain(c_spd))
            chain.append(f"volume={c_vol:.3f}")
            if c_off_ms > 0:
                chain.append(f"adelay={c_off_ms}:all=1")
            lbl = f"[av{ci}]"
            filter_parts.append(",".join(chain) + lbl)
            a_inputs.append(lbl)

        if len(a_inputs) == 1:
            a_map = a_inputs[0]
        else:
            mix_in = "".join(a_inputs)
            filter_parts.append(
                f"{mix_in}amix=inputs={len(a_inputs)}:duration=first:dropout_transition=0:normalize=0,"
                f"alimiter=limit=0.96[aout]"
            )
            a_map = "[aout]"

        dest_mp4 = _unique_dest(Path(out_dir), vp.stem, "_编辑成品", ".mp4")
        tmp_mp4 = tmp_dir / "final_out.mp4"

        if filter_parts:
            cmd += ["-filter_complex", ";".join(filter_parts)]

        cmd += ["-map", v_map, "-map", a_map]
        if overlays:
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-c:v", "copy"]
        cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(tmp_mp4)]

        if on_progress:
            on_progress(35, "FFmpeg 正在合成最终视频（画面 + 字幕图层 + 音轨对齐）...")

        # Use Popen with -progress pipe:1 to report live percentage during encode
        prog_cmd = [cmd[0], "-progress", "pipe:1"] + cmd[1:]
        proc = subprocess.Popen(
            prog_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=_no_window_flag(),
        )
        assert proc.stdout is not None
        last_pct = 35
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    frac = min(1.0, max(0.0, (us / 1_000_000.0) / vid_dur))
                    pct = 35 + int(frac * 60)
                    if pct > last_pct:
                        last_pct = pct
                        if on_progress:
                            on_progress(pct, f"正在合成成品视频 {pct}%...")
                except ValueError:
                    pass
        _, err_out = proc.communicate(timeout=600)
        if proc.returncode != 0 or not tmp_mp4.is_file() or tmp_mp4.stat().st_size < 10_000:
            return {"ok": False, "error": f"FFmpeg 视频合成失败：{(err_out or f'退出码 {proc.returncode}').strip()[:320]}"}

        shutil.move(str(tmp_mp4), str(dest_mp4))

        srt_path = ""
        if export_srt_alongside and cues_for_srt:
            cues_obj = []
            for item in sorted(cues_for_srt, key=lambda x: int(x.get("start_ms", 0))):
                txt = str(item.get("text") or "").strip()
                if txt:
                    s = max(0, int(item.get("start_ms", 0)))
                    e = max(s + 200, int(item.get("end_ms", s + 1000)))
                    cues_obj.append(Cue(s, e, txt))
            if cues_obj:
                srt_dest = dest_mp4.with_suffix(".srt")
                write_srt(cues_obj, srt_dest)
                srt_path = str(srt_dest)

        if on_progress:
            on_progress(100, f"成品视频导出完成：{dest_mp4.name}")
        return {
            "ok": True,
            "output_path": str(dest_mp4),
            "subtitle_path": srt_path,
            "size_bytes": dest_mp4.stat().st_size,
        }
    except Exception as e:
        return {"ok": False, "error": f"视频导出异常：{e}"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
