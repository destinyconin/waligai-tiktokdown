"""Automatic Edge Cookies synchronization, Netscape cookies.txt storage, and site stats.

Supports three official, documented sources merged into a single persistent Netscape cookie file:
1. Built-in Microsoft Edge WebView2 profile via CoreWebView2.CookieManager.GetCookiesAsync("")
   (works even while desktop Edge is open, supports HttpOnly & Secure cookies, persists across runs).
2. System Microsoft Edge browser via yt-dlp's own extract_cookies_from_browser("edge")
   (when desktop Edge is closed and readable via standard Windows DPAPI).
3. Manual Netscape cookies.txt import merged cleanly without overwriting other platforms.
"""
from __future__ import annotations

import email.utils
import http.cookiejar
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .storage import app_data_dir

PLATFORM_DOMAINS: list[tuple[str, str, tuple[str, ...], str]] = [
    ("douyin", "抖音", ("douyin.com", "iesdouyin.com", "bytedance.com"), "https://www.douyin.com/"),
    ("bilibili", "B站", ("bilibili.com", "bilivideo.com"), "https://www.bilibili.com/"),
    ("youtube", "YouTube", ("youtube.com", "google.com"), "https://www.youtube.com/"),
    ("xiaohongshu", "小红书", ("xiaohongshu.com", "xhscdn.com"), "https://www.xiaohongshu.com/"),
    ("instagram", "Instagram", ("instagram.com",), "https://www.instagram.com/"),
    ("tiktok", "TikTok", ("tiktok.com",), "https://www.tiktok.com/"),
]


def edge_cookies_path() -> Path:
    return app_data_dir() / "edge_cookies.txt"


def edge_meta_path() -> Path:
    return app_data_dir() / "edge_cookies_meta.json"


def _cookie_key(c: http.cookiejar.Cookie) -> tuple[str, str, str]:
    return (c.domain.lower(), c.path or "/", c.name)


def _load_existing_jar(path: Path) -> dict[tuple[str, str, str], http.cookiejar.Cookie]:
    cookies: dict[tuple[str, str, str], http.cookiejar.Cookie] = {}
    if not path.is_file():
        return cookies
    jar = http.cookiejar.MozillaCookieJar(str(path))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
        for ck in jar:
            cookies[_cookie_key(ck)] = ck
    except Exception:
        pass
    return cookies


def _make_cookie(item: dict[str, Any]) -> http.cookiejar.Cookie | None:
    name = str(item.get("name") or "").strip()
    domain = str(item.get("domain") or "").strip()
    if not name or not domain:
        return None
    value = str(item.get("value") or "")
    path = str(item.get("path") or "/")
    secure = bool(item.get("secure", False))
    httponly = bool(item.get("httponly", False))
    exp = item.get("expires")
    if isinstance(exp, str) and exp:
        try:
            exp = int(email.utils.parsedate_to_datetime(exp).timestamp())
        except Exception:
            exp = None
    if isinstance(exp, (int, float)):
        exp = int(exp) if exp > 0 else None
    else:
        exp = None

    return http.cookiejar.Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=True,
        domain_initial_dot=domain.startswith("."),
        path=path,
        path_specified=True,
        secure=secure,
        expires=exp,
        discard=exp is None,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": None} if httponly else {},
        rfc2109=False,
    )


