#!/usr/bin/env python3
"""Live source check — run each integration against the real website.

This is a maintenance tool, not part of the test suite. It never sends email
and never touches state.json.

    python scripts/live_check.py
    python scripts/live_check.py --enrich 3      # also fetch 3 descriptions per source
    python scripts/live_check.py --only MyJobMag BrighterMonday

Exit code is 1 if any source failed, so it can be used in CI if desired.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sources import SOURCE_SPECS, fetch_description  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Check every job source live")
    parser.add_argument("--only", nargs="*", help="limit to these source names")
    parser.add_argument("--enrich", type=int, default=0,
                        help="fetch up to N descriptions per source")
    parser.add_argument("--report", type=Path, help="write a JSON verification report")
    parser.add_argument("--workers", type=int, default=1, help="parallel sources (1–4; default 1)")
    args = parser.parse_args()

    specs = SOURCE_SPECS
    if args.only:
        wanted = {name.lower() for name in args.only}
        specs = [s for s in specs if s.name.lower() in wanted]

    if not specs:
        parser.error("No matching sources; use scanner.py --list-sources")
    failures = 0
    reports = []
    print(f"{'SOURCE':<26} {'STATUS':<9} {'ITEMS':>6} {'SECS':>6}  NOTE")
    print("-" * 96)
    def check(spec):
        started = time.monotonic()
        try:
            jobs, err = spec.fetcher()
        except Exception as exc:
            jobs, err = [], f"raised {type(exc).__name__}: {exc}"
        # Prefer candidates, but test one unrelated vacancy if none qualify.
        from filters import prefilter_title
        candidates = [j for j in jobs if prefilter_title(j.title, j.text())[0]]
        sample = (candidates or jobs)[:max(0, args.enrich)]
        details = []
        for j in sample:
            text = fetch_description(j.url) if j.needs_enrich else j.description
            details.append({"url": j.url, "title": j.title,
                            "method": "detail request" if j.needs_enrich else "inline API description",
                            "description_chars": len(text), "ok": bool(text)})
        status = "partial" if err and jobs else ("failed" if err else ("listings" if jobs else "empty"))
        if any(not detail["ok"] for detail in details) and status == "listings":
            status = "partial"
        return {"source": spec.name, "status": status, "count": len(jobs), "error": err,
                "seconds": round(time.monotonic()-started, 2), "descriptions": details,
                "sample_urls": [j.url for j in jobs[:3]]}

    with ThreadPoolExecutor(max_workers=max(1, min(4, args.workers))) as pool:
        for report in pool.map(check, specs):
            reports.append(report)
            if report["status"] in ("partial", "failed"):
                failures += 1
            print(f"{report['source']:<30} {report['status']:<9} {report['count']:>6} "
                  f"{report['seconds']:>6.1f}  {(report['error'] or '')[:70]}", flush=True)
            for detail in report["descriptions"]:
                print(f"  detail {'ok' if detail['ok'] else 'FAIL'}: {detail['description_chars']} chars — {detail['url']}", flush=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(),
                                          "sources": reports}, indent=2)+"\n")
    print("-" * 96)
    print(f"{len(specs)} source(s) checked, {failures} with errors")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
