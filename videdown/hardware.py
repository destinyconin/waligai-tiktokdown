"""Hardware detection & compute profile planner (CPU / NVIDIA RTX 20/30/40/50 Series)."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def _total_ram_gb() -> float:
    if sys.platform == "win32":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
    return 16.0


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", ver or "")]
    return tuple(nums[:3]) if nums else (0, 0)


def _query_nvidia_smi() -> list[dict[str, Any]]:
    """Query NVIDIA GPUs via nvidia-smi (present whenever NVIDIA display driver is installed)."""
    candidates = ["nvidia-smi"]
    if sys.platform == "win32":
        sys_root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        candidates.extend(
            [
                str(sys_root / "System32" / "nvidia-smi.exe"),
                str(prog_files / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"),
            ]
        )

    for exe in candidates:
        try:
            r = subprocess.run(
                [
                    exe,
                    "--query-gpu=name,memory.total,driver_version,compute_cap",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=_no_window_flag(),
            )
            if r.returncode != 0 or not r.stdout.strip():
                continue
            gpus: list[dict[str, Any]] = []
            for raw in r.stdout.strip().splitlines():
                parts = [p.strip() for p in raw.split(",")]
                if len(parts) < 3:
                    continue
                name = parts[0]
                try:
                    vram_mb = float(parts[1])
                except ValueError:
                    vram_mb = 0.0
                driver = parts[2]
                cc = parts[3] if len(parts) >= 4 else ""
                gpus.append(
                    {
                        "name": name,
                        "vram_mb": vram_mb,
                        "vram_gb": round(vram_mb / 1024.0, 1),
                        "driver_version": driver,
                        "compute_cap": cc,
                    }
                )
            if gpus:
                return gpus
        except Exception:
            continue
    return []


def build_hardware_profile(
    gpus: list[dict[str, Any]] | None = None,
    device_pref: str = "auto",
    cpu_count: int | None = None,
    ram_gb: float | None = None,
) -> dict[str, Any]:
    """Build deterministic compute profile for PyTorch, Whisper (CTranslate2), and TTS engines.

    Handles:
      - RTX 50-series (Blackwell, sm_120): forces PyTorch cu128, bfloat16, Whisper CUDA float16
        (avoids Blackwell INT8 CUBLAS_STATUS_NOT_SUPPORTED bug).
      - RTX 40-series (Ada, sm_89): selects cu128 (driver>=570) or cu124 (driver>=551) or cu121,
        bfloat16, Whisper CUDA float16 (or int8_float16 when VRAM<=6GB).
      - RTX 30/20/GTX 16: selects compatible cu128/cu124/cu121, float16, Whisper CUDA float16/int8_float16.
      - No NVIDIA GPU (or forced CPU): selects lightweight PyTorch CPU wheel (~180MB), float32,
        Whisper CPU int8.
    """
    if gpus is None:
        gpus = _query_nvidia_smi()
    cores = cpu_count if cpu_count is not None else (os.cpu_count() or 4)
    total_ram = ram_gb if ram_gb is not None else _total_ram_gb()
    pref = (device_pref or "auto").strip().lower()
    if pref not in ("auto", "cuda", "cpu"):
        pref = "auto"

    best_gpu: dict[str, Any] | None = None
    if gpus:
        best_gpu = max(gpus, key=lambda g: float(g.get("vram_mb") or 0.0))

    has_nvidia = best_gpu is not None
    use_cuda = has_nvidia and pref != "cpu"

    if not use_cuda:
        reason = "用户手动选择了仅 CPU 模式" if (has_nvidia and pref == "cpu") else "未检测到 NVIDIA 独立显卡，自动启用 CPU 模式"
        return {
            "has_nvidia": has_nvidia,
            "use_cuda": False,
            "device_pref": pref,
            "effective_device": "cpu",
            "gpu_name": best_gpu["name"] if best_gpu else "",
            "vram_gb": best_gpu["vram_gb"] if best_gpu else 0.0,
            "driver_version": best_gpu["driver_version"] if best_gpu else "",
            "compute_cap": best_gpu["compute_cap"] if best_gpu else "",
            "gpu_tier": "cpu",
            "gpu_arch_label": "无独立显卡 (CPU 模式)" if not has_nvidia else f"{best_gpu['name']}（已强制 CPU）",
            "torch_tag": "cpu",
            "torch_index_url": "https://download.pytorch.org/whl/cpu",
            "torch_dtype": "float32",
            "whisper_device": "cpu",
            "whisper_compute_type": "int8",
            "needs_whisper_cuda_libs": False,
            "driver_warning": "",
            "cpu_cores": cores,
            "ram_gb": total_ram,
            "summary": f"CPU 模式 · {cores} 线程 / {total_ram:.0f}GB 内存（部署将自动安装轻量 PyTorch CPU 版）",
            "reason": reason,
        }

    assert best_gpu is not None
    name = str(best_gpu.get("name") or "NVIDIA GPU")
    vram_gb = float(best_gpu.get("vram_gb") or 0.0)
    driver = str(best_gpu.get("driver_version") or "")
    cc_str = str(best_gpu.get("compute_cap") or "")
    drv_ver = _parse_version_tuple(driver)
    cc_ver = _parse_version_tuple(cc_str)

    # Identify GPU architecture tier (RTX 50 Blackwell sm_120 vs RTX 40 Ada sm_89 vs older CUDA)
    is_rtx50 = (cc_ver >= (12, 0)) or bool(re.search(r"RTX\s*50\d\d|B[12]00|Blackwell", name, re.I))
    is_rtx40 = (not is_rtx50) and ((cc_ver >= (8, 9)) or bool(re.search(r"RTX\s*40\d\d|L40|Ada", name, re.I)))
    is_rtx30 = (not is_rtx50 and not is_rtx40) and ((cc_ver >= (8, 0)) or bool(re.search(r"RTX\s*30\d\d|A100|A10", name, re.I)))

    driver_warning = ""
    if is_rtx50:
        gpu_tier = "rtx50"
        arch_label = f"{name} · {vram_gb:.0f}GB (RTX 50 Blackwell sm_120)"
        # Blackwell sm_120 REQUIRES PyTorch cu128+
        torch_tag = "cu128"
        torch_index_url = "https://download.pytorch.org/whl/cu128"
        torch_dtype = "bfloat16"
        # Critical: Blackwell sm_120 crashes with CUBLAS_STATUS_NOT_SUPPORTED on CTranslate2 INT8; always use float16!
        whisper_compute = "float16"
        if drv_ver and drv_ver < (570, 0):
            driver_warning = f"检测到 RTX 50 系显卡当前驱动为 {driver}，建议升级 NVIDIA 驱动至 570+ 以获得完整 CUDA 12.8 支持。"
    elif is_rtx40:
        gpu_tier = "rtx40"
        arch_label = f"{name} · {vram_gb:.0f}GB (RTX 40 Ada sm_89)"
        if not drv_ver or drv_ver >= (570, 0):
            torch_tag = "cu128"
            torch_index_url = "https://download.pytorch.org/whl/cu128"
        elif drv_ver >= (551, 0):
            torch_tag = "cu124"
            torch_index_url = "https://download.pytorch.org/whl/cu124"
        else:
            torch_tag = "cu121"
            torch_index_url = "https://download.pytorch.org/whl/cu121"
            driver_warning = f"当前驱动 {driver} 较旧，已降级匹配 CUDA 12.1；建议升级驱动至 570+ 获得更快加速。"
        torch_dtype = "bfloat16"
        whisper_compute = "float16" if vram_gb >= 6.5 else "int8_float16"
    else:
        gpu_tier = "rtx30" if is_rtx30 else "cuda_legacy"
        arch_label = f"{name} · {vram_gb:.0f}GB (CUDA sm_{cc_str.replace('.', '') or 'xx'})"
        if not drv_ver or drv_ver >= (570, 0):
            torch_tag = "cu128"
            torch_index_url = "https://download.pytorch.org/whl/cu128"
        elif drv_ver >= (551, 0):
            torch_tag = "cu124"
            torch_index_url = "https://download.pytorch.org/whl/cu124"
        else:
            torch_tag = "cu121"
            torch_index_url = "https://download.pytorch.org/whl/cu121"
        torch_dtype = "bfloat16" if cc_ver >= (8, 0) else "float16"
        whisper_compute = "float16" if vram_gb >= 6.5 else "int8_float16"

    return {
        "has_nvidia": True,
        "use_cuda": True,
        "device_pref": pref,
        "effective_device": "cuda",
        "gpu_name": name,
        "vram_gb": vram_gb,
        "driver_version": driver,
        "compute_cap": cc_str,
        "gpu_tier": gpu_tier,
        "gpu_arch_label": arch_label,
        "torch_tag": torch_tag,
        "torch_index_url": torch_index_url,
        "torch_dtype": torch_dtype,
        "whisper_device": "cuda",
        "whisper_compute_type": whisper_compute,
        "needs_whisper_cuda_libs": True,
        "driver_warning": driver_warning,
        "cpu_cores": cores,
        "ram_gb": total_ram,
        "summary": f"GPU 加速 · {arch_label} · 自动匹配 PyTorch {torch_tag.upper()} / Whisper {whisper_compute.upper()}",
        "reason": f"检测到 {name} ({vram_gb:.0f}GB, 驱动 {driver or '未知'})",
    }


def detect_hardware(device_pref: str = "auto") -> dict[str, Any]:
    return build_hardware_profile(gpus=None, device_pref=device_pref)


def model_hardware_advice(min_vram_gb: float, cpu_friendly: bool, hw: dict[str, Any]) -> dict[str, str]:
    """Return a user-facing compatibility badge & advice for a model on current hardware."""
    if hw.get("use_cuda"):
        vram = float(hw.get("vram_gb") or 0.0)
        tier = hw.get("gpu_tier", "")
        if vram >= min_vram_gb:
            tag = "RTX 50/40 满血加速" if tier in ("rtx50", "rtx40") else "GPU 高速运行"
            return {"level": "ok", "badge": tag, "note": f"当前显存 {vram:.0f}GB（需 ≥ {min_vram_gb:.0f}GB），自动启用 {hw['torch_tag'].upper()} 加速"}
        return {
            "level": "warn",
            "badge": f"显存偏紧 (建议 {min_vram_gb:.0f}GB+)",
            "note": f"当前显存 {vram:.0f}GB 略低于推荐值 {min_vram_gb:.0f}GB，将自动启用半精度与分段低显存推理",
        }
    if cpu_friendly:
        return {"level": "ok", "badge": "无显卡 CPU 可流畅运行", "note": "已自动适配 CPU 模式，无需独立显卡"}
    return {
        "level": "warn",
        "badge": "无显卡 CPU 较慢 (可用)",
        "note": f"当前为纯 CPU 模式（推荐 {min_vram_gb:.0f}GB+ 独立显卡如 RTX 40/50 系以秒级生成）；无显卡也可自动部署运行，但单句耗时较长",
    }
