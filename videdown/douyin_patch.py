"""Resilient Douyin extractor fallback for yt-dlp.

Upstream yt-dlp's DouyinIE queries `/aweme/v1/web/aweme/detail/` which currently returns
HTTP 403 even with valid logged-in cookies. This module patches DouyinIE so that when the
upstream web API fails, it falls back cleanly to Douyin's official share page
(`https://www.iesdouyin.com/share/video/<id>/`) `_ROUTER_DATA`, returning full metadata
and genuine no-watermark 1080p/720p MP4 streams compatible with every yt-dlp feature.
"""
from __future__ import annotations

import datetime
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.extractor.tiktok import DouyinIE
from yt_dlp.networking import Request
from yt_dlp.utils import ExtractorError

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
ROUTER_DATA_RE = re.compile(r"_ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", re.S)
VIDEO_ID_RE = re.compile(r"/(?:video|note|share/video)/(\d+)")

_PATCHED = False


def resolve_douyin_url(url: str, ydl: yt_dlp.YoutubeDL | None = None) -> str:
    """Normalize v.douyin.com short links, iesdouyin links, and modal_id URLs to /video/<id>."""
    if not url:
        return url
    low = url.lower()
    if not any(host in low for host in ("douyin.com", "iesdouyin.com")):
        return url

    # Already canonical
    if re.match(r"^https?://(?:www\.)?douyin\.com/video/\d+", url, re.I):
        return url

    # Extract modal_id query parameter (e.g. douyin.com/discover?modal_id=12345)
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    for k in ("modal_id", "aweme_id"):
        vals = qs.get(k)
        if vals and vals[0].isdigit():
            return f"https://www.douyin.com/video/{vals[0]}"

    # Direct path match (/note/<id> or /share/video/<id>)
    m = VIDEO_ID_RE.search(parsed.path)
    if m:
        return f"https://www.douyin.com/video/{m.group(1)}"

    # Short link (e.g. https://v.douyin.com/xxxxx/) -> follow redirect cleanly
    if "v.douyin.com" in low and ydl is not None:
        try:
            resp = ydl.urlopen(Request(url, headers={"User-Agent": MOBILE_UA}))
            final_url = getattr(resp, "url", "") or ""
            resp.close()
            m2 = VIDEO_ID_RE.search(final_url)
            if m2:
                return f"https://www.douyin.com/video/{m2.group(1)}"
            qs2 = parse_qs(urlparse(final_url).query)
            if qs2.get("modal_id") and qs2["modal_id"][0].isdigit():
                return f"https://www.douyin.com/video/{qs2['modal_id'][0]}"
        except Exception:
            pass
    return url


def _probe_stream(ydl: yt_dlp.YoutubeDL, url: str) -> tuple[str, int]:
    """Resolve redirect URL and exact Content-Length for a Douyin stream."""
    try:
        resp = ydl.urlopen(Request(url, headers={"User-Agent": MOBILE_UA}))
        ctype = (resp.headers.get("Content-Type") or "").lower()
        clen_raw = resp.headers.get("Content-Length") or "0"
        final_url = getattr(resp, "url", "") or url
        resp.close()
        if resp.status == 200 and ("video" in ctype or "octet-stream" in ctype or "mp4" in ctype):
            size = int(clen_raw) if clen_raw.isdigit() else 0
            return final_url, size
    except Exception:
        pass
    return "", 0


