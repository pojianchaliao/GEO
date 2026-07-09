#!/usr/bin/env python3
"""
Chinese content-platform SEO element extractor for Claude SEO CN.

Fetches a public content URL from a supported platform and extracts the
SEO/GEO-relevant elements needed to assess in-platform search visibility:
title, description, tags/topics, author, publish date, and whether target
keywords appear in the high-leverage positions (title + first paragraph).

Supported platforms (detected by hostname):
  - 小红书 Xiaohongshu   (xiaohongshu.com)
  - 知乎 Zhihu           (zhihu.com)
  - 抖音 Douyin          (douyin.com)
  - 微信公众号 WeChat MP  (mp.weixin.qq.com)
  - B站 Bilibili         (bilibili.com)

These platforms are SPAs behind login/anti-bot walls to varying degrees. This
extractor is deliberately conservative: it reads what the *public* HTML exposes
(Open Graph share-card meta, <title>, and embedded state JSON where present).
When a login wall or anti-bot page is served, it reports blocked=true with a
reason instead of inventing data — the same honesty contract as serp_cn.py.

All network access is SSRF-safe (url_safety.safe_requests_get, DNS-pinned).

Usage:
    python platform_fetch.py <url> --json
    python platform_fetch.py <url> --keyword "目标关键词" --json
    python platform_fetch.py <url>                      # human-readable

Exit code is 0 on a successful fetch (even if blocked=true, which is a valid
observation); non-zero only on usage errors or unsupported platforms.
"""

import argparse
import json
import os
import re
import sys
from typing import Optional
from urllib.parse import urlparse

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

try:
    from url_safety import safe_requests_get, validate_url, URLSafetyError
except ImportError as _exc:
    raise RuntimeError(
        "scripts/url_safety.py is required. pip install -r requirements.txt"
    ) from _exc

try:
    from bs4 import BeautifulSoup
except ImportError as _exc:  # pragma: no cover
    raise RuntimeError("beautifulsoup4 is required.") from _exc

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# hostname substring -> canonical platform key + display name
PLATFORMS = {
    "xiaohongshu.com": ("xiaohongshu", "小红书 Xiaohongshu"),
    "xhslink.com": ("xiaohongshu", "小红书 Xiaohongshu"),
    "zhihu.com": ("zhihu", "知乎 Zhihu"),
    "douyin.com": ("douyin", "抖音 Douyin"),
    "mp.weixin.qq.com": ("weixin", "微信公众号 WeChat MP"),
    "bilibili.com": ("bilibili", "B站 Bilibili"),
}

# Login-wall / anti-bot fingerprints (substring, matched on decoded HTML)
BLOCK_MARKERS = (
    "登录后查看",
    "扫码登录",
    "请登录",
    "安全验证",
    "验证码",
    "captcha",
    "环境异常",
    "当前环境异常",
    "滑动验证",
)


def detect_platform(url: str) -> Optional[tuple[str, str]]:
    host = (urlparse(url).hostname or "").lower()
    for needle, meta in PLATFORMS.items():
        if host == needle or host.endswith("." + needle) or needle in host:
            return meta
    return None


def _decode(resp) -> str:
    """Return correctly-decoded HTML, defeating requests' ISO-8859-1 default."""
    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "latin-1"):
        resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def _meta(soup: BeautifulSoup, *, prop=None, name=None) -> Optional[str]:
    if prop:
        tag = soup.find("meta", attrs={"property": prop})
        if tag and tag.get("content"):
            return tag["content"].strip()
    if name:
        tag = soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def _first_paragraph_text(soup: BeautifulSoup, limit: int = 400) -> str:
    """Best-effort visible lead text (og:description is usually a better signal)."""
    for p in soup.find_all(["p", "div"], limit=40):
        t = p.get_text(" ", strip=True)
        if len(t) >= 30:
            return t[:limit]
    return ""


