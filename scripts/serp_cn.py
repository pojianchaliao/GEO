#!/usr/bin/env python3
"""
Chinese search-engine SERP scraper for Claude SEO CN.

Covers engines that have NO official ranking API: Baidu, 360 (so.com),
Sogou, and Shenma (神马, mobile). Two capabilities:

  1. rank      — find the position of a target domain for a keyword
  2. site-count — estimate index coverage via the `site:` operator

All network access goes through url_safety.safe_requests_get (DNS-pinned,
SSRF-safe). This is best-effort HTML scraping: these engines actively
rate-limit and may serve anti-bot interstitials or personalized/localized
results, so treat positions as directional, not authoritative. When an engine
returns a challenge page, the result is reported with ok=false and a reason
rather than a fabricated rank.

Because results are scraped, selectors can drift when an engine changes its
markup. Each engine parser is isolated so one breaking does not affect others.

Usage:
    python serp_cn.py rank --engine baidu --keyword "关键词" --domain example.com
    python serp_cn.py rank --engine all   --keyword "关键词" --domain example.com --json
    python serp_cn.py site-count --engine baidu --domain example.com --json

Exit code is 0 even when a rank is not found (that is a valid answer);
non-zero only on usage errors.
"""

import argparse
import json
import os
import re
import sys
import time
from typing import Optional
from urllib.parse import quote, urlparse

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

try:
    from url_safety import safe_requests_get, URLSafetyError
except ImportError as _exc:
    raise RuntimeError(
        "scripts/url_safety.py is required. pip install -r requirements.txt"
    ) from _exc

try:
    from bs4 import BeautifulSoup
except ImportError as _exc:  # pragma: no cover
    raise RuntimeError("beautifulsoup4 is required. pip install -r requirements.txt") from _exc

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Per-engine SERP URL builders. {kw} = url-encoded query, {n} = results/page.
ENGINE_SEARCH = {
    "baidu": "https://www.baidu.com/s?wd={kw}&rn={n}",
    "360": "https://www.so.com/s?q={kw}&rn={n}",
    "sogou": "https://www.sogou.com/web?query={kw}",
    "shenma": "https://m.sm.cn/s?q={kw}",  # Shenma is mobile-first
}

# Anti-bot / challenge fingerprints per engine (substring match, lowercased).
CHALLENGE_MARKERS = (
    "百度安全验证",
    "安全验证",
    "网络不给力",
    "请输入验证码",
    "captcha",
    "wappass.baidu.com",
    "反爬",
    "百度一下，你就知道",  # bare Baidu homepage served on bot rejection
)


def _fetch(url: str, timeout: int = 20) -> tuple[Optional[str], Optional[str]]:
    """Return (html, error). Uses SSRF-safe DNS-pinned GET."""
    try:
        resp = safe_requests_get(
            url, timeout=timeout, headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"}
        )
    except URLSafetyError as e:
        return None, f"url safety refused: {e}"
    except Exception as e:  # network / DNS / proxy
        return None, f"fetch failed: {e}"
    if resp.status_code != 200:
        return None, f"http {resp.status_code}"
    # Chinese engines often omit charset in the header, so requests defaults to
    # ISO-8859-1 and mojibakes the body — which silently breaks both the
    # anti-bot marker check and result parsing. Force a sane decode.
    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "latin-1"):
        resp.encoding = resp.apparent_encoding or "utf-8"
    html = resp.text
    low = html.lower()
    for marker in CHALLENGE_MARKERS:
        if marker.lower() in low:
            return None, f"anti-bot challenge detected (marker: {marker})"
    return html, None


def _extract_result_hosts(engine: str, html: str) -> list[str]:
    """
    Extract the ordered list of result destination hostnames from a SERP.

    Chinese engines wrap outbound links in redirectors (baidu: /link?url=,
    so.com: index redirects) and often show the *display* URL in a cite/span
    with the real host. We prefer visible cite/display hosts which reliably
    carry the destination domain even behind a redirector.
    """
    soup = BeautifulSoup(html, "lxml")
    hosts: list[str] = []

    # Strategy: engine-specific containers, fall back to visible cite text.
    candidates = []
    if engine == "baidu":
        candidates = soup.select("div.result, div.c-container, div[class*='result']")
    elif engine == "360":
        candidates = soup.select("li.res-list, div.res-list, ul#m-result li")
    elif engine == "sogou":
        candidates = soup.select("div.vrwrap, div.rb, div.results div")
    elif engine == "shenma":
        candidates = soup.select("div, li")

    for node in candidates:
        cite = node.find("cite") or node.find(class_=re.compile("cite|url|source|link", re.I))
        text = (cite.get_text(" ", strip=True) if cite else "")
        host = _host_from_display(text)
        if not host:
            a = node.find("a", href=True)
            if a:
                host = urlparse(a["href"]).hostname or ""
        if host:
            hosts.append(host.lower())

    # Fallback: scan all cite tags in document order.
    if not hosts:
        for cite in soup.find_all("cite"):
            host = _host_from_display(cite.get_text(" ", strip=True))
            if host:
                hosts.append(host.lower())
    return hosts


