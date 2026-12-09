"""Offline & Extensible Zero-Shot Voice Cloning (ZipVoice Base/Distill, Pocket TTS, CosyVoice/GPT-SoVITS/Fish API)
and AI Vocal/BGM Source Separation (sherpa-onnx UVR)."""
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
import urllib.parse
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .hardware import detect_hardware, model_hardware_advice
from .runtime_manager import (
    GPT_SOVITS_VERSION_FILES,
    WORKER_POOL,
    DeployCancelled,
    dir_size_mb,
    download_hf_files,
    engine_models_dir,
    engine_repo_dir,
    ensure_engine_env,
    is_gptsovits_version_ready,
    is_indextts_version_ready,
    is_qwen3_model_ready,
    resolve_endpoints,
    uninstall_engine_model,
)
from .storage import app_data_dir
from .studio_export import extract_waveform_peaks
from .subtitles import transcribe_video_to_srt

_TTS_LOCK = threading.Lock()
_TTS_CACHE: dict[str, Any] = {}  # cache_key -> sherpa_onnx.OfflineTts
_SEP_LOCK = threading.Lock()
_SEP_ENGINE: Any = None

VOCOS_NAME = "vocos_24khz.onnx"
VOCOS_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/vocos_24khz.onnx"

UVR_NAME = "UVR_MDXNET_9482.onnx"
UVR_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/source-separation-models/"
    "UVR_MDXNET_9482.onnx"
)

QWEN3_CUSTOM_SPEAKERS: list[dict[str, str]] = [
    {"id": "Vivian", "label": "Vivian（明亮利落女声 · 中文）"},
    {"id": "Serena", "label": "Serena（温暖柔和女声 · 中文）"},
    {"id": "Uncle_Fu", "label": "Uncle_Fu（低沉磁性大叔 · 中文）"},
    {"id": "Dylan", "label": "Dylan（京味爽朗青年 · 中文）"},
    {"id": "Eric", "label": "Eric（川味幽默男声 · 中文）"},
    {"id": "Ryan", "label": "Ryan（节奏感活力男声 · 英文）"},
    {"id": "Aiden", "label": "Aiden（阳光美式男声 · 英文）"},
    {"id": "Ono_Anna", "label": "Ono_Anna（灵动俏皮女声 · 日文）"},
    {"id": "Sohee", "label": "Sohee（温柔感性女声 · 韩文）"},
]

