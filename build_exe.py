"""Build TikTokDown.exe (standalone app) and TikTokDown-Setup-v1.0.0.exe (Windows GUI installer)."""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_DIST = DIST / "TikTokDown"
APP_VERSION = "1.2.0"
SETUP_NAME = f"TikTokDown-Setup-v{APP_VERSION}"


def run(cmd: list[str]) -> None:
    print(">>", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def build_app() -> None:
    icon = ROOT / "assets" / "app_icon.ico"
    if not icon.is_file():
        run([sys.executable, str(ROOT / "make_icon.py")])

    if APP_DIST.exists():
        shutil.rmtree(APP_DIST)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name", "TikTokDown",
        "--icon", str(icon),
        "--add-data", f"{ROOT / 'videdown' / 'web'};videdown/web",
        "--add-data", f"{ROOT / 'videdown' / 'engine_workers'};videdown/engine_workers",
        "--add-data", f"{icon};assets",
        "--collect-all", "webview",
        "--collect-all", "clr_loader",
        "--collect-all", "pythonnet",
        "--collect-all", "yt_dlp_ejs",
        "--collect-all", "faster_whisper",
        "--collect-all", "ctranslate2",
        "--collect-all", "onnxruntime",
        "--collect-all", "sherpa_onnx",
        "--collect-all", "tokenizers",
        "--collect-submodules", "yt_dlp",
        "--hidden-import", "yt_dlp",
        "--hidden-import", "yt_dlp_ejs",
        "--hidden-import", "faster_whisper",
        "--hidden-import", "sherpa_onnx",
        "--exclude-module", "av",
        "--exclude-module", "PySide6",
        "--exclude-module", "shiboken6",
        "--exclude-module", "PyQt5",
        "--exclude-module", "PyQt6",
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--exclude-module", "PIL",
        "--exclude-module", "torch",
        "--exclude-module", "torchaudio",
        "--exclude-module", "torchvision",
        "--exclude-module", "tensorflow",
        "--exclude-module", "keras",
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "pyarrow",
        "--exclude-module", "sklearn",
        "--exclude-module", "transformers",
        "--exclude-module", "llvmlite",
        "--exclude-module", "numba",
        "--exclude-module", "imageio",
        "--exclude-module", "imageio_ffmpeg",
        "--exclude-module", "cv2",
        "--exclude-module", "sympy",
        "--exclude-module", "IPython",
        "--exclude-module", "pytest",
        str(ROOT / "main.py"),
    ]
    run(cmd)
    exe = APP_DIST / "TikTokDown.exe"
    if not exe.is_file():
        raise RuntimeError(f"Expected output missing: {exe}")
    print("Built app:", exe)


def build_installer() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    payload_zip = BUILD / "videdown_app.zip"
    if payload_zip.exists():
        payload_zip.unlink()

    print("Compressing app payload into", payload_zip, "...")
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(APP_DIST.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(APP_DIST))

    size_mb = payload_zip.stat().st_size / (1024 * 1024)
    print(f"Payload size: {size_mb:.1f} MB")

    icon = ROOT / "assets" / "app_icon.ico"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onefile",
        "--name", SETUP_NAME,
        "--icon", str(icon),
        "--add-data", f"{payload_zip};.",
        "--add-data", f"{icon};.",
        "--exclude-module", "PySide6",
        "--exclude-module", "shiboken6",
        "--exclude-module", "yt_dlp",
        "--exclude-module", "webview",
        "--exclude-module", "PIL",
        "--exclude-module", "numpy",
        str(ROOT / "installer_app.py"),
    ]
    run(cmd)
    setup_exe = DIST / f"{SETUP_NAME}.exe"
    if not setup_exe.is_file():
        raise RuntimeError(f"Expected installer missing: {setup_exe}")
    print(f"Built installer: {setup_exe} ({setup_exe.stat().st_size / (1024 * 1024):.1f} MB)")


def main() -> int:
    if "--installer-only" not in sys.argv:
        build_app()
    build_installer()
    if "--install" in sys.argv:
        print("Installing TikTok Down to local user directory and creating Desktop shortcut...")
        run([str(DIST / f"{SETUP_NAME}.exe"), "--silent"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
