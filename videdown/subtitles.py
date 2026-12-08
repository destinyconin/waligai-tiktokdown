"""Subtitle parsing (SRT/VTT), deduplication, multi-language translation, and FFmpeg muxing."""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

TRANSLATE_TARGETS: list[dict[str, str]] = [
    {"code": "zh-CN", "label": "简体中文", "edge": "zh-Hans", "iso3": "chi"},
    {"code": "zh-TW", "label": "繁體中文", "edge": "zh-Hant", "iso3": "chi"},
    {"code": "en", "label": "English（英文）", "edge": "en", "iso3": "eng"},
    {"code": "ja", "label": "日本語（日文）", "edge": "ja", "iso3": "jpn"},
    {"code": "ko", "label": "한국어（韩文）", "edge": "ko", "iso3": "kor"},
    {"code": "fr", "label": "Français（法文）", "edge": "fr", "iso3": "fre"},
    {"code": "de", "label": "Deutsch（德文）", "edge": "de", "iso3": "ger"},
    {"code": "es", "label": "Español（西班牙文）", "edge": "es", "iso3": "spa"},
    {"code": "ru", "label": "Русский（俄文）", "edge": "ru", "iso3": "rus"},
]
TARGET_BY_CODE = {x["code"]: x for x in TRANSLATE_TARGETS}

TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


@dataclass
class Cue:
    start_ms: int
    end_ms: int
    text: str


def _to_ms(h: str | None, m: str, s: str, ms: str) -> int:
    return (int(h or 0) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)


def _fmt_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def _clean_cue_text(raw: str) -> str:
    txt = TAG_RE.sub("", raw)
    txt = html.unescape(txt)
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    # Deduplicate consecutive identical lines inside a single cue
    dedup: list[str] = []
    for ln in lines:
        if not dedup or dedup[-1] != ln:
            dedup.append(ln)
    return "\n".join(dedup).strip()


def parse_subtitle_file(path: Path) -> list[Cue]:
    """Parse .srt or .vtt (including YouTube rolling auto-captions) into clean Cue list."""
    raw = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", raw)
    cues: list[Cue] = []

    for blk in blocks:
        lines = [ln for ln in blk.split("\n") if ln.strip()]
        if not lines:
            continue
        ts_idx = -1
        m = None
        for i, ln in enumerate(lines[:3]):
            m = TIME_RE.search(ln)
            if m:
                ts_idx = i
                break
        if ts_idx < 0 or m is None:
            continue
        start_ms = _to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        end_ms = _to_ms(m.group(5), m.group(6), m.group(7), m.group(8))
        body = _clean_cue_text("\n".join(lines[ts_idx + 1 :]))
        if not body:
            continue
        # Skip ultra-short 10ms YouTube VTT duplicate flash cues and merge identical consecutive cues
        if cues:
            prev = cues[-1]
            if prev.text == body and start_ms <= prev.end_ms + 250:
                prev.end_ms = max(prev.end_ms, end_ms)
                continue
            # YouTube rolling VTT often repeats the previous cue's last line as the first line of the next cue
            prev_lines = prev.text.split("\n")
            cur_lines = body.split("\n")
            if len(cur_lines) >= 2 and cur_lines[0] == prev_lines[-1] and start_ms <= prev.end_ms + 200:
                body = "\n".join(cur_lines[1:]).strip()
                if not body:
                    continue
        if end_ms <= start_ms:
            end_ms = start_ms + 1000
        cues.append(Cue(start_ms=start_ms, end_ms=end_ms, text=body))

    return cues


def write_srt(cues: list[Cue], out_path: Path) -> None:
    parts = []
    for i, c in enumerate(cues, 1):
        parts.append(f"{i}\n{_fmt_srt_time(c.start_ms)} --> {_fmt_srt_time(c.end_ms)}\n{c.text}\n")
    out_path.write_text("\n".join(parts), encoding="utf-8")


# ------------------------------------------------------------------ Translation Engines
class _EdgeTranslator:
    """Microsoft Edge free web translator (fast in China & worldwide, exact JSON batch alignment)."""

    def __init__(self, opener: urllib.request.OpenerDirector):
        self._opener = opener
        self._token = ""
        self._token_exp = 0.0

    def _get_token(self) -> str:
        now = time.monotonic()
        if self._token and now < self._token_exp:
            return self._token
        req = urllib.request.Request(
            "https://edge.microsoft.com/translate/auth",
            headers={"User-Agent": UA},
        )
        with self._opener.open(req, timeout=12) as resp:
            tok = resp.read().decode("utf-8").strip()
        if not tok:
            raise RuntimeError("Empty Edge translate token")
        self._token = tok
        self._token_exp = now + 480
        return tok

    def translate_batch(self, texts: list[str], target_code: str) -> list[str]:
        meta = TARGET_BY_CODE.get(target_code, TRANSLATE_TARGETS[0])
        edge_to = meta["edge"]
        tok = self._get_token()
        url = (
            "https://api-edge.cognitive.microsofttranslator.com/translate"
            f"?from=&to={urllib.parse.quote(edge_to)}&api-version=3.0&includeSentenceLength=false"
        )
        payload = json.dumps([{"Text": t} for t in texts], ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": UA,
            },
        )
        with self._opener.open(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("Unexpected Edge translator response shape")
        return [str((item.get("translations") or [{}])[0].get("text") or "") for item in data]


class _GoogleTranslator:
    """Google Translate public gtx endpoint fallback."""

    def __init__(self, opener: urllib.request.OpenerDirector):
        self._opener = opener

    def _call(self, text: str, target_code: str) -> str:
        qs = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": target_code, "dt": "t", "q": text})
        req = urllib.request.Request(
            f"https://translate.googleapis.com/translate_a/single?{qs}",
            headers={"User-Agent": UA},
        )
        with self._opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])

    def translate_batch(self, texts: list[str], target_code: str) -> list[str]:
        # Collapse internal newlines to keep 1-line-per-cue alignment
        flat = [t.replace("\n", " ") for t in texts]
        joined = "\n".join(flat)
        out = self._call(joined, target_code)
        lines = [ln.strip() for ln in out.splitlines()]
        if len(lines) == len(texts):
            return lines
        # Exact fallback: translate individually if line count drifted
        return [self._call(t, target_code).strip() for t in flat]