def _host_from_display(text: str) -> str:
    """Pull a hostname out of a display/cite string like 'example.com/path 2天前'."""
    if not text:
        return ""
    m = re.search(r"([a-z0-9.-]+\.[a-z]{2,})(?:/|\s|$)", text, re.I)
    return m.group(1).lower() if m else ""


def _domain_matches(target: str, host: str) -> bool:
    """True if host is target domain or a subdomain of it."""
    target = target.lower().lstrip(".")
    if target.startswith("www."):
        target = target[4:]
    host = host.lower()
    return host == target or host.endswith("." + target) or host == "www." + target


def rank(engine: str, keyword: str, domain: str, pages: int = 1, per_page: int = 10) -> dict:
    """
    Find the first SERP position of `domain` for `keyword` on `engine`.

    Returns dict with: engine, keyword, domain, found(bool), position(int|None),
    scanned(int), ok(bool), error(str|None).
    """
    tmpl = ENGINE_SEARCH.get(engine)
    if not tmpl:
        return {"engine": engine, "ok": False, "error": f"unsupported engine: {engine}"}

    url = tmpl.format(kw=quote(keyword), n=per_page)
    html, err = _fetch(url)
    if err:
        return {
            "engine": engine, "keyword": keyword, "domain": domain,
            "found": False, "position": None, "scanned": 0, "ok": False, "error": err,
        }

    hosts = _extract_result_hosts(engine, html)
    position = None
    for i, host in enumerate(hosts, start=1):
        if _domain_matches(domain, host):
            position = i
            break

    return {
        "engine": engine, "keyword": keyword, "domain": domain,
        "found": position is not None, "position": position,
        "scanned": len(hosts), "ok": True, "error": None,
    }


def site_count(engine: str, domain: str) -> dict:
    """
    Estimate index coverage via `site:domain`. Parses the engine's
    'about N results' line. Scraped estimates are coarse — Baidu in
    particular rounds heavily — so this is a trend signal, not an exact count.
    """
    tmpl = ENGINE_SEARCH.get(engine)
    if not tmpl:
        return {"engine": engine, "ok": False, "error": f"unsupported engine: {engine}"}

    url = tmpl.format(kw=quote(f"site:{domain}"), n=10)
    html, err = _fetch(url)
    if err:
        return {"engine": engine, "domain": domain, "ok": False, "error": err, "count": None}

    count = None
    # Baidu: "百度为您找到相关结果约123,000个"; 360/sogou similar "约123,000条"
    m = re.search(r"(?:约|找到)[^\d]{0,12}([\d,，]{1,15})\s*(?:个|条|results)", html)
    if m:
        count = int(re.sub(r"[,，]", "", m.group(1)))
    return {"engine": engine, "domain": domain, "ok": True, "count": count, "error": None}


def _run_all(func, engines, **kwargs) -> list[dict]:
    out = []
    for e in engines:
        out.append(func(engine=e, **kwargs))
        time.sleep(1.5)  # be polite; reduce rate-limit risk
    return out


def main():
    parser = argparse.ArgumentParser(description="Chinese SERP scraper for Claude SEO CN")
    sub = parser.add_subparsers(dest="command", required=True)

    engines = list(ENGINE_SEARCH.keys())

    p_rank = sub.add_parser("rank", help="Find domain position for a keyword")
    p_rank.add_argument("--engine", default="baidu", choices=engines + ["all"])
    p_rank.add_argument("--keyword", required=True)
    p_rank.add_argument("--domain", required=True)
    p_rank.add_argument("--per-page", type=int, default=10)
    p_rank.add_argument("--json", action="store_true")

    p_sc = sub.add_parser("site-count", help="Estimate index coverage via site:")
    p_sc.add_argument("--engine", default="baidu", choices=engines + ["all"])
    p_sc.add_argument("--domain", required=True)
    p_sc.add_argument("--json", action="store_true")

    args = parser.parse_args()

    if args.command == "rank":
        targets = engines if args.engine == "all" else [args.engine]
        results = _run_all(rank, targets, keyword=args.keyword, domain=args.domain,
                           per_page=args.per_page) if len(targets) > 1 else \
                  [rank(targets[0], args.keyword, args.domain, per_page=args.per_page)]
        _emit(results, args.json, kind="rank")

    elif args.command == "site-count":
        targets = engines if args.engine == "all" else [args.engine]
        results = _run_all(site_count, targets, domain=args.domain) if len(targets) > 1 else \
                  [site_count(targets[0], args.domain)]
        _emit(results, args.json, kind="site-count")


def _emit(results, as_json, kind):
    if as_json:
        print(json.dumps({"status": "success", "results": results}, indent=2, ensure_ascii=False))
        return
    for r in results:
        if not r.get("ok"):
            print(f"  [{r['engine']}] ERROR: {r.get('error')}")
            continue
        if kind == "rank":
            if r["found"]:
                print(f"  [{r['engine']}] rank #{r['position']} (scanned {r['scanned']})")
            else:
                print(f"  [{r['engine']}] not found in top {r['scanned']} results")
        else:
            print(f"  [{r['engine']}] site: ~{r['count']} indexed pages")


if __name__ == "__main__":
    main()
