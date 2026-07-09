#!/usr/bin/env python3
"""
China search-engine API credential management for Claude SEO CN.

Loads and validates credentials for:
  - Baidu Search Resource Platform (百度搜索资源平台 / 站长平台) link-submit token
  - Bing Webmaster Tools API (reused from backlinks_auth config)
  - Third-party SEO data providers: 5118 / 爱站(Aizhan) / 站长之家(Chinaz)

Supports config file and environment variable fallbacks, mirroring the
credential-tier pattern of the upstream google_auth.py / backlinks_auth.py.

Config file: ~/.config/claude-seo-cn/baidu-api.json

    {
      "baidu_site": "https://www.example.com",
      "baidu_token": "xxxxxxxxxxxxxxxx",
      "bing_api_key": "your-bing-api-key",
      "5118_api_key": "...",
      "aizhan_api_key": "...",
      "chinaz_api_key": "..."
    }

Usage:
    python baidu_auth.py --check                 # Check all credentials
    python baidu_auth.py --check baidu           # Check one service
    python baidu_auth.py --check --json          # JSON output
    python baidu_auth.py --tier                  # Detected credential tier
    python baidu_auth.py --setup                 # Setup instructions

Note: --check reports whether credentials are *configured*. It does not make
a live API call (a live Baidu push would consume the daily quota). Run the
relevant command script (baidu_zhanzhang.py / thirdparty_seo.py) for a live
permission/quota test.
"""

import argparse
import json
import os
import sys
from typing import Optional

# SSRF protection is mandatory for any script that may take a user URL.
_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
try:
    from url_safety import validate_url  # noqa: F401  (re-exported for callers)
except ImportError as _import_exc:
    raise RuntimeError(
        "scripts/url_safety.py is required for SSRF protection. "
        "Install with: pip install -r requirements.txt"
    ) from _import_exc

CONFIG_PATH = os.path.expanduser("~/.config/claude-seo-cn/baidu-api.json")

# service -> required auth type
SERVICE_AUTH = {
    "baidu": "site+token",
    "bing": "api_key",
    "5118": "api_key",
    "aizhan": "api_key",
    "chinaz": "api_key",
}

SERVICE_NAMES = {
    "baidu": "百度搜索资源平台 (Baidu Search Resource Platform)",
    "bing": "Bing Webmaster Tools API",
    "5118": "5118 大数据 API",
    "aizhan": "爱站 (Aizhan) API",
    "chinaz": "站长之家 (Chinaz) API",
}

# Which services have a real, documented public API (vs. scrape-only fallback)
SERVICE_HAS_OFFICIAL_API = {
    "baidu": True,
    "bing": True,
    "5118": True,
    "aizhan": True,
    "chinaz": True,
}


def load_config() -> dict:
    """
    Load configuration from the config file with environment-variable fallbacks.

    Returns a dict with keys: baidu_site, baidu_token, bing_api_key,
    5118_api_key, aizhan_api_key, chinaz_api_key.
    """
    config = {
        "baidu_site": None,
        "baidu_token": None,
        "bing_api_key": None,
        "5118_api_key": None,
        "aizhan_api_key": None,
        "chinaz_api_key": None,
    }

    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                file_config = json.load(f)
            for k, v in file_config.items():
                if v is not None and v != "":
                    config[k] = v
        except (json.JSONDecodeError, IOError) as e:
            print(f"Warning: Could not read config file: {e}", file=sys.stderr)

    # Environment-variable fallbacks
    env_map = {
        "baidu_site": "BAIDU_SITE",
        "baidu_token": "BAIDU_PUSH_TOKEN",
        "bing_api_key": "BING_WEBMASTER_API_KEY",
        "5118_api_key": "APIKEY_5118",
        "aizhan_api_key": "AIZHAN_API_KEY",
        "chinaz_api_key": "CHINAZ_API_KEY",
    }
    for cfg_key, env_key in env_map.items():
        if not config[cfg_key]:
            config[cfg_key] = os.environ.get(env_key)

    return config


