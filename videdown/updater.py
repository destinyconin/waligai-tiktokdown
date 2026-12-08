"""Runtime yt-dlp auto-update checker and pure-Python wheel updater (works in frozen .exe)."""
from __future__ import annotations

import hashlib
import importlib.abc
import importlib.machinery
import json
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from .storage import app_data_dir

PYPI_YTDLP_URL = "https://pypi.org/pypi/yt-dlp/json"
PYPI_EJS_URL = "https://pypi.org/pypi/yt-dlp-ejs/json"
UA = "TikTokDown/1.0.0 (+https://github.com/destinyconin/waligai-tiktokdown)"


def override_dir() -> Path:
    return app_data_dir() / "yt_dlp_override"


class _OverrideMetaPathFinder(importlib.abc.MetaPathFinder):
    """Prioritize dynamically updated yt_dlp / yt_dlp_ejs over PyInstaller's frozen copies."""

    TARGETS = ("yt_dlp", "yt_dlp_ejs")

    def __init__(self, root: Path):
        self._root = str(root)

    def find_spec(self, fullname: str, path=None, target=None):
        top = fullname.split(".", 1)[0]
        if top not in self.TARGETS:
            return None
        search_path = path if path is not None else [self._root]
        return importlib.machinery.PathFinder.find_spec(fullname, search_path, target)