# Multi-engine, full-version voice cloning & expressive TTS catalog
VOICE_CLONE_MODELS: list[dict[str, Any]] = [
    # --- Group 1: Lightweight Built-in ONNX (Zero GPU required, ultra-fast on CPU) ---
    {
        "id": "zipvoice_distill_int8",
        "group": "轻量离线（开箱即用 · 无显卡极速）",
        "engine": "sherpa_onnx",
        "label": "ZipVoice 轻量 INT8（中英 · 8步 · 极速省内存）",
        "kind": "local_zipvoice",
        "dir_name": "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia",
        "tar_url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2",
        "size_mb": 109,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 8,
        "default_guidance": 3.0,
        "needs_vocos": True,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "体积最小、纯 CPU 极速（109MB），免额外环境，已调优 8 步 + CFG 3.0",
    },
    {
        "id": "zipvoice_distill_fp32",
        "group": "轻量离线（开箱即用 · 无显卡极速）",
        "engine": "sherpa_onnx",
        "label": "ZipVoice 蒸馏高清 FP32（中英 · 8步 · 清晰均衡）",
        "kind": "local_zipvoice",
        "dir_name": "sherpa-onnx-zipvoice-distill-fp32-zh-en-emilia",
        "tar_url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-zipvoice-distill-fp32-zh-en-emilia.tar.bz2",
        "size_mb": 478,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 8,
        "default_guidance": 3.0,
        "needs_vocos": True,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "未量化 FP32 蒸馏模型，吐字比 INT8 更细腻清晰（478MB）",
    },
    {
        "id": "zipvoice_base",
        "group": "轻量离线（开箱即用 · 无显卡极速）",
        "engine": "sherpa_onnx",
        "label": "ZipVoice 原版高精度 FP32（中英 · 16步 · 语调自然）",
        "kind": "local_zipvoice",
        "dir_name": "sherpa-onnx-zipvoice-zh-en-emilia",
        "tar_url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-zipvoice-zh-en-emilia.tar.bz2",
        "size_mb": 635,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 16,
        "default_guidance": 1.0,
        "needs_vocos": True,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "非蒸馏完整原版模型，纯 CPU 下音色还原度与语调起伏最佳（635MB）",
    },
    {
        "id": "pocket_tts",
        "group": "轻量离线（开箱即用 · 无显卡极速）",
        "engine": "sherpa_onnx",
        "label": "Pocket TTS（Kyutai · 英文高表现力）",
        "kind": "local_pocket",
        "dir_name": "sherpa-onnx-pocket-tts-2026-01-26",
        "tar_url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-pocket-tts-2026-01-26.tar.bz2",
        "size_mb": 168,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 6,
        "default_guidance": 1.0,
        "needs_vocos": False,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "Kyutai 开源英文零样本克隆，英文语调与停顿极富表现力（168MB）",
    },
    # --- Group 2: bilibili / GPT-SoVITS (All Official Versions: V5 Turbo / V5 Dev / V4 / V3 / V2ProPlus / V2Pro / V2) ---
    {
        "id": "gptsovits_v5turbo",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v5turbo",
        "label": "GPT-SoVITS V5 Turbo（最新4步极速 · 零样本高还原，推荐）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2450,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 4,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "GPT-SoVITS 最新 V5 Turbo，仅 4 步采样极速生成 48kHz 高拟真语音，免微调音色极似，CPU/RTX 40/50 均推荐",
    },
    {
        "id": "gptsovits_v5dev",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v5dev",
        "label": "GPT-SoVITS V5 Dev（最新32步满血高精度 · 旗舰拟真）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2450,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 32,
        "default_guidance": 1.3,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "GPT-SoVITS V5 完整 32 步满血版，超高音色相似度与细腻感情起伏，推荐 RTX 40/50 系显卡",
    },
    {
        "id": "gptsovits_v4",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v4",
        "label": "GPT-SoVITS V4（原生 48kHz 清晰人声 · 无金属音）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2520,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 16,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "修复 V3 金属杂音，原生 48kHz 声码器，声音清亮通透",
    },
    {
        "id": "gptsovits_v3",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v3",
        "label": "GPT-SoVITS V3（经典强情感底模 · BigVGAN 24kHz）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 3150,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 16,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "经典 V3 强情感基础模型，自然流畅、少漏字重复",
    },
    {
        "id": "gptsovits_v2proplus",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v2ProPlus",
        "label": "GPT-SoVITS V2 Pro Plus（高音色相似 · 低显存/CPU 友好）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2280,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 8,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "融合声纹增强与低硬件门槛，无显卡或低显存电脑也能稳定出好音色",
    },
    {
        "id": "gptsovits_v2pro",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v2Pro",
        "label": "GPT-SoVITS V2 Pro（高速轻量 · 音色增强）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2240,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 8,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "兼具 V2 的高速低耗与更强说话人相似度",
    },
    {
        "id": "gptsovits_v2",
        "group": "bilibili / GPT-SoVITS（一键全自动部署）",
        "engine": "gpt_sovits",
        "version": "v2",
        "label": "GPT-SoVITS V2（经典 5000h 多语种 · 最省资源）",
        "kind": "managed_gptsovits",
        "repo_id": "lj1995/GPT-SoVITS",
        "size_mb": 2150,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 8,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "支持中/英/日/韩/粤五语种，推理极快、最省显存与内存",
    },
    # --- Group 3: Bilibili IndexTTS (v2.5 / v2.0 / v1.5 / v1.0) ---
    {
        "id": "indextts_2_5",
        "group": "B站 IndexTTS（一键全自动部署 · 情感与时长可控）",
        "engine": "indextts",
        "version": "2.5",
        "label": "IndexTTS 2.5（最新 · 25Hz快推理 · 中英日西阿 · 强情感控制）",
        "kind": "managed_indextts",
        "repo_id": "IndexTeam/IndexTTS-2.5",
        "size_mb": 4280,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": True,
        "desc": "B站最新工业级 IndexTTS 2.5，支持自然语言情绪引导、精准时长控制与拼音纠音，RTX 40/50 体验极佳",
    },
    {
        "id": "indextts_2_0",
        "group": "B站 IndexTTS（一键全自动部署 · 情感与时长可控）",
        "engine": "indextts",
        "version": "2.0",
        "label": "IndexTTS 2.0（8维情感解耦 · 音色与情绪独立控制）",
        "kind": "managed_indextts",
        "repo_id": "IndexTeam/IndexTTS-2",
        "size_mb": 4690,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": True,
        "desc": "将说话人音色与情感表达解耦，支持文本情感描述与 8 维情绪权重控制",
    },
    {
        "id": "indextts_1_5",
        "group": "B站 IndexTTS（一键全自动部署 · 情感与时长可控）",
        "engine": "indextts",
        "version": "1.5",
        "label": "IndexTTS 1.5（中英高稳定性 · 轻量版）",
        "kind": "managed_indextts",
        "repo_id": "IndexTeam/IndexTTS-1.5",
        "size_mb": 3600,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "中英文朗读极其稳定、吐字清晰，显存占用低于 2.0",
    },
    {
        "id": "indextts_1_0",
        "group": "B站 IndexTTS（一键全自动部署 · 情感与时长可控）",
        "engine": "indextts",
        "version": "1.0",
        "label": "IndexTTS 1.0（初代经典零样本）",
        "kind": "managed_indextts",
        "repo_id": "IndexTeam/Index-TTS",
        "size_mb": 3100,
        "min_vram_gb": 6.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "IndexTTS 初代经典零样本克隆版本（3.1GB）",
    },
    # --- Group 4: Alibaba Qwen3-TTS (0.6B/1.7B Base, CustomVoice, VoiceDesign) ---
    {
        "id": "qwen3_0_6b_base",
        "group": "阿里通义 Qwen3-TTS（一键全自动部署 · 10语种）",
        "engine": "qwen3_tts",
        "variant": "base",
        "label": "Qwen3-TTS 0.6B Base（轻量3秒克隆 · 1.8GB · CPU/低显存推荐）",
        "kind": "managed_qwen3",
        "repo_id": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        "size_mb": 1830,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "阿里通义轻量 0.6B 零样本克隆，3 秒音频即可高自然度克隆中/英/日/韩等 10 语种，无显卡也能跑",
    },
    {
        "id": "qwen3_1_7b_base",
        "group": "阿里通义 Qwen3-TTS（一键全自动部署 · 10语种）",
        "engine": "qwen3_tts",
        "variant": "base",
        "label": "Qwen3-TTS 1.7B Base（旗舰3秒克隆 · 3.9GB · 极富情感）",
        "kind": "managed_qwen3",
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        "size_mb": 3860,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "Qwen3-TTS 旗舰 1.7B 零样本克隆，上下文理解与语调情绪表现力行业顶尖，推荐 RTX 40/50 显卡",
    },
    {
        "id": "qwen3_0_6b_custom",
        "group": "阿里通义 Qwen3-TTS（一键全自动部署 · 10语种）",
        "engine": "qwen3_tts",
        "variant": "custom",
        "label": "Qwen3-TTS 0.6B CustomVoice（内置主播音色 + 情感指令 · 1.8GB）",
        "kind": "managed_qwen3",
        "repo_id": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
        "size_mb": 1820,
        "min_vram_gb": 4.0,
        "cpu_friendly": True,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": False,
        "supports_instruct": True,
        "desc": "无需上传参考语音！内置 9 种精选多语种主播音色，支持自然语言情感指令控制语气",
    },
    {
        "id": "qwen3_1_7b_custom",
        "group": "阿里通义 Qwen3-TTS（一键全自动部署 · 10语种）",
        "engine": "qwen3_tts",
        "variant": "custom",
        "label": "Qwen3-TTS 1.7B CustomVoice（旗舰内置音色 + 细腻指令 · 3.8GB）",
        "kind": "managed_qwen3",
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "size_mb": 3840,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": False,
        "supports_instruct": True,
        "desc": "旗舰 1.7B 精选内置音色版，对情绪指令（如「激动带货」「低声耳语」「悲伤哽咽」）响应极其细腻",
    },
    {
        "id": "qwen3_1_7b_design",
        "group": "阿里通义 Qwen3-TTS（一键全自动部署 · 10语种）",
        "engine": "qwen3_tts",
        "variant": "design",
        "label": "Qwen3-TTS 1.7B VoiceDesign（文字自由捏声线 + 情感 · 3.8GB）",
        "kind": "managed_qwen3",
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "size_mb": 3840,
        "min_vram_gb": 8.0,
        "cpu_friendly": False,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": False,
        "supports_instruct": True,
        "desc": "无需参考音频！直接用文字描述想要的声线（如「30岁温柔知性女播音，略带笑意」），凭空创造专属声音",
    },
    # --- Group 5: External Custom Open-Source API Connectors ---
    {
        "id": "cosyvoice_api",
        "group": "外部自定义开源服务 API",
        "engine": "api",
        "label": "CosyVoice2 / 3 外部服务（指令情感 · API）",
        "kind": "api_cosyvoice",
        "default_url": "http://127.0.0.1:50000",
        "size_mb": 0,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": True,
        "desc": "连接你本机或局域网已部署的 CosyVoice2/3 FastAPI 服务",
    },
    {
        "id": "gptsovits_api",
        "group": "外部自定义开源服务 API",
        "engine": "api",
        "label": "GPT-SoVITS 外部服务（api_v2 · API）",
        "kind": "api_gptsovits",
        "default_url": "http://127.0.0.1:9880",
        "size_mb": 0,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "连接你本机或局域网已启动的 GPT-SoVITS api_v2 服务（默认 9880 端口）",
    },
    {
        "id": "fish_api",
        "group": "外部自定义开源服务 API",
        "engine": "api",
        "label": "Fish-Speech / OpenAudio 外部服务（API）",
        "kind": "api_fish",
        "default_url": "http://127.0.0.1:8080/v1/tts",
        "size_mb": 0,
        "min_vram_gb": 0.0,
        "cpu_friendly": True,
        "default_steps": 10,
        "default_guidance": 1.0,
        "needs_ref_voice": True,
        "supports_instruct": False,
        "desc": "连接 Fish-Speech 本地服务或 Fish Audio 云端 API（支持 API Key）",
    },
]