def check_credentials(service: str) -> dict:
    """
    Validate that credentials for a specific service are configured.

    Returns a dict: available(bool), method, service(name), error(str|None).
    """
    result = {
        "available": False,
        "method": SERVICE_AUTH.get(service, "unknown"),
        "service": SERVICE_NAMES.get(service, service),
        "official_api": SERVICE_HAS_OFFICIAL_API.get(service, False),
        "error": None,
    }

    config = load_config()

    if service == "baidu":
        site = config.get("baidu_site")
        token = config.get("baidu_token")
        if site and token:
            if not validate_url(site):
                result["error"] = (
                    f"baidu_site {site!r} failed URL safety validation. "
                    "Use the full https:// site root as verified in 站长平台."
                )
            else:
                result["available"] = True
                result["method"] = "site+token configured"
                result["note"] = (
                    "Configured but not live-verified. Run "
                    "`python scripts/baidu_zhanzhang.py push --dry-run` to test "
                    "without consuming the daily push quota."
                )
        else:
            missing = []
            if not site:
                missing.append("baidu_site")
            if not token:
                missing.append("baidu_token")
            result["error"] = (
                f"Missing {', '.join(missing)}. Get the push token at "
                "https://ziyuan.baidu.com > 普通收录 > 资源提交 > API提交. "
                f"Add to {CONFIG_PATH}."
            )

    elif service in ("bing", "5118", "aizhan", "chinaz"):
        key_field = "bing_api_key" if service == "bing" else f"{service}_api_key"
        api_key = config.get(key_field)
        if api_key:
            result["available"] = True
            result["method"] = "api_key configured"
            result["note"] = "Configured but not live-verified by --check."
        else:
            hints = {
                "bing": "https://www.bing.com/webmasters (免费)",
                "5118": "https://www.5118.com/apistore (付费为主)",
                "aizhan": "https://www.aizhan.com/openapi/ (付费)",
                "chinaz": "https://apidata.chinaz.com/ (付费)",
            }
            result["error"] = (
                f"No {key_field} found. Sign up: {hints.get(service, '')}. "
                f"Add to {CONFIG_PATH} or set the env var."
            )
    else:
        result["error"] = f"Unknown service: {service}"

    return result


def detect_tier() -> dict:
    """
    Detect the China SEO credential tier available.

    Tier 0: No credentials — scrape-only (serp_cn.py) works with zero setup.
    Tier 1: Baidu push token configured (official indexing submit).
    Tier 2: Baidu + at least one third-party data API (5118/aizhan/chinaz).
    """
    config = load_config()
    has_baidu = bool(config.get("baidu_site") and config.get("baidu_token"))
    has_bing = bool(config.get("bing_api_key"))
    has_thirdparty = any(
        config.get(f"{s}_api_key") for s in ("5118", "aizhan", "chinaz")
    )

    caps_base = [
        "SERP 抓取排名 (serp_cn.py: 百度/360/搜狗/神马)",
        "页面技术 SEO 分析 (render_page.py + parse_html.py)",
    ]

    if has_baidu and has_thirdparty:
        return {
            "tier": 2,
            "description": "Full (Baidu 推送 + 第三方数据 API)",
            "capabilities": caps_base
            + [
                "百度主动推送/收录提交 (baidu_zhanzhang.py)",
                "关键词/排名/权重数据 (thirdparty_seo.py)",
            ]
            + (["Bing Webmaster 链接数据"] if has_bing else []),
            "missing": None,
        }
    if has_baidu:
        return {
            "tier": 1,
            "description": "Baidu Only (百度推送 + 抓取)",
            "capabilities": caps_base + ["百度主动推送/收录提交 (baidu_zhanzhang.py)"],
            "missing": "配置 5118/爱站/站长之家 API key 以获取关键词与排名数据。",
        }
    return {
        "tier": 0,
        "description": "Basic (仅抓取，无需配置)",
        "capabilities": caps_base,
        "missing": (
            "配置百度搜索资源平台 push token 以启用主动推送/收录。"
            "https://ziyuan.baidu.com"
        ),
    }


def get_baidu_credentials() -> tuple[Optional[str], Optional[str]]:
    """Return (baidu_site, baidu_token) from config/env, or (None, None)."""
    config = load_config()
    return config.get("baidu_site"), config.get("baidu_token")