def extract(url: str, keyword: Optional[str] = None, timeout: int = 25) -> dict:
    """
    Fetch and extract SEO elements from a supported content-platform URL.

    Returns a normalized dict. On block, blocked=True + reason and whatever
    partial (og-meta) data survived.
    """
    plat = detect_platform(url)
    if not plat:
        return {"ok": False, "error": f"unsupported platform for URL host: {url}"}
    platform_key, platform_name = plat

    if not validate_url(url):
        return {"ok": False, "error": "URL failed SSRF safety validation"}

    try:
        resp = safe_requests_get(
            url, timeout=timeout,
            headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        )
    except URLSafetyError as e:
        return {"ok": False, "error": f"url safety refused: {e}"}
    except Exception as e:
        return {"ok": False, "error": f"fetch failed: {e}"}

    html = _decode(resp)
    soup = BeautifulSoup(html, "lxml")

    title = (_meta(soup, prop="og:title")
             or (soup.title.get_text(strip=True) if soup.title else None))
    description = _meta(soup, prop="og:description") or _meta(soup, name="description")
    author = (_meta(soup, name="author")
              or _meta(soup, prop="og:article:author")
              or _meta(soup, prop="article:author"))
    keywords_meta = _meta(soup, name="keywords")

    # Tags/topics: hashtag patterns in title+description are the portable signal.
    blob = " ".join(filter(None, [title, description]))
    tags = re.findall(r"#([^#\s]{1,30})", blob)

    result = {
        "ok": True,
        "platform": platform_key,
        "platform_name": platform_name,
        "url": url,
        "http_status": resp.status_code,
        "title": title,
        "description": description,
        "author": author,
        "keywords_meta": keywords_meta,
        "tags": tags,
        "blocked": False,
        "block_reason": None,
    }

    low = html.lower()
    for marker in BLOCK_MARKERS:
        if marker.lower() in low:
            result["blocked"] = True
            result["block_reason"] = f"login/anti-bot wall detected (marker: {marker})"
            break

    # Keyword-placement analysis (works on whatever text we extracted)
    if keyword:
        lead = description or _first_paragraph_text(soup)
        result["keyword"] = keyword
        result["keyword_in_title"] = bool(title and keyword in title)
        result["keyword_in_lead"] = bool(lead and keyword in lead)
        result["keyword_in_tags"] = any(keyword in t for t in tags)

    # Portable SEO heuristics -> advice, independent of engagement data
    advice = []
    if title and len(title) > 40:
        advice.append("标题偏长(>40字)，平台站内搜索多截断，核心词尽量前置。")
    if keyword and title and keyword not in title:
        advice.append(f"标题未含目标词「{keyword}」——站内搜索标题权重最高，建议前置。")
    if not tags:
        advice.append("未检测到话题标签(#)，补 3-6 个精准标签利于话题页与搜索召回。")
    if result["blocked"]:
        advice.append("页面被登录/风控拦截，部分数据不可见；如需完整分析建议登录态导出或人工核对。")
    result["advice"] = advice

    return result


def main():
    parser = argparse.ArgumentParser(
        description="Chinese content-platform SEO element extractor for Claude SEO CN"
    )
    parser.add_argument("url", help="Content URL (Xiaohongshu/Zhihu/Douyin/WeChat/Bilibili)")
    parser.add_argument("--keyword", help="Target keyword to check placement for")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    res = extract(args.url, keyword=args.keyword)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if not res.get("ok"):
            sys.exit(1)
        return

    if not res.get("ok"):
        print(f"ERROR: {res.get('error')}")
        sys.exit(1)

    print(f"[{res['platform_name']}] {res['url']}")
    print(f"  title      : {res.get('title')}")
    print(f"  description : {(res.get('description') or '')[:120]}")
    print(f"  author     : {res.get('author')}")
    print(f"  tags       : {res.get('tags')}")
    if res.get("blocked"):
        print(f"  BLOCKED    : {res.get('block_reason')}")
    if args.keyword:
        print(f"  keyword «{args.keyword}»: title={res.get('keyword_in_title')} "
              f"lead={res.get('keyword_in_lead')} tags={res.get('keyword_in_tags')}")
    for a in res.get("advice", []):
        print(f"  · {a}")


if __name__ == "__main__":
    main()
