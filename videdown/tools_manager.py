"""One-click portable installer & detector for core external tools (FFmpeg/FFprobe, Deno JS runtime, uv).

All portable binaries are installed into %APPDATA%\\TikTokDown\\tools\\ (no admin rights required,
survives app upgrades, and activates immediately without restarting).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

from .options import (
    clear_js_runtime_cache,
    find_ffmpeg,
    find_js_runtime,
    managed_deno_exe,
    managed_ffmpeg_exe,
    managed_tools_dir,
)
from .runtime_manager import (
    DeployCancelled,
    download_file_resumable,
    ensure_uv_binary,
    uv_exe_path,
)
from .storage import Settings

FFMPEG_OFFICIAL_URL = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip"
FFMPEG_GYAN_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
DENO_OFFICIAL_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
GH_MIRROR_PREFIX = "https://gh-proxy.com/"

TOOLS_META: list[dict[str, Any]] = [
    {
        "id": "ffmpeg",
        "name": "FFmpeg 音视频引擎",
        "level": "required",
        "level_label": "核心必需",
        "size_mb": 88,
        "desc": "用于音视频合并、格式转换与几乎全部剪辑/AI 功能（便携安装，免配置、无需管理员权限）",
        "features": "YouTube 1080P/4K 合并 · 手机格式转换 (MP4/MOV/HEVC/3GP) · 提取 MP3/FLAC · AI 字幕识别与烧录 · 镜像与改哈希 · 字幕编辑导出 · 声音克隆 · 数字人",
    },
    {
        "id": "deno",
        "name": "Deno JS 运行时",
        "level": "recommended",
        "level_label": "YouTube 推荐",
        "size_mb": 42,
        "desc": "yt-dlp 官方首选 JavaScript 求解器（若电脑已安装 Node.js 或 Deno 则无需重复下载）",
        "features": "YouTube 4K/2K/1080P 高清流解析 · 避免 YouTube 报「格式不可用」或仅返回低清/纯音频",
    },
    {
        "id": "uv",
        "name": "uv AI 隔离环境管理器",
        "level": "optional",
        "level_label": "按需安装",
        "size_mb": 15,
        "desc": "用于自动创建独立 Python 虚拟环境（无需电脑安装 Python/Git/Conda）；部署大型 AI 模型时也会自动安装",
        "features": "GPT-SoVITS V2~V5 · IndexTTS 1.0~2.5 · Qwen3-TTS · EchoMimic / LatentSync / LivePortrait / Hallo / InfiniteTalk 数字人",
    },
]


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _read_version_line(exe_path: str, arg: str = "-version") -> str:
    if not exe_path or not os.path.isfile(exe_path):
        return ""
    try:
        r = subprocess.run(
            [exe_path, arg],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_no_window(),
        )
        out = (r.stdout or r.stderr or "").strip().splitlines()
        if not out:
            return ""
        first = out[0].strip()
        m = re.search(r"(\d+\.\d+(?:\.\d+)?(?:-\S+)?)", first)
        return m.group(1) if m else first[:32]
    except Exception:
        return ""


def _dir_size_mb(p: Path) -> float:
    if not p.exists():
        return 0.0
    total = 0
    for f in p.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def get_tools_status(settings: Settings | None = None) -> dict[str, Any]:
    """Return full status summary for FFmpeg, JS runtime (Deno/Node/Bun), and uv."""
    ff_path = find_ffmpeg(settings)
    ff_managed = bool(ff_path and Path(ff_path).resolve() == managed_ffmpeg_exe().resolve()) if managed_ffmpeg_exe().is_file() and ff_path else False
    ff_ok = bool(ff_path and os.path.isfile(ff_path))
    ff_ver = _read_version_line(ff_path, "-version") if ff_ok else ""
    ff_probe_ok = False
    if ff_ok:
        p_cand = Path(ff_path).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        ff_probe_ok = p_cand.is_file() or bool(shutil.which("ffprobe"))

    js = find_js_runtime()
    js_ok = bool(js.get("ok"))
    js_ver = _read_version_line(js.get("path", ""), "--version") if js_ok else ""

    uv_p = uv_exe_path()
    uv_sys = "" if uv_p.is_file() else (shutil.which("uv") or "")
    uv_ok = uv_p.is_file() or bool(uv_sys)
    uv_path = str(uv_p) if uv_p.is_file() else uv_sys
    uv_ver = _read_version_line(uv_path, "--version") if uv_ok else ""

    items = [
        {
            **TOOLS_META[0],
            "ready": ff_ok,
            "managed": ff_managed,
            "path": ff_path,
            "version": ff_ver,
            "has_ffprobe": ff_probe_ok,
            "source_label": "内置便携版" if ff_managed else ("已检测 (系统)" if ff_ok else "未安装"),
            "installed_mb": _dir_size_mb(managed_tools_dir() / "ffmpeg") if ff_managed else 0.0,
        },
        {
            **TOOLS_META[1],
            "ready": js_ok,
            "managed": bool(js.get("managed")),
            "path": js.get("path", ""),
            "version": js_ver,
            "runtime_name": js.get("label", ""),
            "source_label": js.get("label", "已检测") if js_ok else "未安装",
            "installed_mb": _dir_size_mb(managed_tools_dir() / "deno") if js.get("managed") else 0.0,
        },
        {
            **TOOLS_META[2],
            "ready": uv_ok,
            "managed": uv_p.is_file(),
            "path": uv_path,
            "version": uv_ver,
            "source_label": "内置便携版" if uv_p.is_file() else ("已检测 (系统)" if uv_ok else "未安装（按需）"),
            "installed_mb": round(uv_p.stat().st_size / (1024 * 1024), 1) if uv_p.is_file() else 0.0,
        },
    ]

    missing_required = [x["id"] for x in items if x["level"] == "required" and not x["ready"]]
    missing_recommended = [x["id"] for x in items if x["level"] == "recommended" and not x["ready"]]

    return {
        "tools_dir": str(managed_tools_dir()),
        "ffmpeg_ok": ff_ok,
        "ffmpeg_path": ff_path,
        "js_runtime_ok": js_ok,
        "js_runtime_label": js.get("label", ""),
        "uv_ok": uv_ok,
        "missing_required": missing_required,
        "missing_recommended": missing_recommended,
        "missing_core": missing_required + missing_recommended,
        "all_core_ok": not missing_required and not missing_recommended,
        "items": items,
    }


def _emit(
    cb: Callable[[dict[str, Any]], None] | None,
    *,
    job_id: str,
    tool_id: str,
    percent: float,
    stages: list[str],
    stage_index: int,
    message: str,
    downloaded_mb: float = 0.0,
    total_mb: float = 0.0,
    speed_mbps: float = 0.0,
    detail_log: str = "",
) -> None:
    if not cb:
        return
    cb({
        "job_id": job_id,
        "tool_id": tool_id,
        "percent": int(max(0, min(100, round(percent)))),
        "stages": stages,
        "stage_index": stage_index,
        "message": message,
        "downloaded_mb": round(downloaded_mb, 1),
        "total_mb": round(total_mb, 1),
        "speed_mbps": round(speed_mbps, 2),
        "detail_log": detail_log,
    })


def _extract_binaries_from_zip(
    zip_path: Path,
    wanted_names: set[str],
    dest_dir: Path,
    *,
    include_bin_dlls: bool = False,
) -> dict[str, Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: dict[str, Path] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = [p.lower() for p in Path(info.filename).parts]
            base = parts[-1] if parts else ""
            want_it = base in wanted_names or (include_bin_dlls and base.endswith(".dll") and "bin" in parts)
            if want_it and base not in extracted:
                target = dest_dir / Path(info.filename).name
                tmp = target.with_suffix(target.suffix + ".tmp")
                with zf.open(info, "r") as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                tmp.replace(target)
                extracted[base] = target
    return extracted


def _pick_github_urls(official_url: str, mirror_pref: str, extra_fallback: str = "") -> tuple[str, str]:
    pref = (mirror_pref or "auto").strip().lower()
    if pref == "hf_mirror":
        return f"{GH_MIRROR_PREFIX}{official_url}", official_url
    if pref == "official":
        return official_url, extra_fallback or ""
    # auto: try official first, fail over to mirror / secondary CDN
    return official_url, extra_fallback or f"{GH_MIRROR_PREFIX}{official_url}"


def _install_ffmpeg(
    *,
    proxy: str,
    mirror_pref: str,
    job_id: str,
    cancel_ev: threading.Event | None,
    progress_cb: Callable[[dict[str, Any]], None] | None,
) -> dict[str, Any]:
    stages = ["连接下载源", "下载 FFmpeg 便携包", "解压 ffmpeg.exe / ffprobe.exe", "校验引擎可用性"]
    _emit(progress_cb, job_id=job_id, tool_id="ffmpeg", percent=3, stages=stages, stage_index=0, message="正在准备下载 FFmpeg（含 FFprobe）...")

    cache_dir = managed_tools_dir() / "_downloads"
    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_dest = cache_dir / "ffmpeg-win64.zip"
    dest_dir = managed_tools_dir() / "ffmpeg"

    primary, fallback = _pick_github_urls(FFMPEG_OFFICIAL_URL, mirror_pref)
    url_pairs = [(primary, fallback), (FFMPEG_GYAN_URL, "")]

    last_err = ""
    downloaded = False
    for u1, u2 in url_pairs:
        try:
            def on_chunk(done: int, total: int, spd: float) -> None:
                d_mb = done / (1024 * 1024)
                t_mb = total / (1024 * 1024) if total > 0 else 95.0
                pct = 6 + (min(1.0, done / total) * 74 if total > 0 else min(70.0, d_mb * 0.7))
                _emit(
                    progress_cb,
                    job_id=job_id,
                    tool_id="ffmpeg",
                    percent=pct,
                    stages=stages,
                    stage_index=1,
                    message=f"正在下载 FFmpeg... {d_mb:.1f} MB",
                    downloaded_mb=d_mb,
                    total_mb=t_mb,
                    speed_mbps=spd / (1024 * 1024),
                )

            _emit(progress_cb, job_id=job_id, tool_id="ffmpeg", percent=6, stages=stages, stage_index=1, message="正在下载 FFmpeg 便携包...", detail_log=f"源：{u1}")
            download_file_resumable(u1, zip_dest, proxy=proxy, cancel_ev=cancel_ev, chunk_cb=on_chunk, max_retries=4, fallback_url=u2)
            downloaded = True
            break
        except DeployCancelled:
            return {"ok": False, "cancelled": True, "error": "用户已取消安装"}
        except Exception as e:
            last_err = str(e)
            # Clear potentially incompatible partial file when switching between distinct zip archives
            part = zip_dest.with_suffix(".zip.part")
            if part.exists() and u1 != u2:
                try:
                    part.unlink()
                except OSError:
                    pass

    if not downloaded:
        return {"ok": False, "error": f"FFmpeg 下载失败：{last_err}。请检查网络或代理设置，或在「设置 → 下载源」切换国内镜像后重试。"}

    _emit(progress_cb, job_id=job_id, tool_id="ffmpeg", percent=84, stages=stages, stage_index=2, message="正在解压 ffmpeg.exe 与 ffprobe.exe...", detail_log="开始解压压缩包")
    try:
        found = _extract_binaries_from_zip(zip_dest, {"ffmpeg.exe", "ffprobe.exe"}, dest_dir, include_bin_dlls=True)
    except Exception as e:
        try:
            zip_dest.unlink()
        except OSError:
            pass
        return {"ok": False, "error": f"FFmpeg 解压失败（安装包可能损坏，请重试）：{e}"}

    if "ffmpeg.exe" not in found:
        return {"ok": False, "error": "压缩包中未找到 ffmpeg.exe"}

    _emit(progress_cb, job_id=job_id, tool_id="ffmpeg", percent=94, stages=stages, stage_index=3, message="正在验证 FFmpeg 运行状态...")
    ver = _read_version_line(str(found["ffmpeg.exe"]), "-version")
    try:
        zip_dest.unlink()
    except OSError:
        pass
    if not ver:
        return {"ok": False, "error": "已解压 ffmpeg.exe 但无法运行，请检查杀毒软件拦截情况"}

    _emit(progress_cb, job_id=job_id, tool_id="ffmpeg", percent=100, stages=stages, stage_index=3, message=f"FFmpeg ({ver}) 安装完成，无需重启立即生效！", detail_log=f"安装路径：{found['ffmpeg.exe']}")
    return {"ok": True, "tool_id": "ffmpeg", "path": str(found["ffmpeg.exe"]), "version": ver}


def _install_deno(
    *,
    proxy: str,
    mirror_pref: str,
    job_id: str,
    cancel_ev: threading.Event | None,
    progress_cb: Callable[[dict[str, Any]], None] | None,
) -> dict[str, Any]:
    stages = ["连接下载源", "下载 Deno 便携包", "解压 deno.exe", "校验运行状态"]
    _emit(progress_cb, job_id=job_id, tool_id="deno", percent=4, stages=stages, stage_index=0, message="正在准备下载 Deno JS 运行时...")

    cache_dir = managed_tools_dir() / "_downloads"
    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_dest = cache_dir / "deno-win64.zip"
    dest_dir = managed_tools_dir() / "deno"

    primary, fallback = _pick_github_urls(DENO_OFFICIAL_URL, mirror_pref)
    try:
        def on_chunk(done: int, total: int, spd: float) -> None:
            d_mb = done / (1024 * 1024)
            t_mb = total / (1024 * 1024) if total > 0 else 42.0
            pct = 8 + (min(1.0, done / total) * 74 if total > 0 else min(70.0, d_mb * 1.5))
            _emit(
                progress_cb,
                job_id=job_id,
                tool_id="deno",
                percent=pct,
                stages=stages,
                stage_index=1,
                message=f"正在下载 Deno... {d_mb:.1f} MB",
                downloaded_mb=d_mb,
                total_mb=t_mb,
                speed_mbps=spd / (1024 * 1024),
            )

        _emit(progress_cb, job_id=job_id, tool_id="deno", percent=8, stages=stages, stage_index=1, message="正在下载 Deno 便携包...", detail_log=f"源：{primary}")
        download_file_resumable(primary, zip_dest, proxy=proxy, cancel_ev=cancel_ev, chunk_cb=on_chunk, max_retries=4, fallback_url=fallback)
    except DeployCancelled:
        return {"ok": False, "cancelled": True, "error": "用户已取消安装"}
    except Exception as e:
        return {"ok": False, "error": f"Deno 下载失败：{e}"}

    _emit(progress_cb, job_id=job_id, tool_id="deno", percent=85, stages=stages, stage_index=2, message="正在解压 deno.exe...")
    try:
        found = _extract_binaries_from_zip(zip_dest, {"deno.exe"}, dest_dir)
    except Exception as e:
        try:
            zip_dest.unlink()
        except OSError:
            pass
        return {"ok": False, "error": f"Deno 解压失败：{e}"}

    if "deno.exe" not in found:
        return {"ok": False, "error": "压缩包中未找到 deno.exe"}

    clear_js_runtime_cache()
    ver = _read_version_line(str(found["deno.exe"]), "--version")
    try:
        zip_dest.unlink()
    except OSError:
        pass
    if not ver:
        return {"ok": False, "error": "已解压 deno.exe 但无法运行"}

    _emit(progress_cb, job_id=job_id, tool_id="deno", percent=100, stages=stages, stage_index=3, message=f"Deno ({ver}) 安装完成，YouTube 高清解析已就绪！", detail_log=f"安装路径：{found['deno.exe']}")
    return {"ok": True, "tool_id": "deno", "path": str(found["deno.exe"]), "version": ver}


def _install_uv(
    *,
    proxy: str,
    job_id: str,
    cancel_ev: threading.Event | None,
    progress_cb: Callable[[dict[str, Any]], None] | None,
) -> dict[str, Any]:
    stages = ["下载便携式 uv.exe", "校验运行状态"]
    _emit(progress_cb, job_id=job_id, tool_id="uv", percent=10, stages=stages, stage_index=0, message="正在下载便携式 uv AI 环境管理器...")
    try:
        path = ensure_uv_binary(proxy=proxy, cancel_ev=cancel_ev)
        ver = _read_version_line(str(path), "--version")
        _emit(progress_cb, job_id=job_id, tool_id="uv", percent=100, stages=stages, stage_index=1, message=f"uv ({ver}) 安装完成！", detail_log=f"安装路径：{path}")
        return {"ok": True, "tool_id": "uv", "path": str(path), "version": ver}
    except DeployCancelled:
        return {"ok": False, "cancelled": True, "error": "用户已取消安装"}
    except Exception as e:
        return {"ok": False, "error": f"uv 安装失败：{e}"}


def install_tool(
    tool_id: str,
    *,
    settings: Settings | None = None,
    proxy: str = "",
    mirror_pref: str = "auto",
    job_id: str = "",
    cancel_ev: threading.Event | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    tid = (tool_id or "").strip().lower()
    if tid == "ffmpeg":
        return _install_ffmpeg(proxy=proxy, mirror_pref=mirror_pref, job_id=job_id, cancel_ev=cancel_ev, progress_cb=progress_cb)
    if tid == "deno":
        return _install_deno(proxy=proxy, mirror_pref=mirror_pref, job_id=job_id, cancel_ev=cancel_ev, progress_cb=progress_cb)
    if tid == "uv":
        return _install_uv(proxy=proxy, job_id=job_id, cancel_ev=cancel_ev, progress_cb=progress_cb)
    if tid == "all_missing":
        status = get_tools_status(settings)
        targets = list(status["missing_core"])
        if not targets:
            return {"ok": True, "tool_id": "all_missing", "installed": [], "message": "核心运行组件均已就绪"}
        installed: list[str] = []
        n = len(targets)
        for idx, sub_id in enumerate(targets):
            if cancel_ev is not None and cancel_ev.is_set():
                return {"ok": False, "cancelled": True, "error": "用户已取消安装"}

            def wrap_cb(ev: dict[str, Any], _idx: int = idx, _n: int = n, _sid: str = sub_id) -> None:
                if not progress_cb:
                    return
                sub_pct = float(ev.get("percent") or 0)
                overall = (_idx * 100.0 + sub_pct) / _n
                progress_cb({
                    **ev,
                    "tool_id": "all_missing",
                    "percent": int(round(overall)),
                    "message": f"[{_idx + 1}/{_n}] {ev.get('message', '')}",
                })

            res = install_tool(sub_id, settings=settings, proxy=proxy, mirror_pref=mirror_pref, job_id=job_id, cancel_ev=cancel_ev, progress_cb=wrap_cb)
            if not res.get("ok"):
                return res
            installed.append(sub_id)
        return {"ok": True, "tool_id": "all_missing", "installed": installed}
    return {"ok": False, "error": f"未知工具：{tool_id}"}


def uninstall_tool(tool_id: str) -> dict[str, Any]:
    tid = (tool_id or "").strip().lower()
    if tid == "ffmpeg":
        d = managed_tools_dir() / "ffmpeg"
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        return {"ok": True, "tool_id": "ffmpeg"}
    if tid == "deno":
        d = managed_tools_dir() / "deno"
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        clear_js_runtime_cache()
        return {"ok": True, "tool_id": "deno"}
    if tid == "uv":
        p = uv_exe_path()
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
        return {"ok": True, "tool_id": "uv"}
    return {"ok": False, "error": f"不支持卸载：{tool_id}"}
