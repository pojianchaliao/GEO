#!/usr/bin/env python3
"""
Baidu Search Resource Platform (百度搜索资源平台) link submission for Claude SEO CN.

Implements 主动推送 (active push / fast indexing) via the documented
link-submit API:

    POST http://data.zz.baidu.com/urls?site=<SITE>&token=<TOKEN>
    Content-Type: text/plain
    Body: one URL per line

    Response JSON: {"success": n, "remain": n,
                    "not_same_site": [...], "not_valid": [...]}

`success`  = URLs accepted this call
`remain`   = remaining daily push quota
`not_same_site` = URLs rejected because they are not under the verified site
`not_valid`     = malformed URLs

The Baidu endpoint host (data.zz.baidu.com) is a fixed, trusted constant — it
is NOT user-supplied — so the request target itself is not an SSRF vector. We
still validate every *pushed* URL with url_safety.validate_url for hygiene and
to catch typos before they burn quota.

Note on 收录/索引量 (index coverage): Baidu does not expose a clean public API
for index-amount queries (the number shown in 站长平台 requires a logged-in
session). Use `scripts/serp_cn.py site-count --engine baidu <domain>` for a
`site:` operator estimate instead.

Usage:
    # Push URLs (reads from --urls, --file, or stdin)
    python baidu_zhanzhang.py push --urls https://a.com/1 https://a.com/2
    python baidu_zhanzhang.py push --file urls.txt
    cat urls.txt | python baidu_zhanzhang.py push

    # Validate config + show what would be sent, without consuming quota
    python baidu_zhanzhang.py push --file urls.txt --dry-run

    # JSON output for the seo-baidu agent
    python baidu_zhanzhang.py push --file urls.txt --json

Site/token come from baidu_auth (config file or env). Override per-call with
--site / --token.
"""

import argparse
import json
import os
import sys
from typing import List, Optional

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

try:
    from url_safety import validate_url
except ImportError as _exc:
    raise RuntimeError(
        "scripts/url_safety.py is required. pip install -r requirements.txt"
    ) from _exc

from baidu_auth import get_baidu_credentials

try:
    import requests
except ImportError as _exc:  # pragma: no cover
    raise RuntimeError("requests is required. pip install -r requirements.txt") from _exc

PUSH_ENDPOINT = "http://data.zz.baidu.com/urls"


def read_urls(args) -> List[str]:
    """Collect URLs from --urls, --file, or stdin (in that precedence)."""
    urls: List[str] = []
    if args.urls:
        urls.extend(args.urls)
    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            urls.extend(line.strip() for line in f if line.strip())
    if not urls and not sys.stdin.isatty():
        urls.extend(line.strip() for line in sys.stdin if line.strip())
    # De-dupe, preserve order
    seen = set()
    deduped = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            deduped.append(u)
    return deduped


def partition_urls(urls: List[str], site: str) -> tuple[List[str], List[str], List[str]]:
    """
    Split URLs into (valid_same_site, wrong_site, unsafe) before pushing.

    Mirrors Baidu's own server-side checks so we can warn the user locally and
    avoid wasting daily quota on URLs Baidu will reject anyway.
    """
    valid, wrong_site, unsafe = [], [], []
    # Normalize site host for same-site comparison
    from urllib.parse import urlparse

    site_host = urlparse(site).hostname or ""
    # Baidu treats www and apex as same site; compare registrable-ish suffix
    site_key = site_host[4:] if site_host.startswith("www.") else site_host

    for u in urls:
        if not validate_url(u):
            unsafe.append(u)
            continue
        host = urlparse(u).hostname or ""
        host_key = host[4:] if host.startswith("www.") else host
        same_site = bool(site_key) and (
            host_key == site_key or host_key.endswith("." + site_key)
        )
        if same_site:
            valid.append(u)
        else:
            wrong_site.append(u)
    return valid, wrong_site, unsafe


