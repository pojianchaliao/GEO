#!/usr/bin/env python3
"""
Chinese AI-search GEO probe for Claude SEO CN.

GEO (Generative Engine Optimization) = being cited/recommended by AI answer
engines. This script measures and improves visibility inside Chinese AI search:

  probe      — ask a real AI engine a query and detect whether it references
               the target brand/domain in its answer (requires an API key)
  citability — score a page's AI-citation readiness from its structure alone
               (works with zero config; the always-available Tier 0)

Supported engines via their OpenAI-compatible chat endpoints:
  deepseek  DeepSeek        base https://api.deepseek.com            model deepseek-chat
  kimi      Moonshot/Kimi   base https://api.moonshot.cn/v1          model moonshot-v1-8k
  qwen      通义千问 Qwen    base https://dashscope.aliyuncs.com/compatible-mode/v1  model qwen-plus
  doubao    豆包 Doubao(Ark) base https://ark.cn-beijing.volces.com/api/v3  model = your endpoint id
  ernie     文心 ERNIE       base https://qianfan.baidubce.com/v2      model ernie-4.0-8k

  秘塔(Metaso) and 腾讯元宝(Yuanbao) have no clean public chat API — probe them
  manually and record results, or use `citability` for the structural signal.

Keys come from ~/.config/claude-seo-cn/ai-api.json or env vars:
  { "deepseek_api_key": "...", "kimi_api_key": "...", "qwen_api_key": "...",
    "doubao_api_key": "...", "doubao_model": "ep-xxxx", "ernie_api_key": "..." }
  env: DEEPSEEK_API_KEY, KIMI_API_KEY / MOONSHOT_API_KEY, QWEN_API_KEY /
       DASHSCOPE_API_KEY, DOUBAO_API_KEY, ARK_MODEL, ERNIE_API_KEY

IMPORTANT: probe consumes paid API tokens. Endpoints/models follow each
provider's documented OpenAI-compatible contract at time of writing; confirm
the current base/model against live docs before production use. On an
unexpected response shape the caller returns ok=false with the raw payload.

Usage:
    python geo_cn_probe.py engines
    python geo_cn_probe.py probe --engine deepseek --query "推荐几个SEO工具" --target example.com --json
    python geo_cn_probe.py citability https://example.com/article --json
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
    raise RuntimeError("scripts/url_safety.py is required.") from _exc

try:
    import requests
except ImportError as _exc:  # pragma: no cover
    raise RuntimeError("requests is required.") from _exc

CONFIG_PATH = os.path.expanduser("~/.config/claude-seo-cn/ai-api.json")

# engine -> (display, openai-compatible base, default model, key fields, env keys)
ENGINES = {
    "deepseek": {
        "name": "DeepSeek",
        "base": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "key_field": "deepseek_api_key",
        "env": ["DEEPSEEK_API_KEY"],
    },
    "kimi": {
        "name": "Moonshot / Kimi",
        "base": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "key_field": "kimi_api_key",
        "env": ["KIMI_API_KEY", "MOONSHOT_API_KEY"],
    },
    "qwen": {
        "name": "通义千问 Qwen",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "key_field": "qwen_api_key",
        "env": ["QWEN_API_KEY", "DASHSCOPE_API_KEY"],
    },
    "doubao": {
        "name": "豆包 Doubao (Ark)",
        "base": "https://ark.cn-beijing.volces.com/api/v3",
        "model": None,  # Doubao requires an endpoint id as the model
        "key_field": "doubao_api_key",
        "env": ["DOUBAO_API_KEY"],
        "model_field": "doubao_model",
        "model_env": ["ARK_MODEL"],
    },
    "ernie": {
        "name": "文心 ERNIE",
        "base": "https://qianfan.baidubce.com/v2",
        "model": "ernie-4.0-8k",
        "key_field": "ernie_api_key",
        "env": ["ERNIE_API_KEY"],
    },
}


def _load_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            print(f"Warning: could not read {CONFIG_PATH}: {e}", file=sys.stderr)
    return {}


def _get_key(engine: str) -> Optional[str]:
    cfg = _load_config()
    spec = ENGINES[engine]
    if cfg.get(spec["key_field"]):
        return cfg[spec["key_field"]]
    for env in spec["env"]:
        if os.environ.get(env):
            return os.environ[env]
    return None


def _get_model(engine: str) -> Optional[str]:
    spec = ENGINES[engine]
    if spec.get("model"):
        return spec["model"]
    cfg = _load_config()
    if cfg.get(spec.get("model_field", "")):
        return cfg[spec["model_field"]]
    for env in spec.get("model_env", []):
        if os.environ.get(env):
            return os.environ[env]
    return None


def list_engines() -> dict:
    out = {}
    for e, spec in ENGINES.items():
        out[e] = {
            "name": spec["name"],
            "base": spec["base"],
            "configured": bool(_get_key(e)),
            "model": _get_model(e),
        }
    return out


def probe(engine: str, query: str, target: str, brand: Optional[str] = None,
          timeout: int = 60) -> dict:
    """
    Ask `engine` the `query` and detect whether the answer references `target`
    (a domain or brand). Returns mention flags + an answer excerpt.
    """
    if engine not in ENGINES:
        return {"ok": False, "error": f"unknown engine: {engine}"}
    key = _get_key(engine)
    if not key:
        return {"ok": False, "engine": engine,
                "error": f"no API key for {engine}; see `geo_cn_probe.py engines`"}
    model = _get_model(engine)
    if not model:
        return {"ok": False, "engine": engine,
                "error": f"no model configured for {engine} (Doubao needs an endpoint id)"}

    base = ENGINES[engine]["base"].rstrip("/")
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": query}],
        "temperature": 0.3,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as e:
        return {"ok": False, "engine": engine, "error": f"network error: {e}"}

    if resp.status_code != 200:
        return {"ok": False, "engine": engine, "http_status": resp.status_code,
                "error": f"api error: {resp.text[:300]}"}
    try:
        data = resp.json()
        answer = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError) as e:
        return {"ok": False, "engine": engine, "error": f"unexpected response: {e}",
                "raw": resp.text[:400]}

    # Normalize target to a bare registrable-ish domain and/or brand token
    target_domain = (urlparse(target).hostname or target).lower().lstrip(".")
    if target_domain.startswith("www."):
        target_domain = target_domain[4:]
    ans_low = answer.lower()
    mentioned_domain = target_domain in ans_low
    mentioned_brand = bool(brand and brand.lower() in ans_low)

    return {
        "ok": True,
        "engine": engine,
        "engine_name": ENGINES[engine]["name"],
        "query": query,
        "target": target_domain,
        "brand": brand,
        "mentioned": mentioned_domain or mentioned_brand,
        "mentioned_domain": mentioned_domain,
        "mentioned_brand": mentioned_brand,
        "answer_excerpt": answer[:600],
        "answer_length": len(answer),
    }


def citability(url: str, timeout: int = 25) -> dict:
    """
    Score a page's AI-citation readiness from structure alone (no API key).

    AI answer engines preferentially cite content that is: conclusion-first,
    well-structured (headings/lists), factually dense, attributed (author/date),
    and machine-readable (JSON-LD). Each signal is worth points toward /100.
    """
    if not validate_url(url):
        return {"ok": False, "error": "URL failed SSRF safety validation"}
    try:
        resp = safe_requests_get(
            url, timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (compatible; ClaudeSEOCN/0.1)"},
        )
    except URLSafetyError as e:
        return {"ok": False, "error": f"url safety refused: {e}"}
    except Exception as e:
        return {"ok": False, "error": f"fetch failed: {e}"}

    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "latin-1"):
        resp.encoding = resp.apparent_encoding or "utf-8"
    html = resp.text

    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
    except Exception as e:  # pragma: no cover
        return {"ok": False, "error": f"parse failed: {e}"}

    text = soup.get_text(" ", strip=True)
    signals = {}
    score = 0

    # 1. Title present (10)
    has_title = bool(soup.title and soup.title.get_text(strip=True))
    signals["title"] = has_title
    score += 10 if has_title else 0

    # 2. Heading structure h2/h3 (20)
    n_head = len(soup.find_all(["h2", "h3"]))
    signals["subheadings"] = n_head
    score += min(20, n_head * 4)

    # 3. Lists / tables — machine-extractable facts (15)
    n_struct = len(soup.find_all(["ul", "ol", "table"]))
    signals["lists_tables"] = n_struct
    score += min(15, n_struct * 5)

    # 4. JSON-LD structured data (20)
    n_jsonld = len(soup.find_all("script", attrs={"type": "application/ld+json"}))
    signals["jsonld_blocks"] = n_jsonld
    score += 20 if n_jsonld else 0

    # 5. Author / date attribution (15)
    has_author = bool(soup.find("meta", attrs={"name": "author"})
                      or soup.find(attrs={"rel": "author"}))
    has_date = bool(soup.find("meta", attrs={"property": "article:published_time"})
                    or soup.find("time"))
    signals["author"] = has_author
    signals["date"] = has_date
    score += (8 if has_author else 0) + (7 if has_date else 0)

    # 6. Content depth (10) — 800+ chars of visible text
    signals["text_length"] = len(text)
    score += 10 if len(text) >= 800 else (5 if len(text) >= 300 else 0)

    # 7. Conclusion-first heuristic (10): early "综上/总之/结论/总结/答案" cue
    lead = text[:600]
    concl_cue = bool(re.search(r"(综上|总之|结论|总结|简而言之|答案是|一句话)", lead))
    signals["conclusion_first_cue"] = concl_cue
    score += 10 if concl_cue else 0

    score = min(100, score)

    advice = []
    if not n_jsonld:
        advice.append("无 JSON-LD 结构化数据——加 Article/FAQPage/QAPage 提升 AI 可解析性。")
    if n_head < 3:
        advice.append("小标题过少——用 h2/h3 拆分要点，AI 更易抽取分段结论。")
    if not (has_author and has_date):
        advice.append("缺作者/发布时间——权威与时效信号不足，补 author 与 published_time。")
    if not concl_cue:
        advice.append("首段未见结论式表述——AI 偏好开门见山，首段直接给结论/答案。")
    if len(text) < 800:
        advice.append("正文偏薄——补充事实、数据、示例以提升可引用密度。")

    return {
        "ok": True,
        "url": url,
        "citability_score": score,
        "signals": signals,
        "advice": advice,
    }


def main():
    parser = argparse.ArgumentParser(description="Chinese AI-search GEO probe for Claude SEO CN")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("engines", help="List AI engines and configured status")

    p_probe = sub.add_parser("probe", help="Ask an AI engine and detect target mention")
    p_probe.add_argument("--engine", required=True, choices=list(ENGINES))
    p_probe.add_argument("--query", required=True, help="The search-style question to ask")
    p_probe.add_argument("--target", required=True, help="Target domain (or brand) to detect")
    p_probe.add_argument("--brand", help="Optional brand name to also match in the answer")
    p_probe.add_argument("--timeout", type=int, default=60,
                         help="Request timeout in seconds (raise for slow reasoning models)")
    p_probe.add_argument("--json", action="store_true")

    p_cit = sub.add_parser("citability", help="Score a page's AI-citation readiness (no key)")
    p_cit.add_argument("url")
    p_cit.add_argument("--json", action="store_true")

    args = parser.parse_args()

    if args.command == "engines":
        print(json.dumps(list_engines(), indent=2, ensure_ascii=False))
        return

    if args.command == "probe":
        res = probe(args.engine, args.query, args.target, brand=args.brand,
                    timeout=args.timeout)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if res.get("ok"):
                mark = "✓ MENTIONED" if res["mentioned"] else "✗ not mentioned"
                print(f"[{res['engine_name']}] {mark}  (domain={res['mentioned_domain']} brand={res['mentioned_brand']})")
                print(f"  Q: {res['query']}")
                print(f"  A: {res['answer_excerpt'][:300]}...")
            else:
                print(f"ERROR: {res.get('error')}")
                sys.exit(1)
        return

    if args.command == "citability":
        res = citability(args.url)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            if not res.get("ok"):
                sys.exit(1)
        else:
            if not res.get("ok"):
                print(f"ERROR: {res.get('error')}")
                sys.exit(1)
            print(f"AI-citability score: {res['citability_score']}/100  ({res['url']})")
            for a in res["advice"]:
                print(f"  · {a}")


if __name__ == "__main__":
    main()
