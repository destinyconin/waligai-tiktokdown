"""Zero-touch AI Runtime Manager: portable uv bootstrap, isolated venvs (CPU / RTX 40 / RTX 50 cu128),
resumable HuggingFace/GitHub downloads with byte progress, CUDA DLL provisioning for Whisper, and persistent
per-engine JSON-Lines worker processes."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from .hardware import detect_hardware
from .storage import app_data_dir

UA = "TikTokDown/1.1.0 (Windows NT 10.0; Win64; x64)"
UV_WIN_URL = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
G2PW_ZIP_URL = "https://www.modelscope.cn/models/kamiorinn/g2pw/resolve/master/G2PWModel_1.1.zip"

GPT_SOVITS_ZIP_URL = "https://github.com/bilibili/GPT-SoVITS/archive/refs/heads/main.zip"
INDEXTTS_ZIP_URL = "https://github.com/index-tts/index-tts/archive/refs/heads/main.zip"

_CANCEL_EVENTS: dict[str, threading.Event] = {}
_ACTIVE_PROCS: dict[str, subprocess.Popen] = {}
_DEPLOY_LOCK = threading.Lock()


class DeployCancelled(RuntimeError):
    pass


def _no_window_flag() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def runtimes_root() -> Path:
    p = app_data_dir() / "ai_runtimes"
    p.mkdir(parents=True, exist_ok=True)
    return p


def workers_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "videdown" / "engine_workers"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent / "engine_workers"


def uv_exe_path() -> Path:
    return runtimes_root() / "bin" / "uv.exe"


def engine_env_dir(engine: str) -> Path:
    return runtimes_root() / "envs" / engine


def engine_python_exe(engine: str) -> Path:
    return engine_env_dir(engine) / "Scripts" / "python.exe"


def engine_repo_dir(engine: str) -> Path:
    return runtimes_root() / "repos" / engine


def engine_models_dir(engine: str) -> Path:
    p = runtimes_root() / "models" / engine
    p.mkdir(parents=True, exist_ok=True)
    return p


def whisper_cuda_libs_dir() -> Path:
    return runtimes_root() / "cuda_libs"


def _build_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    if proxy and proxy.strip():
        p = proxy.strip()
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": p, "https": p}))
    return urllib.request.build_opener()


def resolve_endpoints(mirror_pref: str = "auto", proxy: str = "") -> dict[str, str]:
    """Choose optimal HuggingFace + PyPI endpoints (auto-probes HuggingFace and falls back to HF-Mirror + Tsinghua)."""
    pref = (mirror_pref or "auto").strip().lower()
    if pref == "hf_mirror":
        return {
            "hf_endpoint": "https://hf-mirror.com",
            "hf_fallback": "https://huggingface.co",
            "pypi_index": "https://pypi.tuna.tsinghua.edu.cn/simple",
            "label": "国内高速镜像 (HF-Mirror + 清华源)",
        }
    if pref == "official":
        return {
            "hf_endpoint": "https://huggingface.co",
            "hf_fallback": "https://hf-mirror.com",
            "pypi_index": "",
            "label": "官方源 (HuggingFace + PyPI)",
        }

    # Auto probe: prefer HF-Mirror (fast LFS CDN in China, no xethub stall) if reachable, else HuggingFace official
    opener = _build_opener(proxy)
    try:
        req = urllib.request.Request(
            "https://hf-mirror.com/api/models/Systran/faster-whisper-tiny",
            headers={"User-Agent": UA},
            method="HEAD",
        )
        with opener.open(req, timeout=3.5) as r:
            if r.status < 400:
                return {
                    "hf_endpoint": "https://hf-mirror.com",
                    "hf_fallback": "https://huggingface.co",
                    "pypi_index": "https://pypi.tuna.tsinghua.edu.cn/simple",
                    "label": "自动优选 · 国内高速镜像 (HF-Mirror + 清华源，失败自动切换官方源)",
                }
    except Exception:
        pass
    return {
        "hf_endpoint": "https://huggingface.co",
        "hf_fallback": "https://hf-mirror.com",
        "pypi_index": "",
        "label": "自动优选 · HuggingFace 官方源",
    }


def _check_cancel(cancel_ev: threading.Event | None) -> None:
    if cancel_ev is not None and cancel_ev.is_set():
        raise DeployCancelled("用户已取消部署")


def download_file_resumable(
    url: str,
    dest: Path,
    proxy: str = "",
    cancel_ev: threading.Event | None = None,
    chunk_cb: Callable[[int, int, float], None] | None = None,
    max_retries: int = 6,
    fallback_url: str = "",
) -> Path:
    """Download a file with HTTP Range resume, retries, speed metering, CDN failover, and instant cancellation."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    opener = _build_opener(proxy)
    last_err: Exception | None = None

    for attempt in range(max_retries):
        _check_cancel(cancel_ev)
        # On failure/stall, alternate cleanly to fallback mirror while preserving Range resume on the same .part file!
        cur_url = fallback_url if (fallback_url and attempt >= 2 and attempt % 2 == 0) else url
        existing = part.stat().st_size if part.is_file() else 0
        headers = {"User-Agent": UA}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(cur_url, headers=headers)
        try:
            with opener.open(req, timeout=20) as resp:
                status = getattr(resp, "status", 200)
                if status == 200 and existing > 0:
                    existing = 0
                clen = int(resp.headers.get("Content-Length") or 0)
                total = (existing + clen) if (status == 206 and clen > 0) else (clen or existing)
                mode = "ab" if (status == 206 and existing > 0) else "wb"
                done = existing
                t_start = time.monotonic()
                bytes_this_run = 0
                last_emit = 0.0
                with open(part, mode) as f:
                    while True:
                        _check_cancel(cancel_ev)
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        bytes_this_run += len(chunk)
                        now = time.monotonic()
                        if chunk_cb and (now - last_emit >= 0.25 or (total and done >= total)):
                            last_emit = now
                            spd = bytes_this_run / max(0.05, now - t_start) / (1024 * 1024)
                            chunk_cb(done, total, spd)
                if total > 0 and done < total:
                    raise IOError(f"下载未完成 ({done}/{total} bytes)")
            part.replace(dest)
            return dest
        except DeployCancelled:
            raise
        except Exception as e:
            last_err = e
            time.sleep(min(3.0, 0.8 + attempt * 0.5))
    raise RuntimeError(f"下载失败 ({dest.name})：{last_err}")