def push(urls: List[str], site: str, token: str, timeout: int = 30) -> dict:
    """
    POST the URL list to Baidu's link-submit API. Returns the parsed response
    plus an 'ok' flag. Raises no network exceptions to the caller — they are
    captured into the returned dict so the CLI/agent can report cleanly.
    """
    body = "\n".join(urls).encode("utf-8")
    params = {"site": site, "token": token}
    headers = {"Content-Type": "text/plain"}
    try:
        resp = requests.post(
            PUSH_ENDPOINT, params=params, data=body, headers=headers, timeout=timeout
        )
    except requests.RequestException as e:
        return {"ok": False, "error": f"network error: {e}"}

    result = {"ok": resp.status_code == 200, "http_status": resp.status_code}
    try:
        result.update(resp.json())
    except ValueError:
        result["ok"] = False
        result["error"] = f"non-JSON response: {resp.text[:300]}"
    # Baidu returns {"error":..., "message":...} on auth/site errors
    if "error" in result and "success" not in result:
        result["ok"] = False
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Baidu link submission (主动推送) for Claude SEO CN"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_push = sub.add_parser("push", help="Push URLs to Baidu for fast indexing")
    p_push.add_argument("--urls", nargs="*", help="URLs to push (space separated)")
    p_push.add_argument("--file", help="File with one URL per line")
    p_push.add_argument("--site", help="Override verified site root (else from config)")
    p_push.add_argument("--token", help="Override push token (else from config)")
    p_push.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate + partition URLs and show what would be sent; no network call",
    )
    p_push.add_argument("--json", action="store_true", help="JSON output")

    args = parser.parse_args()

    if args.command == "push":
        cfg_site, cfg_token = get_baidu_credentials()
        site = args.site or cfg_site
        token = args.token or cfg_token

        if not site or not token:
            msg = (
                "Baidu site/token not configured. Run "
                "`python scripts/baidu_auth.py --setup`."
            )
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if args.json else msg)
            sys.exit(1)

        if not validate_url(site):
            msg = f"Configured baidu_site {site!r} failed URL safety validation."
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if args.json else msg)
            sys.exit(1)

        urls = read_urls(args)
        if not urls:
            msg = "No URLs provided. Use --urls, --file, or pipe via stdin."
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if args.json else msg)
            sys.exit(1)

        valid, wrong_site, unsafe = partition_urls(urls, site)

        summary = {
            "site": site,
            "total_input": len(urls),
            "will_push": len(valid),
            "skipped_wrong_site": wrong_site,
            "skipped_unsafe": unsafe,
        }

        if args.dry_run:
            summary["ok"] = True
            summary["dry_run"] = True
            summary["push_preview"] = valid[:20]
            if args.json:
                print(json.dumps(summary, indent=2, ensure_ascii=False))
            else:
                print(f"[DRY RUN] site={site}")
                print(f"  would push : {len(valid)}")
                print(f"  wrong-site : {len(wrong_site)} {wrong_site[:3]}")
                print(f"  unsafe     : {len(unsafe)} {unsafe[:3]}")
            return

        if not valid:
            summary["ok"] = False
            summary["error"] = "No valid same-site URLs to push after filtering."
            print(json.dumps(summary, indent=2, ensure_ascii=False) if args.json else summary["error"])
            sys.exit(1)

        result = push(valid, site, token)
        result["_local_summary"] = summary

        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            if result.get("ok"):
                print(f"Pushed {result.get('success', '?')} URL(s). "
                      f"Remaining daily quota: {result.get('remain', '?')}")
                if result.get("not_same_site"):
                    print(f"  Baidu rejected (not same site): {result['not_same_site']}")
                if result.get("not_valid"):
                    print(f"  Baidu rejected (not valid): {result['not_valid']}")
            else:
                print(f"Push failed: {result.get('error') or result.get('message') or result}")
                sys.exit(1)


if __name__ == "__main__":
    main()