VOICE_MODEL_BY_ID: dict[str, dict[str, Any]] = {m["id"]: m for m in VOICE_CLONE_MODELS}

PROSODY_STYLES: list[dict[str, Any]] = [
    {"id": "auto", "label": "自然随文（按标点自动调整语气）", "instruct": "", "speed_mul": 1.0, "pitch_st": 0.0, "pause_mul": 1.0},
    {"id": "energetic", "label": "热情激动（带货/高能解说）", "instruct": "用热情激动、充满活力的语气说", "speed_mul": 1.06, "pitch_st": 0.7, "pause_mul": 0.8},
    {"id": "calm", "label": "沉稳娓娓道来（纪录片/故事）", "instruct": "用沉稳、从容、娓娓道来的语气说", "speed_mul": 0.94, "pitch_st": -0.5, "pause_mul": 1.25},
    {"id": "gentle", "label": "温柔亲切（情感/vlog旁白）", "instruct": "用温柔亲切、轻柔舒缓的语气说", "speed_mul": 0.96, "pitch_st": 0.3, "pause_mul": 1.15},
    {"id": "dramatic", "label": "抑扬顿挫（感叹与疑问强化）", "instruct": "用富有戏剧张力、抑扬顿挫的语气说", "speed_mul": 1.02, "pitch_st": 0.4, "pause_mul": 1.1},
]

PROSODY_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PROSODY_STYLES}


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


def _resolve_zipvoice_files(model_id: str = "zipvoice_distill_int8") -> dict[str, str] | None:
    spec = VOICE_MODEL_BY_ID.get(model_id) or VOICE_MODEL_BY_ID["zipvoice_distill_int8"]
    if spec["kind"] != "local_zipvoice":
        return None
    root = sherpa_models_dir()
    zdir = root / spec["dir_name"]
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
    if "int8" in model_id:
        enc = next((p for p in encoders if "int8" in p.name), encoders[0])
        dec = next((p for p in decoders if "int8" in p.name), decoders[0])
    else:
        enc = next((p for p in encoders if "int8" not in p.name), encoders[0])
        dec = next((p for p in decoders if "int8" not in p.name), decoders[0])
    return {
        "tokens": str(tokens),
        "lexicon": str(lexicon) if lexicon.is_file() else "",
        "encoder": str(enc),
        "decoder": str(dec),
        "vocoder": str(vocoder),
        "data_dir": "",
    }


def _resolve_pocket_files() -> dict[str, str] | None:
    spec = VOICE_MODEL_BY_ID["pocket_tts"]
    pdir = sherpa_models_dir() / spec["dir_name"]
    if not pdir.is_dir():
        return None

    def pick(pat: str) -> str:
        cands = sorted(pdir.glob(pat))
        if not cands:
            return ""
        non_int8 = [c for c in cands if "int8" not in c.name]
        return str(non_int8[0] if non_int8 else cands[0])

    files = {
        "lm_flow": pick("*lm_flow*.onnx"),
        "lm_main": pick("*lm_main*.onnx"),
        "encoder": pick("*encoder*.onnx"),
        "decoder": pick("*decoder*.onnx"),
        "text_conditioner": pick("*text_conditioner*.onnx"),
        "vocab_json": pick("*vocab*.json"),
        "token_scores_json": pick("*token_scores*.json"),
    }
    if all(files.values()):
        return files
    return None


def is_voice_model_ready(model_id: str, desired_torch_tag: str | None = None) -> bool:
    spec = VOICE_MODEL_BY_ID.get(model_id)
    if not spec:
        return False
    kind = spec["kind"]
    if kind == "local_zipvoice":
        return _resolve_zipvoice_files(model_id) is not None
    if kind == "local_pocket":
        return _resolve_pocket_files() is not None
    if kind == "managed_gptsovits":
        return is_gptsovits_version_ready(spec["version"], desired_torch_tag=desired_torch_tag)
    if kind == "managed_indextts":
        return is_indextts_version_ready(spec["version"], desired_torch_tag=desired_torch_tag)
    if kind == "managed_qwen3":
        return is_qwen3_model_ready(spec["id"], desired_torch_tag=desired_torch_tag)
    return True  # API models don't require local download


def get_voice_models_catalog(device_pref: str = "auto") -> list[dict[str, Any]]:
    hw = detect_hardware(device_pref)
    out = []
    for m in VOICE_CLONE_MODELS:
        item = dict(m)
        item["ready"] = is_voice_model_ready(m["id"], desired_torch_tag=hw["torch_tag"] if m["kind"].startswith("managed_") else None)
        item["advice"] = model_hardware_advice(float(m.get("min_vram_gb", 0.0)), bool(m.get("cpu_friendly", True)), hw)
        out.append(item)
    return out


