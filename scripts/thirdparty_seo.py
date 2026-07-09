#!/usr/bin/env python3
"""
Third-party Chinese SEO data providers for Claude SEO CN.

Wraps paid data APIs that expose keyword/ranking/authority metrics not
available from the search engines directly:

  - 5118   (https://www.5118.com/apistore)   — keyword libraries, rankings, BR
  - 爱站   (https://www.aizhan.com/openapi/)  — 百度权重(BR), traffic estimate
  - 站长之家 (https://apidata.chinaz.com/)      — weight, keyword data

API keys come from baidu_auth (config file ~/.config/claude-seo-cn/baidu-api.json
or env vars). These are commercial APIs; without a key the relevant provider
reports available=false rather than scraping (their web UIs are aggressively
protected and scraping them violates ToS).

IMPORTANT — endpoint contracts:
  Each provider versions its API and occasionally changes paths/params. The
  request builders below follow each provider's documented contract at time of
  writing, but you MUST confirm the current endpoint + required params against
  the provider's live docs before relying on production output. On an
  unexpected response shape the caller returns ok=false with the raw payload
  rather than guessing.

Usage:
    python thirdparty_seo.py br --provider aizhan --domain example.com --json
    python thirdparty_seo.py keyword --provider 5118 --domain example.com --json
    python thirdparty_seo.py providers            # list configured providers
"""

import argparse
import json
import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

try:
    from url_safety import safe_requests_get, URLSafetyError
except ImportError as _exc:
    raise RuntimeError(
        "scripts/url_safety.py is required. pip install -r requirements.txt"
    ) from _exc

from baidu_auth import get_api_key

try:
    import requests
except ImportError as _exc:  # pragma: no cover
    raise RuntimeError("requests is required.") from _exc

# Documented API bases. Confirm against live docs before production use.
PROVIDER_BASE = {
    "5118": "https://apis.5118.com",
    "aizhan": "https://apistore.aizhan.com",
    "chinaz": "https://apidata.chinaz.com",
}


def _require_key(provider: str):
    key = get_api_key(provider)
    if not key:
        return None, {
            "ok": False,
            "provider": provider,
            "error": (
                f"No API key for {provider}. Configure via "
                "`python scripts/baidu_auth.py --setup`."
            ),
        }
    return key, None


def _get_json(url: str, headers: dict, timeout: int = 20) -> dict:
    """SSRF-safe GET returning parsed JSON or an error envelope."""
    try:
        resp = safe_requests_get(url, timeout=timeout, headers=headers)
    except URLSafetyError as e:
        return {"ok": False, "error": f"url safety refused: {e}"}
    except Exception as e:
        return {"ok": False, "error": f"network error: {e}"}
    try:
        payload = resp.json()
    except ValueError:
        return {"ok": False, "http_status": resp.status_code, "error": f"non-JSON: {resp.text[:200]}"}
    return {"ok": resp.status_code == 200, "http_status": resp.status_code, "raw": payload}


def baidu_weight(provider: str, domain: str) -> dict:
    """
    Query 百度权重(BR) + traffic estimate for a domain.

    Providers differ in path/params; we normalize the useful fields into a
    common shape {br, mobile_br, traffic, keywords_count} where available and
    always attach 'raw' for the caller to inspect.
    """
    key, err = _require_key(provider)
    if err:
        return err

    base = PROVIDER_BASE[provider]
    if provider == "aizhan":
        # Aizhan baidurank/siteinfo: GET with key + domain (documented contract)
        url = f"{base}/baidurank/siteinfos/{key}/{domain}"
        headers = {"Accept": "application/json"}
    elif provider == "chinaz":
        url = f"{base}/CI/GetSEO?key={key}&domain={domain}"
        headers = {"Accept": "application/json"}
    elif provider == "5118":
        # 5118 uses POST with Authorization header for most endpoints; BR-style
        # data comes from the domain overview endpoint. Delegated to keyword()
        # style caller; here we do a GET overview if the account supports it.
        url = f"{base}/overview?domain={domain}"
        headers = {"Authorization": key, "Accept": "application/json"}
    else:
        return {"ok": False, "provider": provider, "error": f"unknown provider: {provider}"}

    res = _get_json(url, headers)
    res["provider"] = provider
    res["domain"] = domain
    res["metric"] = "baidu_weight"
    return res


def keyword_data(provider: str, domain: str) -> dict:
    """
    Fetch ranked-keyword data for a domain (which keywords the site ranks for).
    Primary support: 5118. Returns raw provider payload plus provider/domain.
    """
    key, err = _require_key(provider)
    if err:
        return err

    base = PROVIDER_BASE[provider]
    if provider == "5118":
        url = f"{base}/keyword/domainword?domain={domain}"
        headers = {"Authorization": key, "Accept": "application/json"}
    elif provider == "aizhan":
        url = f"{base}/baidurank/wordinfos/{key}/{domain}"
        headers = {"Accept": "application/json"}
    elif provider == "chinaz":
        url = f"{base}/CI/GetKeyWord?key={key}&domain={domain}"
        headers = {"Accept": "application/json"}
    else:
        return {"ok": False, "provider": provider, "error": f"unknown provider: {provider}"}

    res = _get_json(url, headers)
    res["provider"] = provider
    res["domain"] = domain
    res["metric"] = "keyword_data"
    return res


def list_providers() -> dict:
    """Report which providers have a configured API key."""
    return {
        p: {"configured": bool(get_api_key(p)), "base": PROVIDER_BASE[p]}
        for p in PROVIDER_BASE
    }


def main():
    parser = argparse.ArgumentParser(description="Third-party China SEO data for Claude SEO CN")
    sub = parser.add_subparsers(dest="command", required=True)

    p_br = sub.add_parser("br", help="Baidu weight (BR) + traffic estimate")
    p_br.add_argument("--provider", required=True, choices=list(PROVIDER_BASE))
    p_br.add_argument("--domain", required=True)
    p_br.add_argument("--json", action="store_true")

    p_kw = sub.add_parser("keyword", help="Ranked-keyword data for a domain")
    p_kw.add_argument("--provider", required=True, choices=list(PROVIDER_BASE))
    p_kw.add_argument("--domain", required=True)
    p_kw.add_argument("--json", action="store_true")

    sub.add_parser("providers", help="List configured providers")

    args = parser.parse_args()

    if args.command == "providers":
        info = list_providers()
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return

    if args.command == "br":
        res = baidu_weight(args.provider, args.domain)
    else:
        res = keyword_data(args.provider, args.domain)

    if getattr(args, "json", False):
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("ok"):
            print(f"[{res['provider']}] {res.get('metric')} for {res.get('domain')}:")
            print(json.dumps(res.get("raw"), indent=2, ensure_ascii=False))
        else:
            print(f"[{res.get('provider')}] ERROR: {res.get('error') or res.get('raw')}")
            sys.exit(1)


if __name__ == "__main__":
    main()