def _save_cookie_map(cookies: dict[tuple[str, str, str], http.cookiejar.Cookie], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    jar = http.cookiejar.MozillaCookieJar(str(path))
    for ck in cookies.values():
        jar.set_cookie(ck)
    tmp = path.with_suffix(".txt.tmp")
    jar.save(filename=str(tmp), ignore_discard=True, ignore_expires=True)
    tmp.replace(path)
    return len(cookies)


def compute_cookie_summary(
    cookies: dict[tuple[str, str, str], http.cookiejar.Cookie] | None = None,
    source: str = "",
) -> dict[str, Any]:
    path = edge_cookies_path()
    if cookies is None:
        cookies = _load_existing_jar(path)

    meta: dict[str, Any] = {}
    if edge_meta_path().is_file():
        try:
            meta = json.loads(edge_meta_path().read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    platforms: list[dict[str, Any]] = []
    for key, label, suffixes, home_url in PLATFORM_DOMAINS:
        matched = [
            ck for ck in cookies.values()
            if any(ck.domain.lower().lstrip(".").endswith(suf) for suf in suffixes)
        ]
        has_douyin_fresh = (
            key == "douyin"
            and any(ck.name in ("s_v_web_id", "sessionid", "sessionid_ss", "ttwid") for ck in matched)
        )
        has_douyin_sv = key == "douyin" and any(ck.name == "s_v_web_id" for ck in matched)
        platforms.append({
            "key": key,
            "label": label,
            "url": home_url,
            "count": len(matched),
            "ready": (len(matched) > 0) if key != "douyin" else (has_douyin_sv or len(matched) >= 6),
            "has_token": has_douyin_fresh if key == "douyin" else len(matched) > 0,
        })

    return {
        "exists": path.is_file() and len(cookies) > 0,
        "path": str(path),
        "total": len(cookies),
        "last_sync": meta.get("last_sync", 0),
        "last_source": source or meta.get("last_source", ""),
        "platforms": platforms,
    }


def _write_meta(total: int, source: str) -> None:
    try:
        edge_meta_path().write_text(
            json.dumps({"last_sync": int(time.time()), "last_source": source, "total": total}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def merge_and_save_cookies(new_cookies: list[http.cookiejar.Cookie], source: str) -> dict[str, Any]:
    path = edge_cookies_path()
    merged = _load_existing_jar(path)
    added_or_updated = 0
    for ck in new_cookies:
        if ck is None:
            continue
        merged[_cookie_key(ck)] = ck
        added_or_updated += 1
    total = _save_cookie_map(merged, path)
    _write_meta(total, source)
    summary = compute_cookie_summary(merged, source=source)
    summary["synced_count"] = added_or_updated
    return summary


def clear_synced_cookies() -> dict[str, Any]:
    for p in (edge_cookies_path(), edge_meta_path()):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
    return compute_cookie_summary({})


_WV_LOCK = threading.Lock()


def read_all_webview2_cookies(window: Any, timeout: float = 6.0) -> list[http.cookiejar.Cookie]:
    """Use official Microsoft CoreWebView2.CookieManager.GetCookiesAsync('') to read all cookies.

    Uses non-blocking BeginInvoke so background threads can never deadlock the WinForms UI thread.
    """
    if sys.platform != "win32" or window is None:
        return []
    try:
        from System import Action, Func, Type
        from System.Collections.Generic import List
        from System.Globalization import CultureInfo
        from System.Threading.Tasks import Task
        from Microsoft.Web.WebView2.Core import CoreWebView2Cookie
    except Exception:
        return []

    with _WV_LOCK:
        try:
            form = window.gui.BrowserView.instances.get(window.uid)
            if not form or not getattr(form, "browser", None):
                return []
            ec = form.browser
            wv = getattr(ec, "webview", None)
            if wv is None or wv.IsDisposed:
                return []
        except Exception:
            return []

        sem = threading.Semaphore(0)
        parsed_dicts: list[dict[str, Any]] = []

        def parse_items(items: list[Any]) -> None:
            try:
                for c in items:
                    exp_ts = None
                    try:
                        if 1970 < c.Expires.Year < 9000:
                            r_str = c.Expires.ToString("r", CultureInfo.GetCultureInfo("en-US"))
                            exp_ts = int(email.utils.parsedate_to_datetime(r_str).timestamp())
                    except Exception:
                        exp_ts = None
                    parsed_dicts.append({
                        "name": str(c.Name),
                        "value": str(c.Value),
                        "domain": str(c.Domain),
                        "path": str(c.Path) or "/",
                        "expires": exp_ts,
                        "secure": bool(c.IsSecure),
                        "httponly": bool(c.IsHttpOnly),
                    })
            finally:
                sem.release()

        def on_done(task: Any) -> None:
            items: list[Any] = []
            try:
                if not task.IsFaulted and not task.IsCanceled:
                    for c in task.Result:
                        items.append(c)
            except Exception:
                pass
            try:
                if wv.InvokeRequired:
                    wv.BeginInvoke(Func[Type](lambda: parse_items(items)))
                else:
                    parse_items(items)
            except Exception:
                sem.release()

        def start_on_ui() -> None:
            try:
                if wv.IsDisposed or wv.CoreWebView2 is None:
                    sem.release()
                    return
                wv.CoreWebView2.CookieManager.GetCookiesAsync("").ContinueWith(
                    Action[Task[List[CoreWebView2Cookie]]](on_done),
                    ec.syncContextTaskScheduler,
                )
            except Exception:
                sem.release()

        try:
            if not wv.InvokeRequired:
                # Never block the WinForms UI thread waiting on a Task scheduled back to it
                return []
            wv.BeginInvoke(Func[Type](start_on_ui))
        except Exception:
            return []

        if not sem.acquire(timeout=timeout):
            return []

    out: list[http.cookiejar.Cookie] = []
    for d in parsed_dicts:
        ck = _make_cookie(d)
        if ck is not None:
            out.append(ck)
    return out


def sync_from_webview2(window: Any) -> dict[str, Any]:
    cookies = read_all_webview2_cookies(window)
    if not cookies:
        summary = compute_cookie_summary()
        summary["ok"] = True
        summary["synced_count"] = 0
        return summary
    summary = merge_and_save_cookies(cookies, source="内置 Edge 浏览器")
    summary["ok"] = True
    return summary


def sync_from_system_edge() -> dict[str, Any]:
    """Attempt official yt-dlp Edge cookie extraction (works when desktop Edge is closed & DPAPI-readable)."""
    import yt_dlp.cookies as ydl_cookies

    try:
        jar = ydl_cookies.extract_cookies_from_browser("edge")
        cookies = list(jar)
        if not cookies:
            return {
                "ok": False,
                "reason": "empty",
                "error": "未从系统 Edge 读取到可解密的 Cookie（新版 Edge 127+ 默认启用了 Windows App-Bound 加密保护）。请使用下方「打开内置 Edge 同步」功能，同款 Edge 内核无需关闭浏览器即可自动同步保存。",
                "summary": compute_cookie_summary(),
            }
        summary = merge_and_save_cookies(cookies, source="系统 Edge 浏览器")
        summary["ok"] = True
        return summary
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "could not copy" in low or "locked" in low or "permission" in low:
            hint = "系统 Edge 正在运行并锁定了 Cookie 数据库文件。你可以先彻底关闭系统 Edge 后重试，或者直接点下方「打开内置 Edge 同步」（无需关闭外部 Edge，随时自动同步保存）。"
        elif "dpapi" in low or "decrypt" in low or "v20" in low:
            hint = "新版系统 Edge 启用了 Windows App-Bound 加密机制，外部程序无法直接解密其数据库。请直接点击下方「打开内置 Edge 同步」登录/浏览目标站点，即可稳定自动同步并长期保存。"
        else:
            hint = f"无法直接读取系统 Edge：{msg}"
        return {
            "ok": False,
            "reason": "locked_or_encrypted",
            "error": hint,
            "raw_error": msg,
            "summary": compute_cookie_summary(),
        }


def import_netscape_file(src_path: str) -> dict[str, Any]:
    p = Path(src_path)
    if not p.is_file():
        return {"ok": False, "error": "所选 cookies.txt 文件不存在"}
    jar = http.cookiejar.MozillaCookieJar(str(p))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
        cookies = list(jar)
    except Exception as e:
        return {"ok": False, "error": f"cookies.txt 格式无效：{e}"}
    if not cookies:
        return {"ok": False, "error": "该文件中未解析到任何有效 Cookie"}
    summary = merge_and_save_cookies(cookies, source=f"导入文件 ({p.name})")
    summary["ok"] = True
    return summary