def get_api_key(service: str) -> Optional[str]:
    """Return the API key for a third-party/bing service, or None."""
    config = load_config()
    key_field = "bing_api_key" if service == "bing" else f"{service}_api_key"
    return config.get(key_field)


def print_setup_instructions():
    """Print step-by-step setup instructions for China SEO data sources."""
    print(
        """
Claude SEO CN — 数据源配置说明
================================

配置文件位置: """
        + CONFIG_PATH
        + """

TIER 0: 零配置即可用
--------------------
  serp_cn.py     抓取百度/360/搜狗/神马 SERP，查询关键词排名。
  render_page.py 抓取并渲染页面做技术 SEO 分析。
  无需任何 key。

TIER 1: 百度搜索资源平台 (推荐，免费)
--------------------------------------
  1. 登录 https://ziyuan.baidu.com 并验证你的站点。
  2. 进入「普通收录 > 资源提交 > API提交」，复制 site 与 token。
  3. 写入配置文件:
       {
         "baidu_site": "https://www.example.com",
         "baidu_token": "你的token"
       }
     或设置环境变量: export BAIDU_SITE=... ; export BAIDU_PUSH_TOKEN=...

  提供: 主动推送(URL 提交/加速收录)。每日推送有配额上限。

TIER 2: 第三方数据 API (付费为主)
----------------------------------
  5118:   https://www.5118.com/apistore   -> "5118_api_key"
  爱站:   https://www.aizhan.com/openapi/  -> "aizhan_api_key"
  站长之家: https://apidata.chinaz.com/      -> "chinaz_api_key"
  提供: 关键词库、排名、百度权重(BR)、收录趋势等。

  Bing Webmaster (免费): https://www.bing.com/webmasters -> "bing_api_key"

验证配置:
  python scripts/baidu_auth.py --check
  python scripts/baidu_auth.py --tier
"""
    )


def main():
    parser = argparse.ArgumentParser(
        description="China search-engine API credential management for Claude SEO CN"
    )
    parser.add_argument(
        "--check",
        nargs="?",
        const="all",
        metavar="SERVICE",
        help="Check credentials. Optionally: baidu, bing, 5118, aizhan, chinaz",
    )
    parser.add_argument("--setup", action="store_true", help="Show setup instructions")
    parser.add_argument("--tier", action="store_true", help="Show detected credential tier")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

    if args.setup:
        print_setup_instructions()
        return

    if args.tier:
        tier_info = detect_tier()
        if args.json:
            print(json.dumps(tier_info, indent=2, ensure_ascii=False))
        else:
            print(f"China SEO Tier: {tier_info['tier']} -- {tier_info['description']}")
            for cap in tier_info["capabilities"]:
                print(f"  - {cap}")
            if tier_info["missing"]:
                print(f"Next: {tier_info['missing']}")
        return

    if args.check:
        services = list(SERVICE_AUTH.keys()) if args.check == "all" else [args.check]
        results = {}
        for svc in services:
            if svc not in SERVICE_AUTH:
                results[svc] = {"available": False, "error": f"Unknown service: {svc}"}
                continue
            results[svc] = check_credentials(svc)

        if args.json:
            output = {
                "status": "success",
                "tier": detect_tier(),
                "services": results,
            }
            print(json.dumps(output, indent=2, ensure_ascii=False))
        else:
            tier_info = detect_tier()
            print(f"China SEO Tier: {tier_info['tier']} -- {tier_info['description']}\n")
            for svc, result in results.items():
                status = "OK" if result["available"] else "MISSING"
                print(f"  [{status}] {result.get('service', svc)}")
                if result.get("error"):
                    print(f"         {result['error']}")
                if result.get("note"):
                    print(f"         Note: {result['note']}")
            if tier_info.get("missing"):
                print(f"\nTip: {tier_info['missing']}")
        return

    # Default: show tier
    tier_info = detect_tier()
    if args.json:
        print(json.dumps({"status": "success", "tier": tier_info}, indent=2, ensure_ascii=False))
    else:
        print(f"China SEO Tier: {tier_info['tier']} -- {tier_info['description']}")
        print("Run --setup for configuration instructions.")


if __name__ == "__main__":
    main()