def install_ytdlp_override() -> bool:
    """Call BEFORE importing yt_dlp so updated wheels in AppData take precedence."""
    d = override_dir()
    if not (d / "yt_dlp" / "__init__.py").is_file():
        return False
    s = str(d)
    if s not in sys.path:
        sys.path.insert(0, s)
    if not any(isinstance(f, _OverrideMetaPathFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _OverrideMetaPathFinder(d))
    return True


def parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = []
    for part in str(ver or "").strip().split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if digits:
            nums.append(int(digits))
    return tuple(nums) or (0,)


def _build_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    handlers = []
    if proxy and proxy.strip():
        p = proxy.strip()
        handlers.append(urllib.request.ProxyHandler({"http": p, "https": p}))
    return urllib.request.build_opener(*handlers)


def _fetch_pypi_wheel(url: str, opener: urllib.request.OpenerDirector) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with opener.open(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    version = str(data.get("info", {}).get("version") or "")
    wheel_url = ""
    wheel_sha256 = ""
    wheel_size = 0
    for item in data.get("urls") or []:
        if item.get("packagetype") == "bdist_wheel" and str(item.get("filename", "")).endswith(".whl"):
            wheel_url = item.get("url") or ""
            wheel_sha256 = (item.get("digests") or {}).get("sha256") or ""
            wheel_size = int(item.get("size") or 0)
            break
    return {
        "version": version,
        "wheel_url": wheel_url,
        "wheel_sha256": wheel_sha256,
        "wheel_size": wheel_size,
    }


def check_ytdlp_update(proxy: str = "") -> dict[str, Any]:
    import yt_dlp

    current = str(getattr(yt_dlp.version, "__version__", "0.0.0"))
    opener = _build_opener(proxy)
    try:
        latest_info = _fetch_pypi_wheel(PYPI_YTDLP_URL, opener)
    except Exception as e:
        return {
            "ok": False,
            "current_version": current,
            "latest_version": "",
            "has_update": False,
            "error": f"检查更新失败：{e}",
        }

    latest = latest_info["version"]
    has_update = parse_version_tuple(latest) > parse_version_tuple(current)

    # Also inspect yt-dlp-ejs optionally
    ejs_info: dict[str, Any] = {}
    try:
        ejs_info = _fetch_pypi_wheel(PYPI_EJS_URL, opener)
    except Exception:
        ejs_info = {}

    return {
        "ok": True,
        "current_version": current,
        "latest_version": latest,
        "has_update": has_update,
        "wheel_url": latest_info["wheel_url"],
        "wheel_sha256": latest_info["wheel_sha256"],
        "wheel_size": latest_info["wheel_size"],
        "ejs_wheel_url": ejs_info.get("wheel_url", ""),
        "ejs_sha256": ejs_info.get("wheel_sha256", ""),
        "override_active": (override_dir() / "yt_dlp" / "__init__.py").is_file(),
    }


def _download_file(
    url: str,
    dest: Path,
    opener: urllib.request.OpenerDirector,
    expected_sha256: str = "",
    on_progress: Callable[[int, str], None] | None = None,
    pct_start: int = 5,
    pct_end: int = 80,
) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    h = hashlib.sha256()
    with opener.open(req, timeout=30) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with dest.open("wb") as fp:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fp.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if on_progress and total > 0:
                    pct = pct_start + int((done / total) * (pct_end - pct_start))
                    on_progress(pct, f"正在下载 yt-dlp 最新包 ({done / 1048576:.1f}/{total / 1048576:.1f} MB)...")
    if expected_sha256 and h.hexdigest().lower() != expected_sha256.lower():
        raise ValueError("下载包 SHA256 校验失败，已中止安装")


def install_ytdlp_update(
    proxy: str = "",
    force: bool = False,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    if on_progress:
        on_progress(5, "正在检查 yt-dlp 最新版本...")
    info = check_ytdlp_update(proxy=proxy)
    if not info.get("ok"):
        return info
    if not info.get("has_update") and not force:
        return {
            "ok": True,
            "updated": False,
            "current_version": info["current_version"],
            "latest_version": info["latest_version"],
            "message": f"当前 yt-dlp ({info['current_version']}) 已是最新版本",
        }
    if not info.get("wheel_url"):
        return {"ok": False, "error": "未找到可下载的 yt-dlp 安装包"}

    opener = _build_opener(proxy)
    work = app_data_dir() / "_update_tmp"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    stage = app_data_dir() / "yt_dlp_override_stage"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)

    try:
        whl_path = work / "yt_dlp.whl"
        _download_file(
            info["wheel_url"],
            whl_path,
            opener,
            expected_sha256=info.get("wheel_sha256", ""),
            on_progress=on_progress,
            pct_start=10,
            pct_end=75,
        )
        if on_progress:
            on_progress(80, "正在解压并校验 yt-dlp 核心组件...")
        with zipfile.ZipFile(whl_path, "r") as zf:
            for member in zf.namelist():
                if member.startswith("yt_dlp/") and ".." not in member:
                    zf.extract(member, stage)

        # Also bundle latest yt-dlp-ejs alongside if available
        if info.get("ejs_wheel_url"):
            try:
                ejs_whl = work / "yt_dlp_ejs.whl"
                _download_file(
                    info["ejs_wheel_url"],
                    ejs_whl,
                    opener,
                    expected_sha256=info.get("ejs_sha256", ""),
                    on_progress=on_progress,
                    pct_start=82,
                    pct_end=92,
                )
                with zipfile.ZipFile(ejs_whl, "r") as zf:
                    for member in zf.namelist():
                        if member.startswith("yt_dlp_ejs/") and ".." not in member:
                            zf.extract(member, stage)
            except Exception:
                pass

        if not (stage / "yt_dlp" / "version.py").is_file():
            raise RuntimeError("解压后的 yt-dlp 文件不完整")

        if on_progress:
            on_progress(95, "正在写入新版本引擎...")

        dest = override_dir()
        backup = app_data_dir() / "yt_dlp_override_old"
        shutil.rmtree(backup, ignore_errors=True)
        if dest.exists():
            dest.rename(backup)
        stage.rename(dest)
        shutil.rmtree(backup, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)

        if on_progress:
            on_progress(100, f"yt-dlp 已更新至 {info['latest_version']}，重启程序生效")

        return {
            "ok": True,
            "updated": True,
            "current_version": info["current_version"],
            "latest_version": info["latest_version"],
            "restart_required": True,
            "message": f"yt-dlp 已成功更新至 {info['latest_version']}，重启应用后生效",
        }
    except Exception as e:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)
        return {"ok": False, "error": f"更新 yt-dlp 失败：{e}"}
