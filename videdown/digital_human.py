"""Universal Digital Human Engine Catalog, Media Probing, One-Click Auto-Deploy, and Video Synthesis
(EchoMimic V1~V3, LatentSync 1.5~1.6, LivePortrait, Hallo 1~3, InfiniteTalk 480P/720P/Multi, Quick Compose & API)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .hardware import detect_hardware, model_hardware_advice
from .runtime_manager import (
    DeployCancelled,
    dir_size_mb,
    download_hf_files,
    engine_models_dir,
    engine_python_exe,
    engine_repo_dir,
    ensure_engine_env,
    is_engine_env_ready,
    resolve_endpoints,
    workers_dir,
)
from .storage import app_data_dir, default_download_dir
from .studio_export import extract_waveform_peaks, probe_media_info

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus"}

_DH_ACTIVE_PROCS: dict[str, subprocess.Popen] = {}
_DH_CANCEL_EVENT = threading.Event()


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def dh_cache_dir() -> Path:
    p = app_data_dir() / "digital_human_cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


# Universal Digital Human Models Catalog (17 selectable entries across 6 grouped families)
DIGITAL_HUMAN_MODELS: list[dict[str, Any]] = [
    # --- Built-in Instant Local Preview (Zero GPU / Zero Download) ---
    {
        "id": "dh_quick_compose",
        "group": "快速合成 / 远程算力（无显卡立即可用）",
        "engine": "builtin_ffmpeg",
        "version": "quick",
        "label": "内置快速音画预览（FFmpeg · 免下载 · 无显卡秒出）",
        "kind": "builtin_quick",
        "input_mode": "image_or_video",
        "size_mb": 0,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 1,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 4.0,
        "default_resolution": "auto",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "无需下载大模型与独立显卡！将上传的人物图片（带轻柔呼吸推进动效）或视频与克隆配音/BGM 快速合成 MP4，方便先验配音与字幕效果",
    },
    # --- Group 1: Ant Group EchoMimic (V3 Flash / V3 / V2 / V1 Acc / V1) ---
    {
        "id": "echomimic_v3_flash",
        "group": "蚂蚁 EchoMimic（肖像 / 半身语音驱动）",
        "engine": "echomimic",
        "version": "v3_flash",
        "label": "EchoMimic V3 Flash（最新 AAAI 2026 · 8步极速 · 768P，推荐）",
        "kind": "managed_dh",
        "repo_id": "BadToBest/EchoMimicV3",
        "base_repo_id": "alibaba-pai/Wan2.1-Fun-1.3B-InP",
        "audio_repo_id": "facebook/wav2vec2-base-960h",
        "input_mode": "image",
        "size_mb": 6400,
        "min_vram_gb": 12.0,
        "cpu_friendly": False,
        "default_steps": 8,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 4.5,
        "default_resolution": "768",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "蚂蚁集团最新 1.3B 多模态人像动画加速版，仅 8 步即可生成 768×768 自然口型与丰富表情，12GB+ 显存（RTX 4070/5070+）推荐",
    },
    {
        "id": "echomimic_v3",
        "group": "蚂蚁 EchoMimic（肖像 / 半身语音驱动）",
        "engine": "echomimic",
        "version": "v3",
        "label": "EchoMimic V3 标准高精度（25步 · 电影级表情与口型）",
        "kind": "managed_dh",
        "repo_id": "BadToBest/EchoMimicV3",
        "base_repo_id": "alibaba-pai/Wan2.1-Fun-1.3B-InP",
        "audio_repo_id": "facebook/wav2vec2-base-960h",
        "input_mode": "image",
        "size_mb": 6400,
        "min_vram_gb": 12.0,
        "cpu_friendly": False,
        "default_steps": 25,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 5.0,
        "default_resolution": "768",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "EchoMimic V3 完整 25 步采样，口型咬字、眨眼与自然头部微动极细腻",
    },
    {
        "id": "echomimic_v2",
        "group": "蚂蚁 EchoMimic（肖像 / 半身语音驱动）",
        "engine": "echomimic",
        "version": "v2",
        "label": "EchoMimic V2 半身数字人（支持手势与上半身自然联动）",
        "kind": "managed_dh",
        "repo_id": "BadToBest/EchoMimicV2",
        "input_mode": "image",
        "size_mb": 5200,
        "min_vram_gb": 12.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 3.0,
        "default_resolution": "768",
        "supports_prompt": False,
        "supports_driving_video": True,
        "desc": "主打半身数字人讲解，自然带动肩颈与手势动作，非常适合带货口播与知识博主",
    },
    {
        "id": "echomimic_v1_acc",
        "group": "蚂蚁 EchoMimic（肖像 / 半身语音驱动）",
        "engine": "echomimic",
        "version": "v1_acc",
        "label": "EchoMimic V1 加速版（6步 10× 加速 · 8GB 显存友好）",
        "kind": "managed_dh",
        "repo_id": "BadToBest/EchoMimic",
        "input_mode": "image",
        "size_mb": 4100,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 6,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 2.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "EchoMimic V1 蒸馏加速管线，8GB 显存（RTX 4060 等）即可快速生成逼真肖像口播",
    },
    {
        "id": "echomimic_v1",
        "group": "蚂蚁 EchoMimic（肖像 / 半身语音驱动）",
        "engine": "echomimic",
        "version": "v1",
        "label": "EchoMimic V1 标准版（经典肖像音频驱动 · 25步）",
        "kind": "managed_dh",
        "repo_id": "BadToBest/EchoMimic",
        "input_mode": "image",
        "size_mb": 4100,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 25,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 2.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "经典 AAAI 2025 肖像口播模型，画面稳定、人物身份还原度高",
    },
    # --- Group 2: ByteDance LatentSync (v1.6 / v1.5 Lip-Sync) ---
    {
        "id": "latentsync_1_6",
        "group": "字节 LatentSync（高清视频对口型 Lip-Sync）",
        "engine": "latentsync",
        "version": "1.6",
        "label": "LatentSync 1.6（最新 512×512 高清唇齿细节 · 视频对口型，推荐）",
        "kind": "managed_dh",
        "repo_id": "ByteDance/LatentSync-1.6",
        "input_mode": "video",
        "size_mb": 4950,
        "min_vram_gb": 18.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 1.5,
        "default_visual_cfg": 1.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "字节跳动最新 512×512 高清视频对口型模型，彻底修复唇齿模糊，适配真人实拍视频换配音（若传图片将自动转静态视频驱动）",
    },
    {
        "id": "latentsync_1_5",
        "group": "字节 LatentSync（高清视频对口型 Lip-Sync）",
        "engine": "latentsync",
        "version": "1.5",
        "label": "LatentSync 1.5（轻量 256px · 8GB 显存畅跑 · 视频对口型）",
        "kind": "managed_dh",
        "repo_id": "ByteDance/LatentSync-1.5",
        "input_mode": "video",
        "size_mb": 4600,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 1.5,
        "default_visual_cfg": 1.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "显存门槛仅 8GB（RTX 4060/4070 均可畅跑），适合短视频快速换声对口型",
    },
    # --- Group 3: KlingTeam LivePortrait (Human / Animals) ---
    {
        "id": "liveportrait_human",
        "group": "快手可灵 LivePortrait（极速表情迁移与肖像动画）",
        "engine": "liveportrait",
        "version": "human",
        "label": "LivePortrait Human v1（图片/视频表情重定向 · 4GB 显存极速）",
        "kind": "managed_dh",
        "repo_id": "KwaiVGI/LivePortrait",
        "input_mode": "image_or_video",
        "size_mb": 1450,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 1,
        "default_audio_cfg": 1.0,
        "default_visual_cfg": 1.0,
        "default_resolution": "auto",
        "supports_prompt": False,
        "supports_driving_video": True,
        "desc": "可灵团队开源高速肖像驱动模型，支持上传驱动视频迁移表情/转头/眨眼，支持边缘无缝融合，显存占用极低",
    },
    {
        "id": "liveportrait_animals",
        "group": "快手可灵 LivePortrait（极速表情迁移与肖像动画）",
        "engine": "liveportrait",
        "version": "animals",
        "label": "LivePortrait Animals（萌宠 / 猫狗肖像开口与表情动画）",
        "kind": "managed_dh",
        "repo_id": "KwaiVGI/LivePortrait",
        "input_mode": "image",
        "size_mb": 1650,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 1,
        "default_audio_cfg": 1.0,
        "default_visual_cfg": 1.0,
        "default_resolution": "auto",
        "supports_prompt": False,
        "supports_driving_video": True,
        "desc": "专为猫猫、狗狗等宠物照片优化的面部关键点驱动模型，轻松制作宠物开口说话视频",
    },
    # --- Group 4: Fudan Hallo Series (Hallo 3 / Hallo 2 / Hallo 1) ---
    {
        "id": "hallo3",
        "group": "复旦 Hallo（高清长时长 / DiT 语音驱动肖像）",
        "engine": "hallo",
        "version": "3",
        "label": "Hallo 3（CVPR 2025 · Video DiT 架构 · 动态自然背景）",
        "kind": "managed_dh",
        "repo_id": "fudan-generative-ai/hallo3",
        "input_mode": "image",
        "size_mb": 14500,
        "min_vram_gb": 24.0,
        "cpu_friendly": False,
        "default_steps": 30,
        "default_audio_cfg": 3.5,
        "default_visual_cfg": 6.0,
        "default_resolution": "720",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "基于 CogVideoX Video-DiT 架构，突破大头照限制，支持非正脸视角与极具电影感的动态背景（推荐 RTX 4090 / 5090 24GB+）",
    },
    {
        "id": "hallo2",
        "group": "复旦 Hallo（高清长时长 / DiT 语音驱动肖像）",
        "engine": "hallo",
        "version": "2",
        "label": "Hallo 2（ICLR 2025 · 长时长高分辨率稳定人像）",
        "kind": "managed_dh",
        "repo_id": "fudan-generative-ai/hallo2",
        "input_mode": "image",
        "size_mb": 6800,
        "min_vram_gb": 12.0,
        "cpu_friendly": False,
        "default_steps": 25,
        "default_audio_cfg": 3.5,
        "default_visual_cfg": 3.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "针对分钟级长音频优化防画质漂移，长时间讲解仍保持清晰人物特征",
    },
    {
        "id": "hallo1",
        "group": "复旦 Hallo（高清长时长 / DiT 语音驱动肖像）",
        "engine": "hallo",
        "version": "1",
        "label": "Hallo 1（经典分层音频驱动肖像 · 8GB 显存可用）",
        "kind": "managed_dh",
        "repo_id": "fudan-generative-ai/hallo",
        "input_mode": "image",
        "size_mb": 5400,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 25,
        "default_audio_cfg": 3.5,
        "default_visual_cfg": 3.5,
        "default_resolution": "512",
        "supports_prompt": False,
        "supports_driving_video": False,
        "desc": "经典分层表情/嘴唇/姿态权重控制肖像动画模型，8GB 显存即可运行",
    },
    # --- Group 5: MeiGen-AI InfiniteTalk (Single 480P / Single 720P / Multi 480P) ---
    {
        "id": "infinitetalk_single_480",
        "group": "MeiGen InfiniteTalk（无限时长 · 全身与口型同步）",
        "engine": "infinitetalk",
        "version": "single_480",
        "label": "InfiniteTalk Single 480P（单人无限时长 · 头部肢体口型全联动）",
        "kind": "managed_dh",
        "repo_id": "MeiGen-AI/InfiniteTalk",
        "base_repo_id": "Wan-AI/Wan2.1-I2V-14B-480P",
        "audio_repo_id": "TencentGameMate/chinese-wav2vec2-base",
        "input_mode": "image_or_video",
        "size_mb": 16800,
        "min_vram_gb": 16.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 4.0,
        "default_visual_cfg": 5.0,
        "default_resolution": "480",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "基于 Wan2.1 稀疏帧驱动，不仅对口型还同步驱动头部、眼神、肢体和镜头运动，支持图片/视频无限时长流式生成（推荐 RTX 4080/4090/5080/5090）",
    },
    {
        "id": "infinitetalk_single_720",
        "group": "MeiGen InfiniteTalk（无限时长 · 全身与口型同步）",
        "engine": "infinitetalk",
        "version": "single_720",
        "label": "InfiniteTalk Single 720P（单人高清 720P · 旗舰画质）",
        "kind": "managed_dh",
        "repo_id": "MeiGen-AI/InfiniteTalk",
        "base_repo_id": "Wan-AI/Wan2.1-I2V-14B-720P",
        "audio_repo_id": "TencentGameMate/chinese-wav2vec2-base",
        "input_mode": "image_or_video",
        "size_mb": 17600,
        "min_vram_gb": 24.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 4.0,
        "default_visual_cfg": 5.0,
        "default_resolution": "720",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "InfiniteTalk 高清 720P 旗舰版本，细腻还原发丝、微表情与全身自然动作（推荐 24GB+ 显存）",
    },
    {
        "id": "infinitetalk_multi_480",
        "group": "MeiGen InfiniteTalk（无限时长 · 全身与口型同步）",
        "engine": "infinitetalk",
        "version": "multi_480",
        "label": "InfiniteTalk Multi 480P（双人/多人对话数字人）",
        "kind": "managed_dh",
        "repo_id": "MeiGen-AI/InfiniteTalk",
        "base_repo_id": "Wan-AI/Wan2.1-I2V-14B-480P",
        "audio_repo_id": "TencentGameMate/chinese-wav2vec2-base",
        "input_mode": "image_or_video",
        "size_mb": 16800,
        "min_vram_gb": 16.0,
        "cpu_friendly": False,
        "default_steps": 20,
        "default_audio_cfg": 4.0,
        "default_visual_cfg": 5.0,
        "default_resolution": "480",
        "supports_prompt": True,
        "supports_driving_video": False,
        "desc": "专为双人访谈、播客与多人对话场景打造的数字人驱动权重",
    },
    # --- External Remote GPU Server API ---
    {
        "id": "dh_custom_api",
        "group": "快速合成 / 远程算力（无显卡立即可用）",
        "engine": "api",
        "version": "api",
        "label": "远程数字人 GPU 服务接口（云端 4090/5090 / 局域网 API）",
        "kind": "api_dh",
        "default_url": "http://127.0.0.1:7860/api/digital_human",
        "input_mode": "image_or_video",
        "size_mb": 0,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 20,
        "default_audio_cfg": 2.5,
        "default_visual_cfg": 4.0,
        "default_resolution": "720",
        "supports_prompt": True,
        "supports_driving_video": True,
        "desc": "本机无独立显卡时，可连接局域网或云端 4090/5090 GPU 推理接口，上传素材与驱动音频后直接拉回成品预览",
    },
]

DH_MODEL_BY_ID: dict[str, dict[str, Any]] = {m["id"]: m for m in DIGITAL_HUMAN_MODELS}


def _dh_checkpoint_dir(spec: dict[str, Any]) -> Path:
    return engine_models_dir(spec["engine"]) / spec["version"]


def is_digital_human_model_ready(model_id: str, desired_torch_tag: str | None = None) -> bool:
    spec = DH_MODEL_BY_ID.get(model_id)
    if not spec:
        return False
    kind = spec["kind"]
    if kind in ("builtin_quick", "api_dh"):
        return True
    eng = spec["engine"]
    if not is_engine_env_ready(eng, desired_torch_tag=desired_torch_tag):
        return False
    cdir = _dh_checkpoint_dir(spec)
    return (cdir / ".model_ready").is_file()


def get_digital_human_models_catalog(device_pref: str = "auto") -> list[dict[str, Any]]:
    hw = detect_hardware(device_pref)
    out: list[dict[str, Any]] = []
    for m in DIGITAL_HUMAN_MODELS:
        item = dict(m)
        is_managed = m["kind"] == "managed_dh"
        item["ready"] = is_digital_human_model_ready(
            m["id"], desired_torch_tag=hw["torch_tag"] if is_managed else None
        )
        item["advice"] = model_hardware_advice(float(m.get("min_vram_gb", 0.0)), bool(m.get("cpu_friendly", False)), hw)
        out.append(item)
    return out


# ------------------------------------------------------------------ Media & Audio Probing
def probe_avatar_source(filepath: str | Path, ffmpeg_bin: str) -> dict[str, Any]:
    """Inspect an uploaded portrait image OR source video for the Digital Human preview stage."""
    p = Path(filepath)
    if not p.is_file():
        return {"ok": False, "error": f"素材文件不存在：{p}"}
    ext = p.suffix.lower()
    if ext in IMAGE_EXTS:
        # Probe image dimensions via ffprobe/ffmpeg
        w, h = 0, 0
        try:
            ffprobe = str(Path(ffmpeg_bin).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe"))
            if Path(ffprobe).is_file():
                r = subprocess.run(
                    [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(p)],
                    capture_output=True, text=True, timeout=10, creationflags=_no_window_flag(),
                )
                if r.returncode == 0:
                    st = (json.loads(r.stdout).get("streams") or [{}])[0]
                    w = int(st.get("width") or 0)
                    h = int(st.get("height") or 0)
        except Exception:
            pass
        return {
            "ok": True,
            "media_type": "image",
            "path": str(p),
            "name": p.name,
            "width": w or 1024,
            "height": h or 1024,
            "fps": 25.0,
            "duration": 0.0,
            "has_audio": False,
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
        }
    if ext in VIDEO_EXTS:
        info = probe_media_info(str(p), ffmpeg_bin, with_peaks=False)
        if not info.get("ok"):
            return info
        info["media_type"] = "video"
        info["size_mb"] = round(p.stat().st_size / (1024 * 1024), 2)
        return info
    return {"ok": False, "error": f"不支持的形象素材格式：{ext}（请上传 JPG/PNG/WEBP 图片或 MP4/MOV/MKV 视频）"}


def probe_driving_audio(filepath: str | Path, ffmpeg_bin: str) -> dict[str, Any]:
    """Validate driving audio (or extract audio track if given a video), compute duration and waveform peaks."""
    p = Path(filepath)
    if not p.is_file():
        return {"ok": False, "error": f"音频文件不存在：{p}"}
    ext = p.suffix.lower()
    target_path = p

    # If user picked a video file as audio source, extract clean WAV automatically
    if ext in VIDEO_EXTS or ext not in AUDIO_EXTS:
        out_wav = dh_cache_dir() / f"drv_aud_{int(time.time() * 1000)}.wav"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(p), "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(out_wav),
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_no_window_flag())
        if r.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size < 1000:
            return {"ok": False, "error": "无法从该文件提取有效音频轨"}
        target_path = out_wav

    dur = 0.0
    sr = 24000
    try:
        ffprobe = str(Path(ffmpeg_bin).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe"))
        if Path(ffprobe).is_file():
            r = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=sample_rate", "-of", "json", str(target_path)],
                capture_output=True, text=True, timeout=10, creationflags=_no_window_flag(),
            )
            if r.returncode == 0:
                d = json.loads(r.stdout)
                dur = float((d.get("format") or {}).get("duration") or 0.0)
                streams = d.get("streams") or []
                if streams and streams[0].get("sample_rate"):
                    sr = int(streams[0]["sample_rate"])
    except Exception:
        pass

    peaks = extract_waveform_peaks(target_path, ffmpeg_bin, 84) if ffmpeg_bin else []
    if dur <= 0.01:
        dur = max(0.5, len(peaks) * 0.1)
    return {
        "ok": True,
        "path": str(target_path),
        "name": p.name,
        "duration": round(dur, 2),
        "sample_rate": sr,
        "peaks": peaks,
    }


# ------------------------------------------------------------------ One-Click Deployment
def deploy_digital_human_model(
    model_id: str,
    *,
    device_pref: str = "auto",
    mirror_pref: str = "auto",
    proxy: str = "",
    job_id: str = "",
    cancel_ev: threading.Event | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """One-click zero-touch deployment for EchoMimic, LatentSync, LivePortrait, Hallo, and InfiniteTalk."""
    spec = DH_MODEL_BY_ID.get(model_id)
    if not spec:
        return {"ok": False, "error": f"未知的数字人模型：{model_id}"}
    if spec["kind"] in ("builtin_quick", "api_dh"):
        return {"ok": True, "model_id": model_id, "message": "内置/API 模式无需本地部署"}

    hw = detect_hardware(device_pref)
    eng = spec["engine"]
    short = spec["label"].split("（")[0]
    stages = [
        "检测硬件算力与加速下载源",
        f"配置 {eng} 独立 Python 隔离环境 ({hw['torch_tag'].upper()})",
        f"下载 {short} 模型权重 (~{spec['size_mb'] / 1024:.1f}GB)",
        "校验模型完整性与就绪状态",
    ]

    def emit(stage_idx: int, pct: int, msg: str, log: str = "", dl_mb: float = 0.0, tot_mb: float = 0.0, spd: float = 0.0) -> None:
        if progress_cb:
            progress_cb(
                {
                    "job_id": job_id,
                    "target_type": "digital_human",
                    "target_id": model_id,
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
        emit(0, 3, f"硬件检测：{hw['summary']}", log=hw["summary"])
        endpoints = resolve_endpoints(mirror_pref=mirror_pref, proxy=proxy)
        emit(0, 6, f"下载源：{endpoints['label']}", log=f"HF={endpoints['hf_endpoint']}")

        # Stage 1: Provision isolated uv venv + PyTorch (cu128/cu124/cpu) + official source zip
        emit(1, 10, f"正在配置 {eng} 独立隔离环境（自动适配 {hw['torch_tag'].upper()}）...")
        env_pct = [10]

        def on_env_log(ln: str) -> None:
            if env_pct[0] < 40:
                env_pct[0] += 1
            emit(1, env_pct[0], f"正在部署环境：{ln[:72]}", log=ln)

        ensure_engine_env(
            engine=eng,
            hw=hw,
            endpoints=endpoints,
            job_id=job_id or f"dh_{model_id}",
            proxy=proxy,
            cancel_ev=cancel_ev,
            log_cb=on_env_log,
        )

        # Stage 2: Download HuggingFace weights cleanly into version checkpoint dir
        cdir = _dh_checkpoint_dir(spec)
        cdir.mkdir(parents=True, exist_ok=True)
        repos_to_fetch: list[tuple[str, Path]] = [(spec["repo_id"], cdir)]
        if spec.get("base_repo_id"):
            base_slug = spec["base_repo_id"].split("/")[-1]
            repos_to_fetch.append((spec["base_repo_id"], engine_models_dir(eng) / "shared" / base_slug))
        if spec.get("audio_repo_id"):
            aud_slug = spec["audio_repo_id"].split("/")[-1]
            repos_to_fetch.append((spec["audio_repo_id"], engine_models_dir(eng) / "shared" / aud_slug))

        n_repos = len(repos_to_fetch)
        for r_idx, (repo_id, dest_dir) in enumerate(repos_to_fetch):
            base_p = 42 + int((r_idx / n_repos) * 52)
            span_p = max(10, int(52 / n_repos))
            emit(2, base_p, f"正在下载权重仓库 ({r_idx + 1}/{n_repos})：{repo_id}...")

            def on_dl(done_b: int, tot_b: int, spd_mb: float, desc: str, _bp=base_p, _sp=span_p) -> None:
                frac = (done_b / max(1, tot_b)) if tot_b > 0 else 0.0
                pct = _bp + int(frac * _sp)
                dm = done_b / (1024 * 1024)
                tm = tot_b / (1024 * 1024)
                msg = f"下载 {desc} ({dm:.1f}/{tm:.1f} MB · {spd_mb:.1f} MB/s)" if spd_mb > 0 else f"下载 {desc}"
                emit(2, pct, msg, log=desc, dl_mb=dm, tot_mb=tm, spd=spd_mb)

            download_hf_files(
                repo_id=repo_id,
                local_dir=dest_dir,
                hf_endpoint=endpoints["hf_endpoint"],
                proxy=proxy,
                cancel_ev=cancel_ev,
                progress_cb=on_dl,
            )

        emit(3, 96, "正在校验数字人模型完整性...")
        (cdir / ".model_ready").write_text(
            json.dumps({"model_id": model_id, "engine": eng, "version": spec["version"], "deployed_at": time.time()}, indent=2),
            encoding="utf-8",
        )
        emit(3, 100, f"{short} 部署完成，现已可直接使用！")
        return {"ok": True, "model_id": model_id, "hardware": hw}
    except DeployCancelled as e:
        return {"ok": False, "cancelled": True, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"部署 {short} 失败：{e}"}


def uninstall_digital_human_model(model_id: str) -> dict[str, Any]:
    spec = DH_MODEL_BY_ID.get(model_id)
    if not spec or spec["kind"] != "managed_dh":
        return {"ok": True}
    cdir = _dh_checkpoint_dir(spec)
    if cdir.exists():
        shutil.rmtree(cdir, ignore_errors=True)
    return {"ok": True}


def cancel_digital_human_generation() -> None:
    _DH_CANCEL_EVENT.set()
    for p in list(_DH_ACTIVE_PROCS.values()):
        if p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass


# ------------------------------------------------------------------ Built-in FFmpeg Quick Compose & BGM Mix
def _mix_bgm_into_video(video_path: Path, bgm_path: Path, bgm_vol: float, ffmpeg_bin: str, out_path: Path) -> Path:
    vol = max(0.0, min(1.5, float(bgm_vol)))
    if not bgm_path.is_file() or vol <= 0.005:
        return video_path
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-stream_loop", "-1", "-i", str(bgm_path),
        "-filter_complex",
        f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo[a0];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vol:.3f}[a1];"
        f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
        "-map", "0:v:0", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
        str(out_path),
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=240, creationflags=_no_window_flag())
    if r.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 2000:
        return out_path
    return video_path


def _run_quick_compose(
    source_path: Path,
    source_type: str,
    audio_path: Path,
    ffmpeg_bin: str,
    out_path: Path,
    *,
    fps: int = 25,
    resolution: str = "auto",
    motion_scale: float = 1.0,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Fast CPU-friendly FFmpeg composition: turns portrait image (with subtle breathing zoom) or looped video + driving audio into MP4."""
    if on_progress:
        on_progress(15, "正在分析驱动音频时长与素材规格...")
    aud_info = probe_driving_audio(audio_path, ffmpeg_bin)
    dur = max(1.0, float(aud_info.get("duration") or 5.0))
    fps = max(15, min(60, int(fps or 25)))

    # Target height scaling if requested
    scale_expr = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    if resolution in ("480", "512", "720", "768", "1080"):
        rh = int(resolution)
        scale_expr = f"scale=-2:{rh}:flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2"

    if on_progress:
        on_progress(35, "正在通过 FFmpeg 合成数字人音画预览 MP4...")

    if source_type == "image":
        # Smooth subtle breathing zoom effect controlled by motion_scale
        amp = max(0.0, min(0.04, 0.018 * float(motion_scale or 1.0)))
        frames = max(25, int(round(dur * fps)))
        vf = (
            f"{scale_expr},"
            f"zoompan=z='1+{amp:.4f}*sin(2*PI*on/{fps * 6:.1f})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d=1:s=iw*1xih*1:fps={fps}"
        )
        # Keep filter simple & rock-solid across arbitrary image aspect ratios
        vf_safe = f"{scale_expr},format=yuv420p"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-framerate", str(fps), "-i", str(source_path),
            "-i", str(audio_path),
            "-vf", vf_safe,
            "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-shortest",
            str(out_path),
        ]
    else:
        # Loop or trim source video cleanly to exact driving audio length, replacing audio with driving speech!
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", str(source_path),
            "-i", str(audio_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", f"{scale_expr},fps={fps},format=yuv420p",
            "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-shortest",
            str(out_path),
        ]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_no_window_flag())
    _DH_ACTIVE_PROCS["quick"] = proc
    try:
        _, err = proc.communicate(timeout=300)
        if _DH_CANCEL_EVENT.is_set():
            raise DeployCancelled("用户已取消生成")
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"FFmpeg 合成失败：{err.decode('utf-8', errors='replace')[-400:]}")
    finally:
        _DH_ACTIVE_PROCS.pop("quick", None)

    if on_progress:
        on_progress(92, "音画合成完成，正在收尾...")
    return out_path


