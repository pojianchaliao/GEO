#!/usr/bin/env python3
"""
Canonical report entrypoint for Claude SEO CN.

Thin alias over the report generator so the China-market skill can invoke
`scripts/report.py` with neutral, Chinese-first branding while the large
generator implementation continues to live in google_report.py (unchanged
call surface, now CJK-font aware — Chinese text renders under WeasyPrint).

The generator auto-detects an installed CJK font (Source Han Sans / Noto CJK /
Microsoft YaHei / SimHei …) and injects it into both matplotlib charts and the
WeasyPrint CSS. No Google branding is emitted unless Google API data is used in
a dual-stack audit.

Usage mirrors google_report.py exactly, e.g.:
    python report.py --type full --data <domain>-audit/audit-data.json \\
        --domain example.com --output-dir <domain>-audit/
"""

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

# Reuse the full implementation; report.py is only a stable, neutral entrypoint.
from google_report import main  # noqa: E402

if __name__ == "__main__":
    main()
