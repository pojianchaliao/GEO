---
name: seo-geo-cn
description: "国产 AI 搜索 GEO（生成式引擎优化）。衡量并提升在 DeepSeek/Kimi/通义/豆包/文心 等 AI 答案引擎中被引用/推荐的可见性，以及秘塔/元宝。含 AI 可引用性页面评分。Triggers on: GEO, AI搜索, AI优化, 生成式引擎, 被AI引用, DeepSeek, Kimi, 文心, 豆包, 通义, 秘塔, 元宝, AI可见性, llms.txt."
user-invocable: true
argument-hint: "[url|query] [target]"
license: MIT
metadata:
  based_on: "AgriciDaniel/claude-seo (MIT)"
  version: "0.1.0"
  category: seo
---

# 国产 AI 搜索 GEO（Generative Engine Optimization）

传统 SEO 争的是"排名"，GEO 争的是"被 AI 答案**引用/推荐**"。本技能面向中国的
生成式 AI 搜索：DeepSeek、Kimi、通义千问、豆包、文心，以及秘塔搜索、腾讯元宝。

**Invocation:** `/seo geo-cn <url>` 或 `/seo geo-cn probe <query> <target>`

## 两种能力

### 1. 可引用性评分（Tier 0，零配置）
`python3 scripts/geo_cn_probe.py citability <url> --json`

从**页面结构**评估被 AI 引用的就绪度（0-100），信号权重：
- 结论前置（首段给答案）— AI 偏好开门见山
- 小标题结构（h2/h3）— 便于分段抽取
- 列表/表格 — 事实可机读
- JSON-LD 结构化数据 — 机器可解析
- 作者/发布时间 — 权威 + 时效
- 正文深度 — 可引用密度

### 2. 真实引用探测（Tier 1，需 API key）
`python3 scripts/geo_cn_probe.py probe --engine deepseek --query "<搜索式问题>" --target <domain> --brand <品牌> --json`

向真实 AI 引擎提问，检测答案是否**引用了目标域名/品牌**。逐引擎跑一遍即得
"AI 声量"分布。引擎凭证：`~/.config/claude-seo-cn/ai-api.json`。
- OpenAI 兼容：DeepSeek / Kimi(Moonshot) / 通义(DashScope) / 豆包(Ark) / 文心(千帆)
- **秘塔、元宝无公共 API** → 人工提问记录，或仅用可引用性评分作为结构信号

## GEO 优化要点（写给内容）

1. **结论先行**：首段直接回答，别铺垫。AI 抽取的是"能直接用的答案"。
2. **结构化**：每个要点一个小标题；能列表/表格就别写成长段。
3. **事实密度**：具体数字、日期、命名实体 > 泛泛而谈。AI 偏好可验证事实。
4. **权威信号**：作者、机构、发布/更新时间、引用来源。
5. **结构化数据**：Article / FAQPage / QAPage JSON-LD 让机器直接解析。
6. **实体一致**：品牌名、产品名在全站/全网表述统一，利于 AI 建立实体关联。
7. **被收录是前提**：AI 搜索多依赖底层索引（如文心←百度、豆包←抖音/头条系）——
   先确保能被对应生态收录（见 `/seo`（百度）与 `/seo platform`（内容平台））。

## llms.txt

检测站点根 `/llms.txt`；建议提供，声明可供 AI 抓取的高价值内容清单。

## Error Handling

| 场景 | 处理 |
|------|------|
| 无 API key | citability 仍可跑（Tier 0）；probe 报告缺 key 并指向配置说明 |
| 引擎 API 报错/限流 | 如实报告 http 状态与错误，不臆造引用结果 |
| 秘塔/元宝无 API | 说明需人工核对，提供人工提问清单 |

## Persistence Contract

若审计编排器提供 `output_dir`，写入 `output_dir/findings/geo-cn.md`：可引用性
评分、各引擎引用探测结果（AI 声量）、GEO 优化建议。