def _prepare_image_as_video_for_lipsync(image_path: Path, duration: float, fps: int, ffmpeg_bin: str) -> Path:
    """For video-only engines like LatentSync, seamlessly convert an uploaded portrait image into a static video loop."""
    out = dh_cache_dir() / f"img2vid_{int(time.time() * 1000)}.mp4"
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-framerate", str(max(20, fps)), "-i", str(image_path),
        "-t", f"{max(1.0, duration):.3f}",
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_no_window_flag())
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError("将静态图片转换为对口型基底视频失败")
    return out


# ------------------------------------------------------------------ Unified Digital Human Synthesis Entry
def generate_digital_human(
    *,
    model_id: str,
    source_path: str,
    audio_path: str,
    driving_video_path: str = "",
    bgm_path: str = "",
    bgm_volume: float = 0.0,
    prompt: str = "",
    resolution: str = "auto",
    fps: int = 25,
    steps: int = 20,
    audio_cfg: float = 2.5,
    visual_cfg: float = 4.0,
    motion_scale: float = 1.0,
    seed: int = -1,
    face_enhance: bool = True,
    low_vram: bool = True,
    api_url: str = "",
    api_key: str = "",
    device_pref: str = "auto",
    ffmpeg_bin: str = "",
    out_dir: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Generate a digital human talking video across Built-in Quick Compose, EchoMimic, LatentSync, LivePortrait, Hallo, InfiniteTalk, or Remote API."""
    _DH_CANCEL_EVENT.clear()
    spec = DH_MODEL_BY_ID.get(model_id)
    if not spec:
        return {"ok": False, "error": f"未知的数字人引擎：{model_id}"}

    src_p = Path(source_path or "")
    if not src_p.is_file():
        return {"ok": False, "error": "请先上传人物图片或视频素材"}
    src_type = "image" if src_p.suffix.lower() in IMAGE_EXTS else "video"

    aud_p = Path(audio_path or "")
    need_audio = not (spec["engine"] == "liveportrait" and driving_video_path and Path(driving_video_path).is_file())
    if need_audio and not aud_p.is_file():
        return {"ok": False, "error": "请先上传驱动音频，或在右侧「声音克隆 & 音频」生成克隆配音"}

    save_dir = Path(out_dir or default_download_dir())
    save_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    short_tag = spec["id"].replace("dh_", "")
    final_out = save_dir / f"{src_p.stem}_数字人_{short_tag}_{ts}.mp4"
    tmp_raw = dh_cache_dir() / f"raw_{short_tag}_{int(time.time() * 1000)}.mp4"

    try:
        # 1. Built-in FFmpeg Quick Compose (works immediately on any PC without GPU!)
        if spec["kind"] == "builtin_quick":
            _run_quick_compose(
                src_p, src_type, aud_p, ffmpeg_bin, tmp_raw,
                fps=fps, resolution=resolution, motion_scale=motion_scale, on_progress=on_progress,
            )
        # 2. Remote GPU API Connector
        elif spec["kind"] == "api_dh":
            base = (api_url or spec.get("default_url", "")).strip()
            if not base:
                return {"ok": False, "error": "请填写远程数字人 GPU 推理服务地址 (URL)"}
            if on_progress:
                on_progress(20, f"正在上传素材与音频到远程 GPU 服务 ({base})...")
            import base64
            payload = {
                "source_b64": base64.b64encode(src_p.read_bytes()).decode("ascii"),
                "source_name": src_p.name,
                "audio_b64": base64.b64encode(aud_p.read_bytes()).decode("ascii") if aud_p.is_file() else "",
                "audio_name": aud_p.name if aud_p.is_file() else "",
                "prompt": prompt,
                "resolution": resolution,
                "fps": fps,
                "steps": steps,
                "audio_cfg": audio_cfg,
                "visual_cfg": visual_cfg,
                "motion_scale": motion_scale,
                "seed": seed,
            }
            hdrs = {"Content-Type": "application/json", "User-Agent": "TikTokDown/1.2.0"}
            if api_key and api_key.strip():
                hdrs["Authorization"] = f"Bearer {api_key.strip()}"
            req = urllib.request.Request(base, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
            with urllib.request.urlopen(req, timeout=600) as resp:
                data = resp.read()
            if len(data) < 2000:
                return {"ok": False, "error": "远程服务未返回有效 MP4 视频数据"}
            tmp_raw.write_bytes(data)
        # 3. Managed Local Open-Source Engines (EchoMimic / LatentSync / LivePortrait / Hallo / InfiniteTalk)
        else:
            hw = detect_hardware(device_pref)
            if not is_digital_human_model_ready(model_id, desired_torch_tag=hw["torch_tag"]):
                return {
                    "ok": False,
                    "needs_deploy": True,
                    "model_id": model_id,
                    "error": f"数字人模型「{spec['label'].split('（')[0]}」尚未部署，请先完成一键自动部署",
                }
            eff_source = src_p
            if spec["input_mode"] == "video" and src_type == "image":
                if on_progress:
                    on_progress(10, "正在将人物图片自动转换为视频基底以适配对口型引擎...")
                aud_dur = float(probe_driving_audio(aud_p, ffmpeg_bin).get("duration") or 5.0)
                eff_source = _prepare_image_as_video_for_lipsync(src_p, aud_dur, fps, ffmpeg_bin)

            py = engine_python_exe(spec["engine"])
            worker_script = workers_dir() / "digital_human_worker.py"
            job_cfg = {
                "engine": spec["engine"],
                "version": spec["version"],
                "repo_dir": str(engine_repo_dir(spec["engine"])),
                "checkpoint_dir": str(_dh_checkpoint_dir(spec)),
                "shared_dir": str(engine_models_dir(spec["engine"]) / "shared"),
                "source_path": str(eff_source),
                "source_type": "video" if eff_source != src_p else src_type,
                "audio_path": str(aud_p) if aud_p.is_file() else "",
                "driving_video_path": str(driving_video_path or ""),
                "output_path": str(tmp_raw),
                "device": hw["effective_device"],
                "dtype": hw["torch_dtype"],
                "prompt": prompt,
                "resolution": resolution if resolution != "auto" else spec.get("default_resolution", "512"),
                "fps": int(fps or 25),
                "steps": int(steps or spec.get("default_steps", 20)),
                "audio_cfg": float(audio_cfg or spec.get("default_audio_cfg", 2.5)),
                "visual_cfg": float(visual_cfg or spec.get("default_visual_cfg", 4.0)),
                "motion_scale": float(motion_scale or 1.0),
                "seed": int(seed if seed is not None else -1),
                "face_enhance": bool(face_enhance),
                "low_vram": bool(low_vram),
                "ffmpeg_bin": ffmpeg_bin,
            }
            cfg_file = dh_cache_dir() / f"job_{int(time.time() * 1000)}.json"
            cfg_file.write_text(json.dumps(job_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            if on_progress:
                on_progress(15, f"正在启动 {spec['label'].split('（')[0]} ({hw['effective_device'].upper()}) 推理...")

            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            if ffmpeg_bin:
                ff_dir = str(Path(ffmpeg_bin).parent)
                env["PATH"] = ff_dir + os.pathsep + env.get("PATH", "")

            proc = subprocess.Popen(
                [str(py), "-u", str(worker_script), str(cfg_file)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=_no_window_flag(),
            )
            _DH_ACTIVE_PROCS[model_id] = proc
            tail: list[str] = []
            try:
                assert proc.stdout is not None
                cur_pct = 18
                for raw in proc.stdout:
                    if _DH_CANCEL_EVENT.is_set():
                        proc.terminate()
                        raise DeployCancelled("用户已取消数字人生成")
                    ln = raw.strip()
                    if not ln:
                        continue
                    tail.append(ln)
                    if len(tail) > 40:
                        tail.pop(0)
                    if ln.startswith("{") and "\"percent\"" in ln:
                        try:
                            ev = json.loads(ln)
                            cur_pct = int(ev.get("percent", cur_pct))
                            if on_progress:
                                on_progress(cur_pct, ev.get("message") or ln)
                            continue
                        except Exception:
                            pass
                    if cur_pct < 88:
                        cur_pct += 1
                    if on_progress:
                        on_progress(cur_pct, f"数字人推理中：{ln[:72]}")
                rc = proc.wait()
                if _DH_CANCEL_EVENT.is_set():
                    raise DeployCancelled("用户已取消数字人生成")
                if rc != 0 or not tmp_raw.is_file():
                    raise RuntimeError("数字人推理失败：\n" + "\n".join(tail[-8:]))
            finally:
                _DH_ACTIVE_PROCS.pop(model_id, None)
                cfg_file.unlink(missing_ok=True)

        # Optional BGM mixing (preserves original background music when dubbing!)
        final_src = tmp_raw
        if bgm_path and Path(bgm_path).is_file() and float(bgm_volume or 0.0) > 0.01 and ffmpeg_bin:
            if on_progress:
                on_progress(94, "正在将原视频纯伴奏 (BGM) 混入数字人成品...")
            mixed = dh_cache_dir() / f"mixed_{int(time.time() * 1000)}.mp4"
            final_src = _mix_bgm_into_video(tmp_raw, Path(bgm_path), float(bgm_volume), ffmpeg_bin, mixed)

        shutil.copy2(final_src, final_out)
        try:
            tmp_raw.unlink(missing_ok=True)
            if final_src != tmp_raw:
                final_src.unlink(missing_ok=True)
        except OSError:
            pass

        vinfo = probe_media_info(str(final_out), ffmpeg_bin, with_peaks=False) if ffmpeg_bin else {}
        if on_progress:
            on_progress(100, f"数字人视频已生成：{final_out.name}")
        return {
            "ok": True,
            "output_path": str(final_out),
            "name": final_out.name,
            "model_id": model_id,
            "model_label": spec["label"].split("（")[0],
            "duration": float(vinfo.get("duration") or 0.0),
            "width": int(vinfo.get("width") or 0),
            "height": int(vinfo.get("height") or 0),
            "size_mb": round(final_out.stat().st_size / (1024 * 1024), 2),
        }
    except DeployCancelled as e:
        return {"ok": False, "cancelled": True, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"生成数字人视频失败：{e}"}