def _extract_via_share_page(ie: DouyinIE, url: str) -> dict[str, Any]:
    video_id = ie._match_id(url)
    share_url = f"https://www.iesdouyin.com/share/video/{video_id}/"
    ie.to_screen(f"{video_id}: Downloading Douyin share page metadata")

    resp = ie._downloader.urlopen(Request(share_url, headers={"User-Agent": MOBILE_UA}))
    html = resp.read().decode("utf-8", errors="replace")
    resp.close()

    m = ROUTER_DATA_RE.search(html)
    if not m:
        raise ExtractorError("未能从抖音分享页面提取视频数据，请尝试同步最新 Edge Cookies 或检查链接是否有效", expected=True)

    try:
        data = json.loads(m.group(1))
    except ValueError as e:
        raise ExtractorError(f"抖音页面数据解析失败：{e}", expected=True) from None

    loader = data.get("loaderData") or {}
    page = loader.get("video_(id)/page") or loader.get("note_(id)/page") or {}
    info_res = page.get("videoInfoRes") or {}
    items = info_res.get("item_list") or []
    if not items:
        filter_list = info_res.get("filter_list") or []
        reason = ""
        if filter_list and isinstance(filter_list[0], dict):
            reason = filter_list[0].get("detail_msg") or filter_list[0].get("notice") or ""
        raise ExtractorError(
            f"该抖音视频暂不可获取{f'（{reason}）' if reason else '（可能已删除、设为私密或需要登录查看）'}",
            expected=True,
        )

    item = items[0]
    vid = item.get("video") or {}
    author = item.get("author") or {}
    stats = item.get("statistics") or {}
    desc = (item.get("desc") or "").strip()
    title = desc.splitlines()[0][:120] if desc else f"Douyin {video_id}"

    dur_ms = vid.get("duration") or item.get("duration") or 0
    duration = round(float(dur_ms) / 1000.0, 2) if dur_ms else None

    ts = item.get("create_time")
    upload_date = None
    if isinstance(ts, (int, float)) and ts > 0:
        try:
            upload_date = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y%m%d")
        except Exception:
            pass

    cover_urls = (
        (vid.get("origin_cover") or {}).get("url_list")
        or (vid.get("cover") or {}).get("url_list")
        or []
    )
    thumbnail = cover_urls[0] if cover_urls else None

    orig_w = int(vid.get("width") or 0)
    orig_h = int(vid.get("height") or 0)
    formats: list[dict[str, Any]] = []
    seen_sizes: set[int] = set()
    seen_urls: set[str] = set()

    # 1) Check bit_rate list if Douyin supplied explicit renditions
    for idx, br in enumerate(vid.get("bit_rate") or []):
        pa = br.get("play_addr") or {}
        urls = pa.get("url_list") or []
        if not urls:
            continue
        u = urls[0].replace("/playwm/", "/play/")
        if u in seen_urls:
            continue
        seen_urls.add(u)
        h = int(pa.get("height") or orig_h or 0)
        w = int(pa.get("width") or orig_w or 0)
        sz = int(pa.get("data_size") or 0)
        formats.append({
            "format_id": f"br_{idx}_{h or 'src'}",
            "url": u,
            "ext": "mp4",
            "width": w or None,
            "height": h or None,
            "filesize": sz or None,
            "vcodec": "h265" if br.get("is_h265") else "h264",
            "acodec": "aac",
            "tbr": round(br["bit_rate"] / 1000.0, 1) if br.get("bit_rate") else None,
            "format_note": f"无水印 {br.get('gear_name') or (f'{h}p' if h else '')}".strip(),
            "http_headers": {"User-Agent": MOBILE_UA},
        })

    # 2) Probe official no-watermark /play/ streams (1080p & 720p) + watermarked backup
    pa = vid.get("play_addr") or {}
    pa_urls = pa.get("url_list") or []
    if pa_urls:
        wm_url = pa_urls[0]
        nowm_base = wm_url.replace("/playwm/", "/play/")

        candidates: list[tuple[str, str, int, str]] = []
        if "ratio=" in nowm_base:
            candidates.append(("nowm_1080p", re.sub(r"ratio=[^&]+", "ratio=1080p", nowm_base), 1080, "无水印高清 1080P"))
            candidates.append(("nowm_720p", re.sub(r"ratio=[^&]+", "ratio=720p", nowm_base), 720, "无水印标清 720P"))
        else:
            candidates.append(("nowm_src", nowm_base, orig_h or 720, "无水印原画"))

        for fid, cand_url, target_h, note in candidates:
            final_u, sz = _probe_stream(ie._downloader, cand_url)
            if not final_u:
                continue
            if sz and sz in seen_sizes:
                continue
            if sz:
                seen_sizes.add(sz)
            # Keep aspect ratio when computing dimensions
            if orig_w and orig_h:
                if orig_h >= orig_w:
                    w, h = int(round(target_h * orig_w / orig_h)), target_h
                else:
                    h, w = target_h, int(round(target_h * orig_w / orig_h))
                # Don't claim higher than original if original height is known & smaller
                if target_h == 1080 and max(orig_w, orig_h) >= 1080:
                    w, h = orig_w, orig_h
            else:
                w, h = None, target_h
            formats.append({
                "format_id": fid,
                "url": cand_url,
                "ext": "mp4",
                "width": w,
                "height": h,
                "filesize": sz or None,
                "vcodec": "h264",
                "acodec": "aac",
                "format_note": note,
                "preference": 20 if "1080" in fid else 10,
                "http_headers": {"User-Agent": MOBILE_UA},
            })

        # Fallback if probing failed (e.g. network hiccup): still include direct URLs
        if not formats:
            formats.append({
                "format_id": "nowm",
                "url": nowm_base,
                "ext": "mp4",
                "width": orig_w or None,
                "height": orig_h or 720,
                "vcodec": "h264",
                "acodec": "aac",
                "format_note": "无水印",
                "http_headers": {"User-Agent": MOBILE_UA},
            })
        formats.append({
            "format_id": "wm",
            "url": wm_url,
            "ext": "mp4",
            "width": orig_w or None,
            "height": min(orig_h, 720) if orig_h else 720,
            "vcodec": "h264",
            "acodec": "aac",
            "format_note": "带水印备用流",
            "preference": -5,
            "http_headers": {"User-Agent": MOBILE_UA},
        })

    if not formats:
        raise ExtractorError("该条抖音内容未包含可下载的视频流（可能为纯图文作品）", expected=True)

    # Sort ascending by quality so yt-dlp's default "best" picks highest quality
    formats.sort(key=lambda f: (f.get("preference", 0), f.get("height") or 0, f.get("filesize") or 0))

    return {
        "id": video_id,
        "title": title,
        "description": desc,
        "uploader": author.get("nickname") or "",
        "uploader_id": str(author.get("unique_id") or author.get("short_id") or author.get("sec_uid") or ""),
        "timestamp": ts if isinstance(ts, (int, float)) else None,
        "upload_date": upload_date,
        "duration": duration,
        "thumbnail": thumbnail,
        "like_count": stats.get("digg_count"),
        "comment_count": stats.get("comment_count"),
        "repost_count": stats.get("share_count"),
        "webpage_url": f"https://www.douyin.com/video/{video_id}",
        "extractor": "Douyin",
        "extractor_key": "Douyin",
        "formats": formats,
    }


def install_douyin_patch() -> None:
    """Idempotently wrap yt-dlp's DouyinIE with automatic share-page fallback."""
    global _PATCHED
    if _PATCHED:
        return
    _PATCHED = True
    orig_extract = DouyinIE._real_extract

    def patched_extract(self: DouyinIE, url: str) -> dict[str, Any]:
        try:
            return orig_extract(self, url)
        except ExtractorError as orig_err:
            self.report_warning(f"抖音 Web API 受限（{orig_err.msg}），自动切换至分享页解析引擎…")
            try:
                return _extract_via_share_page(self, url)
            except ExtractorError:
                raise
            except Exception as fb_err:
                self.report_warning(f"分享页解析失败：{fb_err}")
                raise orig_err

    DouyinIE._real_extract = patched_extract