def _make_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    handlers = []
    if proxy and proxy.strip():
        p = proxy.strip()
        handlers.append(urllib.request.ProxyHandler({"http": p, "https": p}))
    return urllib.request.build_opener(*handlers)


def translate_subtitle_file(
    src_path: str | Path,
    target_lang: str = "zh-CN",
    mode: str = "bilingual",  # "bilingual" | "translated"
    proxy: str = "",
    out_path: str | Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Parse a .srt/.vtt file, translate all cues, and save a clean UTF-8 .srt file."""
    src = Path(src_path)
    if not src.is_file():
        return {"ok": False, "error": f"字幕文件不存在：{src}"}

    cues = parse_subtitle_file(src)
    if not cues:
        return {"ok": False, "error": "字幕文件内容为空或格式无法识别"}

    opener = _make_opener(proxy)
    edge_tr = _EdgeTranslator(opener)
    google_tr = _GoogleTranslator(opener)
    use_google = False

    translated_texts: list[str] = []
    total = len(cues)

    # Batch up to 25 cues or ~2500 chars per request
    idx = 0
    while idx < total:
        batch: list[str] = []
        chars = 0
        while idx < total and len(batch) < 25 and (chars + len(cues[idx].text) < 2400 or not batch):
            batch.append(cues[idx].text.replace("\n", " "))
            chars += len(cues[idx].text)
            idx += 1

        res_batch: list[str] | None = None
        if not use_google:
            try:
                res_batch = edge_tr.translate_batch(batch, target_lang)
            except Exception:
                use_google = True
        if res_batch is None:
            try:
                res_batch = google_tr.translate_batch(batch, target_lang)
            except Exception as e:
                # Try Edge once more before giving up
                try:
                    res_batch = edge_tr.translate_batch(batch, target_lang)
                    use_google = False
                except Exception:
                    return {"ok": False, "error": f"字幕翻译网络请求失败（请检查网络或代理设置）：{e}"}

        translated_texts.extend(res_batch)
        if on_progress:
            pct = int((len(translated_texts) / total) * 100)
            on_progress(pct, f"正在翻译字幕 ({len(translated_texts)}/{total})...")

    out_cues: list[Cue] = []
    for orig, tr in zip(cues, translated_texts):
        tr_clean = (tr or "").strip()
        if mode == "bilingual" and tr_clean and tr_clean.lower() != orig.text.replace("\n", " ").strip().lower():
            combined = f"{tr_clean}\n{orig.text}"
        else:
            combined = tr_clean or orig.text
        out_cues.append(Cue(start_ms=orig.start_ms, end_ms=orig.end_ms, text=combined))

    if out_path is None:
        suffix_tag = f"bilingual.{target_lang}" if mode == "bilingual" else target_lang
        # Strip double language suffix like video.en.srt -> video.bilingual.zh-CN.srt
        stem = src.stem
        out_file = src.with_name(f"{stem}.{suffix_tag}.srt")
    else:
        out_file = Path(out_path)

    write_srt(out_cues, out_file)
    return {
        "ok": True,
        "output_path": str(out_file),
        "cue_count": len(out_cues),
        "target_lang": target_lang,
        "mode": mode,
        "engine": "Google" if use_google else "Edge",
    }


def find_downloaded_subtitles(video_filepath: str) -> list[Path]:
    """Find .srt/.vtt subtitle files downloaded alongside a video file."""
    vp = Path(video_filepath)
    if not vp.parent.is_dir():
        return []
    stem = vp.stem
    found: list[Path] = []
    for p in vp.parent.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in (".srt", ".vtt"):
            continue
        if p.name.startswith(stem + ".") and ".bilingual." not in p.name:
            found.append(p)
    # Prefer .srt over .vtt
    found.sort(key=lambda x: (0 if x.suffix.lower() == ".srt" else 1, len(x.name)))
    return found


def embed_srt_into_video(
    video_filepath: str,
    srt_filepath: str,
    ffmpeg_bin: str,
    target_lang: str = "zh-CN",
) -> bool:
    """Losslessly remux a translated SRT subtitle track into MP4/MKV using FFmpeg."""
    vp = Path(video_filepath)
    sp = Path(srt_filepath)
    if not (vp.is_file() and sp.is_file() and ffmpeg_bin):
        return False
    ext = vp.suffix.lower()
    if ext not in (".mp4", ".mkv", ".mov", ".m4v"):
        return False

    iso3 = TARGET_BY_CODE.get(target_lang, TRANSLATE_TARGETS[0])["iso3"]
    sub_codec = "mov_text" if ext in (".mp4", ".mov", ".m4v") else "srt"
    tmp_out = vp.with_name(f"{vp.stem}.__subtmp{vp.suffix}")

    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(vp),
        "-i", str(sp),
        "-map", "0:v?", "-map", "0:a?", "-map", "1:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", sub_codec,
        "-metadata:s:s:0", f"language={iso3}",
        "-disposition:s:0", "default",
        str(tmp_out),
    ]
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=cf, timeout=180)
        if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 0:
            tmp_out.replace(vp)
            return True
    except Exception:
        pass
    try:
        if tmp_out.exists():
            tmp_out.unlink()
    except OSError:
        pass
    return False
