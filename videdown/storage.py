"""Persistent storage for settings, download history, favorites, and thumbnails."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    p = base / "TikTokDown"
    legacy = base / "VideDown"
    if not p.exists() and legacy.exists():
        p.mkdir(parents=True, exist_ok=True)
        for name in (
            "settings.json",
            "edge_cookies.txt",
            "edge_cookies_meta.json",
            "history.json",
            "favorites.json",
            "archive.txt",
        ):
            src = legacy / name
            if src.is_file():
                try:
                    shutil.copy2(src, p / name)
                except OSError:
                    pass
        legacy_thumbs = legacy / "thumbs"
        if legacy_thumbs.is_dir():
            try:
                shutil.copytree(legacy_thumbs, p / "thumbs", dirs_exist_ok=True)
            except OSError:
                pass
    else:
        p.mkdir(parents=True, exist_ok=True)
    return p


def thumbs_dir() -> Path:
    p = app_data_dir() / "thumbs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_download_dir() -> str:
    d = Path.home() / "Downloads"
    return str(d if d.exists() else Path.home())


def disk_space_info(path: str) -> dict[str, Any]:
    target = Path(path or default_download_dir())
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
        free_gb = usage.free / (1024 ** 3)
        total_gb = usage.total / (1024 ** 3)
        pct_used = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0
        free_text = f"{free_gb:.1f} GB" if free_gb < 100 else f"{free_gb:.0f} GB"
        return {
            "path": str(target),
            "free_bytes": usage.free,
            "total_bytes": usage.total,
            "free_text": free_text,
            "percent_used": pct_used,
        }
    except OSError:
        return {
            "path": str(target),
            "free_bytes": 0,
            "total_bytes": 0,
            "free_text": "未知",
            "percent_used": 0.0,
        }


@dataclass
class Settings:
    # --- output ---
    output_dir: str = ""
    filename_template: str = "%(title)s [%(id)s].%(ext)s"
    container: str = "mp4"
    prefer_compat: bool = True
    # --- subtitles & translation ---
    write_subs: bool = False
    write_auto_subs: bool = True
    embed_subs: bool = True
    sub_embed_mode: str = "hard"  # "hard" | "soft" | "none"
    ai_generate_subs: bool = True
    whisper_model: str = "base"  # "tiny" | "base" | "small" | "medium" | "large-v3-turbo" | "large-v3"
    ai_compute_device: str = "auto"  # "auto" | "cuda" | "cpu"
    ai_mirror: str = "auto"  # "auto" | "hf_mirror" | "official"
    sub_langs: str = "zh.*,en.*,ja.*,ko.*"
    translate_subs: bool = False
    translate_target_lang: str = "zh-CN"
    translate_mode: str = "bilingual"  # "bilingual" | "translated"
    # --- subtitle visual styling (for hard-sub burn-in) ---
    sub_font_name: str = "DouyinSans"  # 默认抖音美好体
    sub_font_size: int = 50            # 基于 1080p 短边的参考字号 (24-96)
    sub_position: str = "bottom"       # "bottom" | "lower_mid" | "center" | "top"
    sub_margin_v: int = 12             # 距上下边缘百分比 (2-40)
    sub_color: str = "#FFFFFF"         # 主字幕颜色
    sub_secondary_color: str = "#FFE64D"  # 双语副字幕颜色
    sub_outline_color: str = "#12141A" # 描边颜色
    sub_outline_width: int = 3         # 描边粗细 (0-8)
    sub_bg_box: bool = False           # 是否显示半透明深色底框
    # --- post-processing ---
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    embed_chapters: bool = True
    sponsorblock: bool = False
    # --- video mirror & perceptual hash (aetilius/pHash) ---
    video_mirror: bool = False
    phash_shift: bool = False
    phash_strength: str = "standard"  # "light" | "standard" | "strong"
    phash_video_threshold: int = 20   # 64-bit DCT Hamming distance threshold (12-32)
    phash_audio_threshold: int = 35   # Audio BER threshold percentage (20-48 => 0.20-0.48)
    # --- playlist ---
    yes_playlist: bool = False
    use_archive: bool = False
    # --- network & auth ---
    proxy: str = ""
    cookies_browser: str = ""
    cookies_file: str = ""
    auto_sync_edge_cookies: bool = True
    cookies_auto_fallback: bool = True
    rate_limit: str = ""
    concurrent_fragments: int = 4
    retries: int = 10
    # --- app behavior ---
    max_concurrent: int = 2
    ffmpeg_location: str = ""
    extra_args: str = ""
    auto_parse_on_paste: bool = True
    auto_check_ytdlp_update: bool = True
    auto_install_ytdlp_update: bool = True
    dismissed_tools_prompt: bool = False

    @property
    def archive_path(self) -> str:
        return str(app_data_dir() / "archive.txt")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def path(cls) -> Path:
        return app_data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        s = cls()
        try:
            raw = json.loads(cls.path().read_text(encoding="utf-8"))
            known = {f.name: f for f in fields(cls)}
            for k, v in raw.items():
                if k in known:
                    cur = getattr(s, k)
                    if isinstance(cur, bool):
                        setattr(s, k, bool(v))
                    elif isinstance(cur, int):
                        setattr(s, k, int(v))
                    elif isinstance(cur, str):
                        setattr(s, k, str(v))
        except (OSError, ValueError, TypeError):
            pass
        if not s.output_dir:
            s.output_dir = default_download_dir()
        return s

    def update_from(self, patch: dict[str, Any]) -> None:
        known = {f.name: f for f in fields(self)}
        for k, v in patch.items():
            if k not in known:
                continue
            cur = getattr(self, k)
            try:
                if isinstance(cur, bool):
                    setattr(self, k, bool(v))
                elif isinstance(cur, int):
                    setattr(self, k, int(v))
                elif isinstance(cur, str):
                    setattr(self, k, str(v))
            except (ValueError, TypeError):
                pass
        if not self.output_dir.strip():
            self.output_dir = default_download_dir()
        self.max_concurrent = max(1, min(6, self.max_concurrent))
        self.concurrent_fragments = max(1, min(16, self.concurrent_fragments))
        self.retries = max(0, min(50, self.retries))
        self.sub_font_size = max(24, min(96, self.sub_font_size))
        self.sub_margin_v = max(2, min(40, self.sub_margin_v))
        self.sub_outline_width = max(0, min(8, self.sub_outline_width))
        self.phash_video_threshold = max(12, min(32, self.phash_video_threshold))
        self.phash_audio_threshold = max(20, min(48, self.phash_audio_threshold))

    def save(self) -> None:
        try:
            self.path().write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass


def remove_archive_entries(video_ids: set[str]) -> int:
    """Remove yt-dlp download-archive lines for the given video IDs.

    Archive lines look like "<extractor> <video_id>". Deleting a download
    from history must also forget its archive entry, otherwise yt-dlp keeps
    skipping the video forever even after the file itself was deleted.
    Returns the number of lines removed.
    """
    ids = {str(v).strip() for v in video_ids if str(v).strip()}
    if not ids:
        return 0
    path = app_data_dir() / "archive.txt"
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return 0
    kept = [ln for ln in lines if ln.strip().rsplit(" ", 1)[-1] not in ids]
    removed = len(lines) - len(kept)
    if removed:
        try:
            path.write_text("".join(ln + "\n" for ln in kept), encoding="utf-8")
        except OSError:
            return 0
    return removed


def clear_archive() -> None:
    """Forget every download-archive entry (used when history is cleared)."""
    try:
        (app_data_dir() / "archive.txt").write_text("", encoding="utf-8")
    except OSError:
        pass


class JsonListStore:
    """Thread-safe-ish JSON list store for history and favorites."""

    def __init__(self, filename: str, max_items: int = 300):
        self._path = app_data_dir() / filename
        self._max = max_items
        self._items: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except (OSError, ValueError):
            pass
        return []

    def _save(self) -> None:
        try:
            self._path.write_text(
                json.dumps(self._items[: self._max], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def all(self) -> list[dict[str, Any]]:
        return list(self._items)

    def prepend(self, item: dict[str, Any], dedupe_key: str | None = None) -> dict[str, Any]:
        if dedupe_key and item.get(dedupe_key):
            val = item[dedupe_key]
            self._items = [x for x in self._items if x.get(dedupe_key) != val]
        item.setdefault("created_at", int(time.time()))
        self._items.insert(0, item)
        self._items = self._items[: self._max]
        self._save()
        return item

    def remove_by(self, key: str, value: Any) -> bool:
        before = len(self._items)
        self._items = [x for x in self._items if x.get(key) != value]
        if len(self._items) != before:
            self._save()
            return True
        return False

    def contains(self, key: str, value: Any) -> bool:
        return any(x.get(key) == value for x in self._items)

    def clear(self) -> None:
        self._items = []
        self._save()