def list_hf_repo_files(
    repo_id: str,
    hf_endpoint: str,
    proxy: str = "",
    allow_prefixes: list[str] | None = None,
    allow_files: list[str] | None = None,
    skip_patterns: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Query HuggingFace tree API and return filtered list of {path, size} files."""
    opener = _build_opener(proxy)
    base = hf_endpoint.rstrip("/")
    url = f"{base}/api/models/{repo_id}/tree/main?recursive=true"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with opener.open(req, timeout=30) as resp:
        items = json.loads(resp.read().decode("utf-8"))

    allow_f_set = set(allow_files or [])
    prefixes = tuple(allow_prefixes or [])
    skips = tuple(skip_patterns or (".gitattributes",))
    files: list[dict[str, Any]] = []

    for it in items:
        if it.get("type") != "file":
            continue
        rel = str(it.get("path") or "")
        if not rel or rel.endswith(skips):
            continue
        if allow_f_set or prefixes:
            if rel not in allow_f_set and not rel.startswith(prefixes):
                continue
        size = int(it.get("size") or (it.get("lfs") or {}).get("size") or 0)
        files.append({"path": rel, "size": size})
    return files


def download_hf_files(
    repo_id: str,
    local_dir: Path,
    hf_endpoint: str,
    proxy: str = "",
    allow_prefixes: list[str] | None = None,
    allow_files: list[str] | None = None,
    cancel_ev: threading.Event | None = None,
    progress_cb: Callable[[int, int, float, str], None] | None = None,
) -> Path:
    """Download filtered files from a HuggingFace repo directly into local_dir with exact total byte progress & CDN failover."""
    local_dir.mkdir(parents=True, exist_ok=True)
    base = hf_endpoint.rstrip("/")
    alt_base = "https://huggingface.co" if "hf-mirror" in base else "https://hf-mirror.com"
    try:
        files = list_hf_repo_files(repo_id, base, proxy, allow_prefixes=allow_prefixes, allow_files=allow_files)
    except Exception:
        base, alt_base = alt_base, base
        files = list_hf_repo_files(repo_id, base, proxy, allow_prefixes=allow_prefixes, allow_files=allow_files)
    if not files:
        raise RuntimeError(f"仓库 {repo_id} 未找到可下载的文件")

    total_bytes = sum(max(1, f["size"]) for f in files)
    completed_bytes = 0

    for idx, f in enumerate(files, 1):
        _check_cancel(cancel_ev)
        rel = f["path"]
        fsize = int(f["size"] or 0)
        dest = local_dir / Path(*rel.split("/"))
        if dest.is_file() and (fsize <= 0 or dest.stat().st_size == fsize):
            completed_bytes += max(1, fsize)
            if progress_cb:
                progress_cb(completed_bytes, total_bytes, 0.0, f"[{idx}/{len(files)}] 已缓存 {rel}")
            continue

        encoded = "/".join(urllib.parse.quote(seg, safe="") for seg in rel.split("/"))
        file_url = f"{base}/{repo_id}/resolve/main/{encoded}"
        fb_url = f"{alt_base}/{repo_id}/resolve/main/{encoded}"

        def _on_chunk(done: int, ftot: int, spd: float, _base_done=completed_bytes, _rel=rel, _i=idx, _n=len(files)) -> None:
            if progress_cb:
                progress_cb(_base_done + done, max(total_bytes, _base_done + ftot), spd, f"[{_i}/{_n}] {_rel}")

        download_file_resumable(
            file_url, dest, proxy=proxy, cancel_ev=cancel_ev, chunk_cb=_on_chunk, fallback_url=fb_url,
        )
        completed_bytes += max(1, fsize or (dest.stat().st_size if dest.is_file() else 1))

    if progress_cb:
        progress_cb(total_bytes, total_bytes, 0.0, "权重下载完成")
    return local_dir


def _run_cmd_streaming(
    cmd: list[str],
    env: dict[str, str],
    job_id: str,
    cancel_ev: threading.Event | None,
    log_cb: Callable[[str], None] | None = None,
    cwd: str | None = None,
) -> None:
    """Run a subprocess (uv venv / uv pip install) with live log streaming and cancellation."""
    _check_cancel(cancel_ev)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=cwd,
        creationflags=_no_window_flag(),
    )
    _ACTIVE_PROCS[job_id] = proc
    tail_lines: list[str] = []
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            if cancel_ev and cancel_ev.is_set():
                proc.terminate()
                raise DeployCancelled("用户已取消部署")
            ln = raw.strip()
            if ln:
                tail_lines.append(ln)
                if len(tail_lines) > 40:
                    tail_lines.pop(0)
                if log_cb:
                    log_cb(ln)
        rc = proc.wait()
        if cancel_ev and cancel_ev.is_set():
            raise DeployCancelled("用户已取消部署")
        if rc != 0:
            err_tail = "\n".join(tail_lines[-8:])
            raise RuntimeError(f"命令执行失败 (exit {rc})：\n{err_tail}")
    finally:
        _ACTIVE_PROCS.pop(job_id, None)
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


def ensure_uv_binary(
    proxy: str = "",
    cancel_ev: threading.Event | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> Path:
    """Ensure standalone portable uv.exe exists (zero Python/Git/Conda prerequisite)."""
    exe = uv_exe_path()
    if exe.is_file() and exe.stat().st_size > 1_000_000:
        return exe
    exe.parent.mkdir(parents=True, exist_ok=True)
    if log_cb:
        log_cb("正在下载便携式 Python 环境引擎 uv.exe (~15MB)...")
    zpath = exe.parent / "uv_win.zip"
    download_file_resumable(UV_WIN_URL, zpath, proxy=proxy, cancel_ev=cancel_ev)
    with zipfile.ZipFile(zpath, "r") as zf:
        for member in zf.namelist():
            if member.lower().endswith("uv.exe"):
                with zf.open(member) as src, open(exe, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                break
    try:
        zpath.unlink(missing_ok=True)
    except OSError:
        pass
    if not exe.is_file():
        raise RuntimeError("解压 uv.exe 失败")
    if log_cb:
        log_cb(f"便携式环境引擎 uv 已就绪：{exe}")
    return exe


def _uv_env(proxy: str = "", pypi_index: str = "") -> dict[str, str]:
    env = os.environ.copy()
    env["UV_PYTHON_INSTALL_DIR"] = str(runtimes_root() / "python")
    env["UV_CACHE_DIR"] = str(runtimes_root() / "uv_cache")
    env["UV_LINK_MODE"] = "copy"
    env["PYTHONUTF8"] = "1"
    if proxy and proxy.strip():
        env["HTTP_PROXY"] = proxy.strip()
        env["HTTPS_PROXY"] = proxy.strip()
    if pypi_index:
        env["UV_DEFAULT_INDEX"] = pypi_index
    return env


def _env_meta_path(engine: str) -> Path:
    return engine_env_dir(engine) / ".env_meta.json"


def is_engine_env_ready(engine: str, desired_torch_tag: str | None = None) -> bool:
    py = engine_python_exe(engine)
    meta_p = _env_meta_path(engine)
    if not py.is_file() or not meta_p.is_file():
        return False
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        if not meta.get("ready"):
            return False
        if desired_torch_tag and meta.get("torch_tag") != desired_torch_tag:
            return False
        return True
    except Exception:
        return False


def _download_and_extract_github_zip(
    zip_url: str,
    target_dir: Path,
    proxy: str = "",
    cancel_ev: threading.Event | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> Path:
    """Download a GitHub repo archive zip and unpack cleanly to target_dir (no git.exe required)."""
    marker = target_dir / ".repo_ready"
    if marker.is_file():
        return target_dir
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = target_dir.parent / f"{target_dir.name}_src.zip"
    if log_cb:
        log_cb(f"正在下载官方推理源码包：{zip_url}")
    download_file_resumable(zip_url, tmp_zip, proxy=proxy, cancel_ev=cancel_ev)
    tmp_unpack = Path(tempfile.mkdtemp(prefix=f"unpack_{target_dir.name}_", dir=str(target_dir.parent)))
    try:
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            zf.extractall(tmp_unpack)
        children = [c for c in tmp_unpack.iterdir() if c.is_dir()]
        src_root = children[0] if len(children) == 1 else tmp_unpack
        if target_dir.exists():
            # Preserve pretrained_models if upgrading repo
            for item in src_root.iterdir():
                dst = target_dir / item.name
                if item.is_dir():
                    shutil.copytree(item, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dst)
        else:
            shutil.move(str(src_root), str(target_dir))
        marker.write_text(str(time.time()), encoding="utf-8")
    finally:
        shutil.rmtree(tmp_unpack, ignore_errors=True)
        try:
            tmp_zip.unlink(missing_ok=True)
        except OSError:
            pass
    return target_dir


# Engine isolated runtime dependency definitions
ENGINE_SPECS: dict[str, dict[str, Any]] = {
    "qwen3_tts": {
        "python_ver": "3.11",
        "packages": ["qwen-tts", "soundfile", "huggingface_hub"],
        "repo_url": "",
    },
    "indextts": {
        "python_ver": "3.11",
        "repo_url": INDEXTTS_ZIP_URL,
        "packages": [
            "accelerate==1.8.1",
            "transformers>=4.51,<5",
            "einops>=0.8.1",
            "librosa==0.10.2.post1",
            "soundfile",
            "scipy",
            "cn2an==0.5.22",
            "g2p-en==2.1.0",
            "jieba==0.42.1",
            "json5==0.10.0",
            "munch==4.0.0",
            "omegaconf>=2.3.0",
            "safetensors",
            "sentencepiece",
            "huggingface_hub",
            "modelscope>=1.27.0",
            "fugashi>=1.2.0",
            "unidic-lite>=1.0.0",
            "ffmpeg-python==0.2.0",
            "descript-audiotools==0.7.2",
            "tiktoken",
            "wetext",
        ],
    },
    "gpt_sovits": {
        "python_ver": "3.10",
        "repo_url": GPT_SOVITS_ZIP_URL,
        "packages": [
            "numpy<2.0",
            "scipy",
            "librosa==0.10.2",
            "numba",
            "soundfile",
            "ffmpeg-python",
            "onnxruntime",
            "tqdm",
            "cn2an",
            "pypinyin",
            "g2p_en",
            "sentencepiece",
            "transformers>=4.51,<5",
            "peft<0.18.0",
            "chardet",
            "PyYAML",
            "psutil",
            "jieba_fast",
            "jieba",
            "split-lang",
            "fast_langdetect>=0.3.1",
            "wordsegment",
            "rotary_embedding_torch",
            "ToJyutping",
            "opencc",
            "x_transformers",
            "einops",
            "pydantic<=2.10.6",
            "pytorch-lightning>=2.4",
            "huggingface_hub",
            "nltk",
        ],
    },
    # --- Digital Human Engines (EchoMimic, LatentSync, LivePortrait, Hallo, InfiniteTalk) ---
    "echomimic": {
        "python_ver": "3.10",
        "repo_url": "https://github.com/antgroup/echomimic_v3/archive/refs/heads/main.zip",
        "packages": [
            "diffusers>=0.31.0",
            "transformers>=4.46.0",
            "accelerate>=1.0.0",
            "einops",
            "omegaconf",
            "safetensors",
            "opencv-python-headless",
            "imageio[ffmpeg]",
            "decord",
            "librosa",
            "soundfile",
            "Pillow",
            "huggingface_hub",
            "mediapipe",
            "facenet-pytorch",
            "moviepy<2",
            "av",
        ],
    },
    "latentsync": {
        "python_ver": "3.10",
        "repo_url": "https://github.com/bytedance/LatentSync/archive/refs/heads/main.zip",
        "packages": [
            "diffusers==0.32.2",
            "transformers==4.48.0",
            "accelerate",
            "einops",
            "omegaconf",
            "safetensors",
            "opencv-python-headless",
            "imageio[ffmpeg]",
            "decord",
            "librosa",
            "soundfile",
            "Pillow",
            "huggingface_hub",
            "mediapipe",
            "insightface",
            "onnxruntime",
            "kornia",
            "scenedetect",
            "ffmpeg-python",
            "av",
        ],
    },
    "liveportrait": {
        "python_ver": "3.10",
        "repo_url": "https://github.com/KwaiVGI/LivePortrait/archive/refs/heads/main.zip",
        "packages": [
            "numpy<2.0",
            "scipy",
            "opencv-python-headless",
            "imageio[ffmpeg]",
            "scikit-image",
            "PyYAML",
            "tqdm",
            "rich",
            "tyro",
            "onnxruntime",
            "insightface",
            "Pillow",
            "huggingface_hub",
            "ffmpeg-python",
        ],
    },
    "hallo": {
        "python_ver": "3.10",
        "repo_url": "https://github.com/fudan-generative-vision/hallo2/archive/refs/heads/main.zip",
        "packages": [
            "diffusers>=0.30.0",
            "transformers>=4.44.0",
            "accelerate",
            "einops",
            "omegaconf",
            "safetensors",
            "opencv-python-headless",
            "imageio[ffmpeg]",
            "decord",
            "librosa",
            "soundfile",
            "Pillow",
            "huggingface_hub",
            "insightface",
            "onnxruntime",
            "mediapipe",
            "av",
        ],
    },
    "infinitetalk": {
        "python_ver": "3.10",
        "repo_url": "https://github.com/MeiGen-AI/InfiniteTalk/archive/refs/heads/main.zip",
        "packages": [
            "diffusers>=0.32.0",
            "transformers>=4.49.0",
            "accelerate",
            "einops",
            "easydict",
            "ftfy",
            "safetensors",
            "opencv-python-headless",
            "imageio[ffmpeg]",
            "decord",
            "librosa",
            "soundfile",
            "Pillow",
            "huggingface_hub",
            "scenedetect",
            "misaki[en]",
            "av",
        ],
    },
}


def ensure_engine_env(
    engine: str,
    hw: dict[str, Any],
    endpoints: dict[str, str],
    job_id: str,
    proxy: str = "",
    cancel_ev: threading.Event | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> Path:
    """Create & populate an isolated uv Python venv for an AI engine matching current CPU / RTX 40 / RTX 50 hardware."""
    spec = ENGINE_SPECS[engine]
    torch_tag = hw["torch_tag"]
    torch_index = hw["torch_index_url"]
    env_dir = engine_env_dir(engine)
    py_exe = engine_python_exe(engine)

    if is_engine_env_ready(engine, desired_torch_tag=torch_tag):
        if spec.get("repo_url"):
            _download_and_extract_github_zip(spec["repo_url"], engine_repo_dir(engine), proxy=proxy, cancel_ev=cancel_ev, log_cb=log_cb)
        if log_cb:
            log_cb(f"{engine} 运行环境 ({torch_tag.upper()}) 已就绪，跳过重复安装")
        return py_exe

    uv = ensure_uv_binary(proxy=proxy, cancel_ev=cancel_ev, log_cb=log_cb)
    uenv = _uv_env(proxy=proxy, pypi_index=endpoints.get("pypi_index") or "")

    # 1. Create isolated venv with exact required CPython version (uv downloads standalone Python automatically!)
    if not py_exe.is_file():
        if log_cb:
            log_cb(f"正在创建独立 Python {spec['python_ver']} 隔离环境 ({engine})...")
        _run_cmd_streaming(
            [str(uv), "venv", str(env_dir), "--python", spec["python_ver"], "--managed-python"],
            env=uenv,
            job_id=job_id,
            cancel_ev=cancel_ev,
            log_cb=log_cb,
        )

    # 2. Install PyTorch matching detected hardware (RTX 50 -> cu128, RTX 40 -> cu128/cu124, No GPU -> cpu)
    if log_cb:
        log_cb(f"正在安装适配当前硬件的 PyTorch ({torch_tag.upper()} · {hw['gpu_arch_label']})...")
    torch_pkgs = ["torch", "torchaudio", "torchvision"] if engine == "gpt_sovits" else ["torch", "torchaudio"]
    _run_cmd_streaming(
        [
            str(uv), "pip", "install",
            "--python", str(py_exe),
            "--index-url", torch_index,
            "--reinstall-package", "torch",
            *torch_pkgs,
        ],
        env=uenv,
        job_id=job_id,
        cancel_ev=cancel_ev,
        log_cb=log_cb,
    )

    # 3. Install engine Python packages
    if log_cb:
        log_cb(f"正在安装 {engine} 推理依赖包...")
    _run_cmd_streaming(
        [
            str(uv), "pip", "install",
            "--python", str(py_exe),
            "--index-strategy", "unsafe-best-match",
            "--extra-index-url", torch_index,
            *spec["packages"],
        ],
        env=uenv,
        job_id=job_id,
        cancel_ev=cancel_ev,
        log_cb=log_cb,
    )

    # 4. Unpack official source repository if needed (no git required)
    if spec.get("repo_url"):
        _download_and_extract_github_zip(spec["repo_url"], engine_repo_dir(engine), proxy=proxy, cancel_ev=cancel_ev, log_cb=log_cb)

    # 5. Extra GPT-SoVITS setup: G2PWModel + NLTK tagger
    if engine == "gpt_sovits":
        g2pw_dir = engine_repo_dir("gpt_sovits") / "GPT_SoVITS" / "text" / "G2PWModel"
        if not g2pw_dir.is_dir():
            if log_cb:
                log_cb("正在下载中文多音字模型 G2PWModel...")
            gz = g2pw_dir.parent / "G2PWModel_1.1.zip"
            try:
                download_file_resumable(G2PW_ZIP_URL, gz, proxy=proxy, cancel_ev=cancel_ev)
                with zipfile.ZipFile(gz, "r") as zf:
                    zf.extractall(g2pw_dir.parent)
                unpacked = g2pw_dir.parent / "G2PWModel_1.1"
                if unpacked.is_dir() and not g2pw_dir.exists():
                    unpacked.rename(g2pw_dir)
                gz.unlink(missing_ok=True)
            except Exception as e:
                if log_cb:
                    log_cb(f"G2PWModel 预下载略过（首次运行时会自动补齐）：{e}")
        try:
            _run_cmd_streaming(
                [str(py_exe), "-c", "import nltk; nltk.download('averaged_perceptron_tagger_eng', quiet=True); nltk.download('cmudict', quiet=True)"],
                env=uenv,
                job_id=job_id,
                cancel_ev=cancel_ev,
                log_cb=None,
            )
        except Exception:
            pass

    _env_meta_path(engine).write_text(
        json.dumps({"engine": engine, "torch_tag": torch_tag, "ready": True, "installed_at": time.time()}, indent=2),
        encoding="utf-8",
    )
    return py_exe


# ------------------------------------------------------------------ Whisper CUDA DLL Provisioning
def register_whisper_cuda_dlls() -> bool:
    """Register provisioned nvidia-cublas-cu12 / nvidia-cudnn-cu12 DLL folders so faster-whisper runs on RTX 40/50."""
    root = whisper_cuda_libs_dir()
    if not root.is_dir():
        return False
    added = False
    for bin_dir in root.rglob("bin"):
        if bin_dir.is_dir() and any(bin_dir.glob("*.dll")):
            s = str(bin_dir)
            if s not in os.environ.get("PATH", ""):
                os.environ["PATH"] = s + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(s)
                except OSError:
                    pass
            added = True
    return added


def ensure_whisper_cuda_libs(
    endpoints: dict[str, str],
    job_id: str,
    proxy: str = "",
    cancel_ev: threading.Event | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> bool:
    """Provision cuBLAS 12 + cuDNN 9 DLLs for faster-whisper on NVIDIA GPUs (no CUDA Toolkit install needed)."""
    target = whisper_cuda_libs_dir()
    if register_whisper_cuda_dlls():
        return True
    try:
        uv = ensure_uv_binary(proxy=proxy, cancel_ev=cancel_ev, log_cb=log_cb)
        uenv = _uv_env(proxy=proxy, pypi_index=endpoints.get("pypi_index") or "")
        target.mkdir(parents=True, exist_ok=True)
        if log_cb:
            log_cb("检测到 NVIDIA 显卡，正在自动配置 Whisper CUDA 12 / cuDNN 9 加速库...")
        _run_cmd_streaming(
            [
                str(uv), "pip", "install",
                "--target", str(target),
                "--python-version", "3.12",
                "--only-binary", ":all:",
                "nvidia-cublas-cu12",
                "nvidia-cudnn-cu12",
            ],
            env=uenv,
            job_id=job_id,
            cancel_ev=cancel_ev,
            log_cb=log_cb,
        )
        return register_whisper_cuda_dlls()
    except DeployCancelled:
        raise
    except Exception as e:
        if log_cb:
            log_cb(f"CUDA 加速库配置失败（将自动回退 CPU 模式）：{e}")
        return False


# ------------------------------------------------------------------ GPT-SoVITS Weight File Layouts
GPT_SOVITS_SHARED_PREFIXES = [
    "chinese-hubert-base/",
    "chinese-roberta-wwm-ext-large/",
]

GPT_SOVITS_VERSION_FILES: dict[str, dict[str, Any]] = {
    "v5turbo": {
        "files": [
            "s1v3.ckpt",
            "gsv-v5-pretrained/s2Gv5turbo.pth",
            "gsv-v5-pretrained/vocoder.pth",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "gsv-v5-pretrained/s2Gv5turbo.pth",
    },
    "v5dev": {
        "files": [
            "s1v3.ckpt",
            "gsv-v5-pretrained/s2Gv5dev.pth",
            "gsv-v5-pretrained/vocoder.pth",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "gsv-v5-pretrained/s2Gv5dev.pth",
    },
    "v4": {
        "files": [
            "s1v3.ckpt",
            "gsv-v4-pretrained/s2Gv4.pth",
            "gsv-v4-pretrained/vocoder.pth",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "gsv-v4-pretrained/s2Gv4.pth",
    },
    "v3": {
        "files": ["s1v3.ckpt", "s2Gv3.pth"],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES + ["models--nvidia--bigvgan_v2_24khz_100band_256x/"],
        "marker": "s2Gv3.pth",
    },
    "v2ProPlus": {
        "files": [
            "s1v3.ckpt",
            "v2Pro/s2Gv2ProPlus.pth",
            "sv/pretrained_eres2netv2w24s4ep4.ckpt",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "v2Pro/s2Gv2ProPlus.pth",
    },
    "v2Pro": {
        "files": [
            "s1v3.ckpt",
            "v2Pro/s2Gv2Pro.pth",
            "sv/pretrained_eres2netv2w24s4ep4.ckpt",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "v2Pro/s2Gv2Pro.pth",
    },
    "v2": {
        "files": [
            "gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
            "gsv-v2final-pretrained/s2G2333k.pth",
        ],
        "prefixes": GPT_SOVITS_SHARED_PREFIXES,
        "marker": "gsv-v2final-pretrained/s2G2333k.pth",
    },
}


def is_gptsovits_version_ready(version: str, desired_torch_tag: str | None = None) -> bool:
    if not is_engine_env_ready("gpt_sovits", desired_torch_tag=desired_torch_tag):
        return False
    spec = GPT_SOVITS_VERSION_FILES.get(version)
    if not spec:
        return False
    pre = engine_repo_dir("gpt_sovits") / "GPT_SoVITS" / "pretrained_models"
    marker = pre / Path(*spec["marker"].split("/"))
    hubert = pre / "chinese-hubert-base"
    return marker.is_file() and hubert.is_dir()


def is_indextts_version_ready(version: str, desired_torch_tag: str | None = None) -> bool:
    if not is_engine_env_ready("indextts", desired_torch_tag=desired_torch_tag):
        return False
    mdir = engine_models_dir("indextts") / f"v{version}"
    return (mdir / "config.yaml").is_file() and (mdir / "gpt.pth").is_file()


def is_qwen3_model_ready(model_id: str, desired_torch_tag: str | None = None) -> bool:
    if not is_engine_env_ready("qwen3_tts", desired_torch_tag=desired_torch_tag):
        return False
    mdir = engine_models_dir("qwen3_tts") / model_id
    return (mdir / "config.json").is_file() and any(mdir.glob("*.safetensors"))


# ------------------------------------------------------------------ Cancellation Registry
def register_deploy_job(job_id: str) -> threading.Event:
    ev = threading.Event()
    _CANCEL_EVENTS[job_id] = ev
    return ev


def finish_deploy_job(job_id: str) -> None:
    _CANCEL_EVENTS.pop(job_id, None)
    _ACTIVE_PROCS.pop(job_id, None)


def cancel_deploy_job(job_id: str) -> bool:
    ev = _CANCEL_EVENTS.get(job_id)
    if ev:
        ev.set()
    proc = _ACTIVE_PROCS.get(job_id)
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    return ev is not None


# ------------------------------------------------------------------ Persistent Worker Pool
class EngineWorkerPool:
    """Manages persistent JSON-Lines inference subprocesses so models stay warm in RAM/VRAM without port conflicts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: str = ""
        self._proc: subprocess.Popen | None = None

    def unload_all(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None and self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=3)
            except Exception:
                pass
            if self._proc.poll() is None:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
            self._engine = ""

    def _ensure_started_locked(self, engine: str) -> subprocess.Popen:
        if self._proc is not None and self._engine == engine and self._proc.poll() is None:
            return self._proc
        # Unload any other heavy engine first to free GPU VRAM & system RAM!
        self._stop_locked()

        py = engine_python_exe(engine)
        if not py.is_file():
            raise RuntimeError(f"引擎 {engine} 运行环境尚未部署")
        script_map = {
            "qwen3_tts": workers_dir() / "qwen3_worker.py",
            "indextts": workers_dir() / "indextts_worker.py",
            "gpt_sovits": workers_dir() / "gptsovits_worker.py",
        }
        script = script_map[engine]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        proc = subprocess.Popen(
            [str(py), "-u", str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=_no_window_flag(),
        )
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        if not ready_line:
            err = (proc.stderr.read() if proc.stderr else "")[-800:]
            raise RuntimeError(f"启动 {engine} 推理进程失败：{err}")
        try:
            info = json.loads(ready_line)
            if not info.get("ready"):
                raise RuntimeError(f"引擎未就绪：{ready_line}")
        except json.JSONDecodeError as e:
            raise RuntimeError(f"引擎启动返回异常：{ready_line[:200]} ({e})")

        self._proc = proc
        self._engine = engine
        return proc

    def request(self, engine: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started_locked(engine)
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    err = (proc.stderr.read() if proc.stderr else "")[-1000:]
                    self._stop_locked()
                    raise RuntimeError(f"{engine} 推理进程意外退出：{err}")
                s = line.strip()
                if not s.startswith("{"):
                    # Ignore stray library prints that went to stdout
                    continue
                try:
                    return json.loads(s)
                except json.JSONDecodeError:
                    continue


WORKER_POOL = EngineWorkerPool()


def dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    if path.is_file():
        return round(path.stat().st_size / (1024 * 1024), 1)
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def get_runtime_storage_summary(device_pref: str = "auto") -> dict[str, Any]:
    hw = detect_hardware(device_pref)
    envs = {}
    for eng in ("gpt_sovits", "indextts", "qwen3_tts", "echomimic", "latentsync", "liveportrait", "hallo", "infinitetalk"):
        envs[eng] = {
            "ready": is_engine_env_ready(eng),
            "matches_hw": is_engine_env_ready(eng, desired_torch_tag=hw["torch_tag"]),
            "size_mb": dir_size_mb(engine_env_dir(eng)),
        }
    return {
        "root": str(runtimes_root()),
        "total_size_mb": dir_size_mb(runtimes_root()),
        "cuda_libs_ready": whisper_cuda_libs_dir().is_dir() and any(whisper_cuda_libs_dir().rglob("*.dll")),
        "envs": envs,
        "hardware": hw,
    }


def uninstall_engine_model(engine: str, model_id: str, version: str = "") -> dict[str, Any]:
    """Remove downloaded weights for a specific model version to free disk space."""
    WORKER_POOL.unload_all()
    removed: list[str] = []
    if engine == "qwen3_tts":
        d = engine_models_dir("qwen3_tts") / model_id
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            removed.append(str(d))
    elif engine == "indextts":
        d = engine_models_dir("indextts") / f"v{version}"
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            removed.append(str(d))
    elif engine == "gpt_sovits":
        spec = GPT_SOVITS_VERSION_FILES.get(version)
        if spec:
            pre = engine_repo_dir("gpt_sovits") / "GPT_SoVITS" / "pretrained_models"
            marker = pre / Path(*spec["marker"].split("/"))
            if marker.is_file():
                marker.unlink(missing_ok=True)
                removed.append(str(marker))
    return {"ok": True, "removed": removed}