def deploy_voice_model(
    model_id: str,
    *,
    device_pref: str = "auto",
    mirror_pref: str = "auto",
    proxy: str = "",
    job_id: str = "",
    cancel_ev: threading.Event | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Unified zero-touch one-click deployment for ZipVoice, Pocket TTS, GPT-SoVITS (v2-v5), IndexTTS (1.0-2.5), and Qwen3-TTS."""
    spec = VOICE_MODEL_BY_ID.get(model_id)
    if not spec:
        return {"ok": False, "error": f"未知的声音模型：{model_id}"}
    kind = spec["kind"]
    if kind.startswith("api_"):
        return {"ok": True, "model_id": model_id, "message": "外部 API 模型无需本地部署"}

    hw = detect_hardware(device_pref)
    short_name = spec["label"].split("（")[0]

    # Lightweight ONNX models (ZipVoice / Pocket TTS)
    if kind in ("local_zipvoice", "local_pocket"):
        stages = [f"下载 {short_name} 模型 (~{spec['size_mb']}MB)", "解压并校验 ONNX 模型"]

        def emit_onnx(stage_idx: int, pct: int, msg: str, log: str = "") -> None:
            if progress_cb:
                progress_cb(
                    {
                        "job_id": job_id,
                        "target_type": "voice",
                        "target_id": model_id,
                        "stage_index": stage_idx,
                        "stages": stages,
                        "percent": max(0, min(100, int(pct))),
                        "message": msg,
                        "detail_log": log,
                    }
                )

        try:
            emit_onnx(0, 4, f"开始下载 {short_name}...")
            ensure_voice_model(
                model_id,
                proxy=proxy,
                on_progress=lambda p, m: emit_onnx(1 if p >= 90 else 0, p, m, log=m),
            )
            emit_onnx(1, 100, f"{short_name} 已下载就绪，现可直接使用！")
            return {"ok": True, "model_id": model_id, "hardware": hw}
        except Exception as e:
            return {"ok": False, "error": f"下载 {short_name} 失败：{e}"}

    # Managed isolated Python engines (GPT-SoVITS / IndexTTS / Qwen3-TTS)
    engine = spec["engine"]
    stages = [
        "检测硬件算力与加速下载源",
        f"配置独立 Python 隔离环境 ({hw['torch_tag'].upper()})",
        f"下载 {short_name} 权重 (~{spec['size_mb']}MB)",
        "校验模型完整性与就绪状态",
    ]

    def emit(stage_idx: int, pct: int, msg: str, log: str = "", dl_mb: float = 0.0, tot_mb: float = 0.0, spd: float = 0.0) -> None:
        if progress_cb:
            progress_cb(
                {
                    "job_id": job_id,
                    "target_type": "voice",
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

        # Stage 1: Provision isolated uv venv + PyTorch (cu128 / cu124 / cpu) + engine deps + source zip
        emit(1, 10, f"正在配置 {engine} 独立运行环境（首次需安装 PyTorch {hw['torch_tag'].upper()}，后续切换版本免重复安装）...")
        env_pct = [10]

        def on_env_log(ln: str) -> None:
            if env_pct[0] < 42:
                env_pct[0] += 1
            emit(1, env_pct[0], f"正在部署运行环境：{ln[:72]}", log=ln)

        ensure_engine_env(
            engine=engine,
            hw=hw,
            endpoints=endpoints,
            job_id=job_id or f"voice_{model_id}",
            proxy=proxy,
            cancel_ev=cancel_ev,
            log_cb=on_env_log,
        )

        # Stage 2: Download exact model weights for the chosen version
        emit(2, 46, f"开始下载 {short_name} 模型权重（支持断点续传）...")

        def on_dl(done_b: int, tot_b: int, spd_mb: float, desc: str) -> None:
            frac = (done_b / max(1, tot_b)) if tot_b > 0 else 0.0
            pct = 46 + int(frac * 48)
            dm = done_b / (1024 * 1024)
            tm = tot_b / (1024 * 1024)
            msg = f"下载权重 {desc} ({dm:.1f}/{tm:.1f} MB · {spd_mb:.1f} MB/s)" if spd_mb > 0 else f"下载权重 {desc}"
            emit(2, pct, msg, log=desc, dl_mb=dm, tot_mb=tm, spd=spd_mb)

        if kind == "managed_gptsovits":
            ver = spec["version"]
            vspec = GPT_SOVITS_VERSION_FILES[ver]
            pre_dir = engine_repo_dir("gpt_sovits") / "GPT_SoVITS" / "pretrained_models"
            download_hf_files(
                repo_id=spec["repo_id"],
                local_dir=pre_dir,
                hf_endpoint=endpoints["hf_endpoint"],
                proxy=proxy,
                allow_files=vspec["files"],
                allow_prefixes=vspec["prefixes"],
                cancel_ev=cancel_ev,
                progress_cb=on_dl,
            )
        elif kind == "managed_indextts":
            ver = spec["version"]
            mdir = engine_models_dir("indextts") / f"v{ver}"
            download_hf_files(
                repo_id=spec["repo_id"],
                local_dir=mdir,
                hf_endpoint=endpoints["hf_endpoint"],
                proxy=proxy,
                cancel_ev=cancel_ev,
                progress_cb=on_dl,
            )
        elif kind == "managed_qwen3":
            mdir = engine_models_dir("qwen3_tts") / spec["id"]
            download_hf_files(
                repo_id=spec["repo_id"],
                local_dir=mdir,
                hf_endpoint=endpoints["hf_endpoint"],
                proxy=proxy,
                cancel_ev=cancel_ev,
                progress_cb=on_dl,
            )

        # Stage 3: Verify ready
        emit(3, 96, "正在校验环境与模型文件完整性...")
        if not is_voice_model_ready(model_id, desired_torch_tag=hw["torch_tag"]):
            raise RuntimeError("部署完成后自检未通过，部分权重文件可能未完整下载，请重试")

        emit(3, 100, f"{short_name} 部署完成，现已可直接使用！")
        return {"ok": True, "model_id": model_id, "hardware": hw}
    except DeployCancelled as e:
        return {"ok": False, "cancelled": True, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"部署 {short_name} 失败：{e}"}


def uninstall_voice_model(model_id: str) -> dict[str, Any]:
    spec = VOICE_MODEL_BY_ID.get(model_id)
    if not spec:
        return {"ok": False, "error": f"未知模型：{model_id}"}
    kind = spec["kind"]
    if kind in ("local_zipvoice", "local_pocket"):
        d = sherpa_models_dir() / spec["dir_name"]
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        return {"ok": True}
    if kind.startswith("managed_"):
        return uninstall_engine_model(spec["engine"], spec["id"], spec.get("version", ""))
    return {"ok": True}


def get_studio_model_status() -> dict[str, Any]:
    uvr = sherpa_models_dir() / UVR_NAME
    return {
        "zipvoice_ready": is_voice_model_ready("zipvoice_distill_int8") or is_voice_model_ready("zipvoice_base"),
        "zipvoice_base_ready": is_voice_model_ready("zipvoice_base"),
        "uvr_ready": uvr.is_file() and uvr.stat().st_size > 1_000_000,
        "models_dir": str(sherpa_models_dir()),
        "models": get_voice_models_catalog(),
    }


# ------------------------------------------------------------------ Resumable Model Downloader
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
    for attempt in range(1, 10):
        existing = tmp.stat().st_size if tmp.is_file() else 0
        headers = {"User-Agent": "Mozilla/5.0 TikTokDown/1.0"}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(req, timeout=35) as resp:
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
            if attempt >= 9:
                raise RuntimeError(f"下载 {label} 失败（已断点续传多次）：{e}") from e
            if on_progress:
                on_progress(pct_base, f"{label} 网络波动，第 {attempt + 1} 次断点续传中...")
            time.sleep(1.5)

    if not tmp.is_file() or tmp.stat().st_size < 100_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"下载模型文件不完整：{label} ({last_err})")
    tmp.replace(dest)


def ensure_voice_model(
    model_id: str,
    proxy: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, str]:
    spec = VOICE_MODEL_BY_ID.get(model_id)
    if not spec:
        raise ValueError(f"未知的声音克隆模型：{model_id}")

    if spec["kind"] == "local_zipvoice":
        files = _resolve_zipvoice_files(model_id)
        if files is not None:
            return files
        root = sherpa_models_dir()
        vocoder = root / VOCOS_NAME
        if not (vocoder.is_file() and vocoder.stat().st_size > 1_000_000):
            _download_file(
                VOCOS_URL, vocoder, proxy=proxy, label="声码器 Vocos 24kHz",
                on_progress=on_progress, pct_base=2, pct_span=20,
            )
        zdir = root / spec["dir_name"]
        if not (zdir.is_dir() and any(zdir.glob("*decoder*.onnx"))):
            tar_path = root / f"{spec['dir_name']}.tar.bz2"
            _download_file(
                spec["tar_url"], tar_path, proxy=proxy, label=spec["label"].split("（")[0],
                on_progress=on_progress, pct_base=22, pct_span=68,
            )
            if on_progress:
                on_progress(92, f"正在解压 {spec['dir_name']}...")
            with tarfile.open(tar_path, "r:bz2") as tf:
                tf.extractall(root)
            tar_path.unlink(missing_ok=True)
        files = _resolve_zipvoice_files(model_id)
        if files is None:
            raise RuntimeError(f"模型 {model_id} 解压后缺少必要文件，请重试")
        return files

    if spec["kind"] == "local_pocket":
        files = _resolve_pocket_files()
        if files is not None:
            return files
        root = sherpa_models_dir()
        tar_path = root / f"{spec['dir_name']}.tar.bz2"
        _download_file(
            spec["tar_url"], tar_path, proxy=proxy, label="Pocket TTS 英文零样本模型",
            on_progress=on_progress, pct_base=4, pct_span=86,
        )
        if on_progress:
            on_progress(92, "正在解压 Pocket TTS 模型...")
        with tarfile.open(tar_path, "r:bz2") as tf:
            tf.extractall(root)
        tar_path.unlink(missing_ok=True)
        files = _resolve_pocket_files()
        if files is None:
            raise RuntimeError("Pocket TTS 模型解压后缺少必要文件")
        return files

    return {}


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


# ------------------------------------------------------------------ WAV Helpers
def _read_wav_float32(wav_path: Path) -> tuple[np.ndarray, int]:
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
        data = data.reshape(-1, ch).T
    return np.ascontiguousarray(data, dtype=np.float32), int(sr)


def _write_wav_float32(wav_path: Path, samples: np.ndarray, sample_rate: int) -> None:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 2:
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
    src = Path(media_path)
    if not src.is_file():
        return {"ok": False, "error": f"文件不存在：{src}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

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
            capture_output=True, text=True, creationflags=_no_window_flag(), timeout=120,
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

        out_dir.mkdir(parents=True, exist_ok=True)
        _write_wav_float32(vocals_wav, _stem_arr(stems[0]), int(output.sample_rate))
        _write_wav_float32(bgm_wav, _stem_arr(stems[1]), int(output.sample_rate))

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
        return [it for it in items if str(it.get("wav_path") or "") and os.path.isfile(str(it["wav_path"]))]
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
    """Normalize uploaded voice audio to 24kHz mono WAV preserving FULL natural prosody & dynamic range."""
    src = Path(src_path)
    if not src.is_file():
        return {"ok": False, "error": f"音频文件不存在：{src}"}
    if not ffmpeg_bin:
        return {"ok": False, "error": "未找到 FFmpeg"}

    if on_progress:
        on_progress(15, "正在提取参考人声（保留原始语调动态，24kHz 单声道）...")

    cache_wav = studio_cache_dir() / f"voice_ref_tmp_{int(time.time() * 1000)}.wav"
    dur_cap = max(3.0, min(15.0, float(duration_sec or 12.0)))
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec > 0.01:
        cmd += ["-ss", f"{start_sec:.2f}"]
    # IMPORTANT: Do NOT use dynaudnorm (which crushes natural intonation/loudness dynamics!).
    # Use gentle highpass + EBU R128 loudnorm with wide LRA=11 to keep expressive emotion intact.
    cmd += [
        "-i", str(src),
        "-t", f"{dur_cap:.2f}",
        "-vn", "-ac", "1", "-ar", "24000",
        "-af", "highpass=f=60,loudnorm=I=-18:TP=-1.5:LRA=11",
        "-c:a", "pcm_s16le",
        str(cache_wav),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_no_window_flag(), timeout=90)
    if r.returncode != 0 or not cache_wav.is_file() or cache_wav.stat().st_size < 4000:
        return {"ok": False, "error": f"音频预处理失败：{(r.stderr or '无效音频').strip()[:220]}"}

    actual_dur = round(_wav_duration(cache_wav), 2)
    if actual_dur < 1.2:
        cache_wav.unlink(missing_ok=True)
        return {"ok": False, "error": "参考音频过短（建议上传 5~12 秒富有情感变化的清晰人声）"}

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
        joiner = "，" if asr.get("language") == "zh" else " "
        prompt_text = joiner.join(c["text"].strip() for c in cues if c.get("text"))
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
    clean_name = (name or "").strip() or f"自定义音色 {time.strftime('%m%d-%H%M')}"
    clean_prompt = (prompt_text or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "请填写参考音频对应的文字内容（精确标点有助于提升克隆语调还原度）"}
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
            Path(str(it.get("wav_path") or "")).unlink(missing_ok=True)
        else:
            kept.append(it)
    _save_voices_index(kept)
    return {"ok": True, "voices": kept}


# ------------------------------------------------------------------ Local & External Voice Cloning Engines
def _get_local_tts(model_id: str, model_files: dict[str, str], guidance_scale: float):
    g_key = f"{model_id}:{guidance_scale:.2f}"
    with _TTS_LOCK:
        if g_key in _TTS_CACHE:
            return _TTS_CACHE[g_key]
        # Keep memory bounded: evict previous model if switching heavy models
        if len(_TTS_CACHE) >= 2:
            _TTS_CACHE.clear()

        import sherpa_onnx

        threads = max(2, min(6, os.cpu_count() or 4))
        spec = VOICE_MODEL_BY_ID[model_id]
        if spec["kind"] == "local_zipvoice":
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
                guidance_scale=float(guidance_scale),
            )
            mcfg = sherpa_onnx.OfflineTtsModelConfig(
                zipvoice=zv, num_threads=threads, debug=False, provider="cpu"
            )
        elif spec["kind"] == "local_pocket":
            pk = sherpa_onnx.OfflineTtsPocketModelConfig(
                lm_flow=model_files["lm_flow"],
                lm_main=model_files["lm_main"],
                encoder=model_files["encoder"],
                decoder=model_files["decoder"],
                text_conditioner=model_files["text_conditioner"],
                vocab_json=model_files["vocab_json"],
                token_scores_json=model_files["token_scores_json"],
            )
            mcfg = sherpa_onnx.OfflineTtsModelConfig(
                pocket=pk, num_threads=threads, debug=False, provider="cpu"
            )
        else:
            raise ValueError(f"Unsupported local model kind: {spec['kind']}")

        tcfg = sherpa_onnx.OfflineTtsConfig(model=mcfg, max_num_sentences=1)
        if not tcfg.validate():
            raise RuntimeError(f"模型 {model_id} 配置校验失败")
        engine = sherpa_onnx.OfflineTts(tcfg)
        _TTS_CACHE[g_key] = engine
        return engine


def _split_tts_sentences_with_pauses(text: str, pause_mul: float = 1.0) -> list[tuple[str, float, str]]:
    """Split text into natural full-context clauses while preserving trailing punctuation cues for prosody."""
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return []
    pieces = [p.strip() for p in re.split(r"(?<=[。！？!?；;…\n])\s*", raw) if p.strip()]
    out: list[tuple[str, float, str]] = []

    def classify(s: str) -> tuple[float, str]:
        if s.endswith(("…", "...")):
            return 0.42 * pause_mul, "ellipsis"
        if s.endswith(("！", "!")):
            return 0.24 * pause_mul, "exclaim"
        if s.endswith(("？", "?")):
            return 0.26 * pause_mul, "question"
        if s.endswith(("。", ".", "；", ";")):
            return 0.28 * pause_mul, "period"
        return 0.14 * pause_mul, "comma"

    for p in pieces:
        if len(p) <= 72:
            pause, mood = classify(p)
            out.append((p, pause, mood))
        else:
            sub = [s.strip() for s in re.split(r"(?<=[，,;；])\s*", p) if s.strip()]
            buf = ""
            for s in sub:
                if buf and len(buf) + len(s) > 65:
                    pause, mood = classify(buf)
                    out.append((buf, pause, mood))
                    buf = s
                else:
                    buf = (buf + s) if buf else s
            if buf:
                pause, mood = classify(buf)
                out.append((buf, pause, mood))
    return out or [(raw, 0.2, "period")]


def _apply_prosody_polish_ffmpeg(
    wav_path: Path,
    ffmpeg_bin: str,
    *,
    pitch_semitones: float = 0.0,
    mood: str = "period",
    prosody_id: str = "auto",
) -> None:
    """Apply subtle, natural pitch/cadence inflection for exclamations/questions/selected style."""
    if not ffmpeg_bin or not wav_path.is_file():
        return
    # Subtle micro-intonation adjustments per sentence mood so ! and ? actually feel distinct
    st_shift = float(pitch_semitones or 0.0)
    vol_gain = 1.0
    if mood == "exclaim":
        st_shift += 0.45 if prosody_id in ("auto", "energetic", "dramatic") else 0.2
        vol_gain = 1.07
    elif mood == "question":
        st_shift += 0.35 if prosody_id in ("auto", "dramatic") else 0.15
    elif mood == "ellipsis":
        st_shift -= 0.25
        vol_gain = 0.94

    if abs(st_shift) < 0.08 and abs(vol_gain - 1.0) < 0.02:
        return

    ratio = 2.0 ** (st_shift / 12.0)
    tempo_comp = max(0.5, min(2.0, 1.0 / ratio))
    af = f"asetrate=24000*{ratio:.5f},aresample=24000,atempo={tempo_comp:.5f},volume={vol_gain:.3f}"
    tmp = wav_path.with_name(f"{wav_path.stem}_pr.wav")
    r = subprocess.run(
        [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path), "-af", af, "-c:a", "pcm_s16le", str(tmp)],
        capture_output=True, creationflags=_no_window_flag(), timeout=60,
    )
    if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 1000:
        tmp.replace(wav_path)
    else:
        tmp.unlink(missing_ok=True)


def _multipart_post(url: str, fields: dict[str, str], files: dict[str, tuple[str, bytes, str]], headers: dict[str, str] | None = None, timeout: int = 180) -> bytes:
    boundary = f"----TTDBoundary{uuid.uuid4().hex}"
    body = bytearray()
    for k, v in fields.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    for k, (fname, data, ctype) in files.items():
        body.extend(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{fname}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
        )
        body.extend(data)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("utf-8"))
    hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "TikTokDown/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=bytes(body), headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _synthesize_external_api(
    model_id: str,
    api_url: str,
    api_key: str,
    ref_wav: Path,
    prompt_text: str,
    text: str,
    instruct_text: str,
    speed: float,
    ffmpeg_bin: str,
) -> tuple[Path, int]:
    """Call an external open-source expressive voice cloning API (CosyVoice2/3, GPT-SoVITS, or Fish-Speech)."""
    base = (api_url or VOICE_MODEL_BY_ID[model_id].get("default_url") or "").strip().rstrip("/")
    if not base:
        raise RuntimeError("请填写开源语音服务的接口地址（如 http://127.0.0.1:50000）")

    raw_audio: bytes
    if model_id == "cosyvoice_api":
        # Official CosyVoice FastAPI endpoints: /inference_instruct2 (when instruct_text set) or /inference_zero_shot
        if instruct_text.strip():
            ep = f"{base}/inference_instruct2" if not base.endswith("/inference_instruct2") else base
            fields = {"tts_text": text, "instruct_text": instruct_text.strip()}
        else:
            ep = f"{base}/inference_zero_shot" if not base.endswith("/inference_zero_shot") else base
            fields = {"tts_text": text, "prompt_text": prompt_text}
        raw_audio = _multipart_post(ep, fields, {"prompt_wav": ("ref.wav", ref_wav.read_bytes(), "audio/wav")})
    elif model_id == "gptsovits_api":
        # GPT-SoVITS v2/v3 api_v2.py JSON POST /tts
        ep = f"{base}/tts" if not base.endswith("/tts") else base
        payload = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": str(ref_wav),
            "prompt_text": prompt_text,
            "prompt_lang": "zh",
            "speed_factor": float(speed or 1.0),
            "media_type": "wav",
        }
        req = urllib.request.Request(
            ep,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "TikTokDown/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw_audio = resp.read()
    elif model_id == "fish_api":
        # Fish-Speech / OpenAudio /v1/tts JSON endpoint with base64 reference audio
        import base64
        ep = base if base.endswith("/tts") else f"{base}/v1/tts"
        payload = {
            "text": text,
            "format": "wav",
            "references": [
                {
                    "audio": base64.b64encode(ref_wav.read_bytes()).decode("ascii"),
                    "text": prompt_text,
                }
            ],
        }
        hdrs = {"Content-Type": "application/json", "User-Agent": "TikTokDown/1.0"}
        if api_key and api_key.strip():
            hdrs["Authorization"] = f"Bearer {api_key.strip()}"
        req = urllib.request.Request(ep, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw_audio = resp.read()
    else:
        raise ValueError(f"Unsupported external engine: {model_id}")

    if len(raw_audio) < 1000:
        raise RuntimeError("外部语音服务返回音频为空，请检查服务状态与参数")

    out_wav = studio_cache_dir() / f"tts_ext_{int(time.time() * 1000)}.wav"
    # CosyVoice returns raw int16 PCM stream (22050/24000Hz) OR WAV bytes; normalize cleanly!
    if raw_audio[:4] == b"RIFF":
        out_wav.write_bytes(raw_audio)
        sr = 24000
        try:
            with wave.open(str(out_wav), "rb") as wf:
                sr = wf.getframerate()
        except Exception:
            pass
    else:
        # Assume 22050Hz/24000Hz 16-bit mono PCM (CosyVoice2 uses 24000Hz)
        sr = 24000
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(raw_audio)
    return out_wav, sr


def synthesize_with_voice(
    voice_id: str,
    text: str,
    *,
    model_id: str = "zipvoice_distill_int8",
    speed: float = 1.0,
    num_steps: int | None = None,
    guidance_scale: float | None = None,
    prosody_style: str = "auto",
    instruct_text: str = "",
    speaker: str = "",
    voice_design: str = "",
    api_url: str = "",
    api_key: str = "",
    device_pref: str = "auto",
    proxy: str = "",
    ffmpeg_bin: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Generate expressive cloned/designed speech WAV across ZipVoice, GPT-SoVITS, IndexTTS, Qwen3-TTS, and APIs."""
    clean_text = (text or "").strip()
    if not clean_text:
        return {"ok": False, "error": "请输入需要合成的配音文字"}

    spec = VOICE_MODEL_BY_ID.get(model_id) or VOICE_MODEL_BY_ID["zipvoice_distill_int8"]
    model_id = spec["id"]
    needs_ref = bool(spec.get("needs_ref_voice", True))

    prof: dict[str, Any] | None = None
    ref_wav: Path | None = None
    if needs_ref:
        profiles = list_voice_profiles()
        prof = next((v for v in profiles if v.get("id") == voice_id), None)
        if not prof:
            return {"ok": False, "error": "请先选择或克隆保存一个参考音色"}
        ref_wav = Path(prof["wav_path"])
        if not ref_wav.is_file():
            return {"ok": False, "error": "该音色的参考音频文件已丢失"}

    p_style = PROSODY_BY_ID.get(prosody_style) or PROSODY_STYLES[0]
    eff_instruct = (instruct_text or "").strip() or p_style["instruct"]
    eff_speed = max(0.6, min(1.8, float(speed or 1.0) * float(p_style["speed_mul"])))
    voice_display_name = (
        prof["name"]
        if prof
        else (f"Qwen3 · {speaker or 'Vivian'}" if spec.get("variant") == "custom" else "Qwen3 捏声线")
    )

    try:
        # --- Managed Local AI Engines (GPT-SoVITS V2~V5 / IndexTTS 1.0~2.5 / Qwen3-TTS 0.6B~1.7B) ---
        if spec["kind"].startswith("managed_"):
            hw = detect_hardware(device_pref)
            if not is_voice_model_ready(model_id, desired_torch_tag=hw["torch_tag"]):
                return {
                    "ok": False,
                    "needs_deploy": True,
                    "model_id": model_id,
                    "error": f"模型「{spec['label'].split('（')[0]}」尚未部署，请先完成一键自动部署",
                }
            short = spec["label"].split("（")[0]
            if on_progress:
                on_progress(18, f"正在启动 {short}（{hw['effective_device'].upper()}）并加载模型...")
            out_wav = studio_cache_dir() / f"tts_{spec['engine']}_{int(time.time() * 1000)}.wav"

            if spec["kind"] == "managed_qwen3":
                wreq: dict[str, Any] = {
                    "cmd": "synth",
                    "model_dir": str(engine_models_dir("qwen3_tts") / spec["id"]),
                    "variant": spec["variant"],
                    "device": hw["effective_device"],
                    "dtype": hw["torch_dtype"],
                    "text": clean_text,
                    "output_path": str(out_wav),
                    "instruct_text": eff_instruct,
                    "speaker": speaker or "Vivian",
                    "voice_design": voice_design,
                    "ref_audio": str(ref_wav) if ref_wav else "",
                    "ref_text": str((prof or {}).get("prompt_text") or "").strip(),
                }
                res = WORKER_POOL.request("qwen3_tts", wreq)
            elif spec["kind"] == "managed_indextts":
                assert ref_wav is not None
                wreq = {
                    "cmd": "synth",
                    "repo_dir": str(engine_repo_dir("indextts")),
                    "model_dir": str(engine_models_dir("indextts") / f"v{spec['version']}"),
                    "version": spec["version"],
                    "device": hw["effective_device"],
                    "ref_audio": str(ref_wav),
                    "text": clean_text,
                    "output_path": str(out_wav),
                    "prosody_style": prosody_style,
                    "instruct_text": eff_instruct,
                    "speed": eff_speed,
                }
                res = WORKER_POOL.request("indextts", wreq)
            else:
                # managed_gptsovits
                assert ref_wav is not None
                wreq = {
                    "cmd": "synth",
                    "repo_dir": str(engine_repo_dir("gpt_sovits")),
                    "version": spec["version"],
                    "device": hw["effective_device"],
                    "ref_audio": str(ref_wav),
                    "ref_text": str((prof or {}).get("prompt_text") or "").strip(),
                    "prompt_lang": str((prof or {}).get("language") or "zh"),
                    "text": clean_text,
                    "output_path": str(out_wav),
                    "speed": eff_speed,
                    "sample_steps": int(num_steps) if num_steps else int(spec.get("default_steps", 4)),
                }
                res = WORKER_POOL.request("gpt_sovits", wreq)

            if not res.get("ok") or not out_wav.is_file():
                return {"ok": False, "error": res.get("error") or f"{short} 合成失败"}
            dur = round(float(res.get("duration") or _wav_duration(out_wav)), 3)
            out_sr = int(res.get("sample_rate") or 24000)
            peaks = extract_waveform_peaks(out_wav, ffmpeg_bin, 64) if ffmpeg_bin else []
            if on_progress:
                on_progress(100, f"{short} 合成完成（{dur:.1f}s）")
            return {
                "ok": True,
                "path": str(out_wav),
                "duration": dur,
                "sample_rate": out_sr,
                "voice_id": voice_id or spec["id"],
                "voice_name": voice_display_name,
                "model_id": model_id,
                "text": clean_text,
                "peaks": peaks,
            }

        # --- External Expressive Open-Source APIs (CosyVoice2/3, GPT-SoVITS, Fish-Speech) ---
        if spec["kind"].startswith("api_"):
            assert ref_wav is not None and prof is not None
            if on_progress:
                on_progress(25, f"正在调用 {spec['label'].split('（')[0]} 合成高表现力克隆语音...")
            out_wav, out_sr = _synthesize_external_api(
                model_id,
                api_url or spec.get("default_url", ""),
                api_key,
                ref_wav,
                str(prof.get("prompt_text") or "").strip(),
                clean_text,
                eff_instruct,
                eff_speed,
                ffmpeg_bin,
            )
            dur = round(_wav_duration(out_wav), 3)
            peaks = extract_waveform_peaks(out_wav, ffmpeg_bin, 64) if ffmpeg_bin else []
            if on_progress:
                on_progress(100, f"克隆语音合成完成（{dur:.1f}s）")
            return {
                "ok": True,
                "path": str(out_wav),
                "duration": dur,
                "sample_rate": out_sr,
                "voice_id": voice_id,
                "voice_name": prof["name"],
                "model_id": model_id,
                "text": clean_text,
                "peaks": peaks,
            }

        # --- Local sherpa-onnx High-Precision Models (ZipVoice Base FP32 / Distill FP32 / INT8 / Pocket TTS) ---
        assert ref_wav is not None and prof is not None
        if on_progress:
            on_progress(4, f"正在准备 {spec['label'].split('（')[0]}...")
        model_files = ensure_voice_model(model_id, proxy=proxy, on_progress=on_progress)

        steps = int(num_steps) if num_steps else int(spec.get("default_steps", 8))
        steps = max(4, min(24, steps))
        cfg_scale = float(guidance_scale) if guidance_scale is not None else float(spec.get("default_guidance", 3.0))
        cfg_scale = max(0.5, min(5.0, cfg_scale))

        if on_progress:
            on_progress(16, f"正在加载 {spec['label'].split('（')[0]}（{steps} 步推理）...")
        tts = _get_local_tts(model_id, model_files, cfg_scale)

        prompt_samples, prompt_sr = _read_wav_float32(ref_wav)
        if prompt_samples.ndim == 2:
            prompt_samples = prompt_samples[0]
        prompt_text = str(prof.get("prompt_text") or "").strip()

        chunks = _split_tts_sentences_with_pauses(clean_text, pause_mul=float(p_style["pause_mul"]))
        all_pcm: list[np.ndarray] = []
        out_sr = 24000

        import sherpa_onnx

        for i, (sent, pause_sec, mood) in enumerate(chunks):
            if on_progress:
                pct = 20 + int((i / max(1, len(chunks))) * 74)
                on_progress(pct, f"正在用「{prof['name']}」({spec['label'].split('（')[0]}) 合成第 {i + 1}/{len(chunks)} 句...")

            sent_speed = eff_speed
            if mood == "exclaim":
                sent_speed = min(1.8, eff_speed * 1.04)
            elif mood == "ellipsis":
                sent_speed = max(0.6, eff_speed * 0.93)

            if spec["kind"] == "local_pocket":
                gcfg = sherpa_onnx.GenerationConfig()
                gcfg.reference_audio = prompt_samples.tolist()
                gcfg.reference_sample_rate = prompt_sr
                gcfg.speed = sent_speed
                gcfg.num_steps = steps
                audio = tts.generate(sent, config=gcfg)
            else:
                audio = tts.generate(
                    sent,
                    prompt_text=prompt_text,
                    prompt_samples=prompt_samples.tolist(),
                    sample_rate=prompt_sr,
                    speed=sent_speed,
                    num_steps=steps,
                )

            out_sr = int(audio.sample_rate or 24000)
            seg = np.asarray(audio.samples, dtype=np.float32)
            if len(seg) > 0:
                # Subtle mood-aware pitch/cadence shaping for natural ! / ? / style variations
                if ffmpeg_bin and (abs(p_style["pitch_st"]) >= 0.08 or mood in ("exclaim", "question", "ellipsis")):
                    seg_tmp = studio_cache_dir() / f"seg_{os.urandom(3).hex()}.wav"
                    try:
                        _write_wav_float32(seg_tmp, seg, out_sr)
                        _apply_prosody_polish_ffmpeg(
                            seg_tmp, ffmpeg_bin,
                            pitch_semitones=float(p_style["pitch_st"]),
                            mood=mood,
                            prosody_id=p_style["id"],
                        )
                        seg_mod, _ = _read_wav_float32(seg_tmp)
                        if seg_mod.ndim == 2:
                            seg_mod = seg_mod[0]
                        seg = seg_mod
                    finally:
                        seg_tmp.unlink(missing_ok=True)
                all_pcm.append(seg)
                if i < len(chunks) - 1:
                    all_pcm.append(np.zeros(int(out_sr * pause_sec), dtype=np.float32))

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
            "model_id": model_id,
            "text": clean_text,
            "peaks": peaks,
        }
    except Exception as e:
        return {"ok": False, "error": f"声音克隆合成失败：{e}"}


def synthesize_subtitles_batch(
    voice_id: str,
    cues: list[dict[str, Any]],
    *,
    model_id: str = "zipvoice_distill_int8",
    speed: float = 1.0,
    num_steps: int | None = None,
    guidance_scale: float | None = None,
    prosody_style: str = "auto",
    instruct_text: str = "",
    speaker: str = "",
    voice_design: str = "",
    api_url: str = "",
    api_key: str = "",
    device_pref: str = "auto",
    auto_fit_timing: bool = True,
    proxy: str = "",
    ffmpeg_bin: str = "",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    valid_cues = [c for c in (cues or []) if str(c.get("text") or "").strip()]
    if not valid_cues:
        return {"ok": False, "error": "字幕列表为空，请先识别或添加字幕"}
    valid_cues.sort(key=lambda x: int(x.get("start_ms", 0)))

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
            pct = 8 + int((i / len(valid_cues)) * 90)
            on_progress(pct, f"正在按时间线生成配音 {i + 1}/{len(valid_cues)}...")

        res = synthesize_with_voice(
            voice_id,
            txt,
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
            device_pref=device_pref,
            proxy=proxy,
            ffmpeg_bin=ffmpeg_bin,
        )
        if not res.get("ok"):
            if i == 0:
                return res
            continue

        raw_dur = float(res["duration"])
        fit_spd = 1.0
        if auto_fit_timing and raw_dur > slot_dur and slot_dur > 0.35:
            fit_spd = round(min(1.45, raw_dur / slot_dur), 2)

        clips.append({
            "id": f"vc_{int(time.time() * 1000)}_{i}",
            "path": res["path"],
            "voice_id": voice_id,
            "voice_name": res["voice_name"],
            "text": txt,
            "duration": raw_dur,
            "offset_sec": round(s_sec, 3),
            "speed": fit_spd,
            "volume": 1.0,
            "peaks": res.get("peaks") or [],
        })

    if not clips:
        return {"ok": False, "error": "批量配音未生成有效音频"}
    if on_progress:
        on_progress(100, f"已完成 {len(clips)} 条字幕配音并自动对齐时间线")
    return {"ok": True, "clips": clips}
