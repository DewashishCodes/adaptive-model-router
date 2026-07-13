"""
The savings report.

`python -m router.cli.report`

This is the deliverable of PRD §10: run the router against real usage, then read the
numbers off this. Every figure is checked against its §8 target so the exit criterion is
either met or visibly not — no interpretation required.
"""

import argparse
import os
import sqlite3
import sys
from dataclasses import dataclass
from typing import Optional, Sequence

# PRD §8 success metrics.
TARGET_SAVINGS_PCT = 30.0
TARGET_OVERRIDE_PCT = 15.0
TARGET_CLASSIFY_MS = 250.0


@dataclass
class Summary:
    requests: int
    baseline: float
    actual: float
    saved: float
    savings_pct: float
    override_pct: float
    classify_p50: float
    classify_p95: float
    errors: int


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(int(round((pct / 100) * (len(ordered) - 1))), len(ordered) - 1)
    return ordered[index]


def summarize(rows: Sequence[sqlite3.Row]) -> Summary:
    if not rows:
        return Summary(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)

    baseline = sum(r["baseline_cost"] for r in rows)
    actual = sum(r["actual_cost"] for r in rows)
    saved = baseline - actual
    overrides = sum(1 for r in rows if r["overridden"])
    latencies = [r["classify_ms"] for r in rows]

    return Summary(
        requests=len(rows),
        baseline=baseline,
        actual=actual,
        saved=saved,
        # Guard the divide: a log full of unpriced models has a zero baseline, and a
        # "100% saved" headline from a zero denominator is exactly the kind of number
        # that would embarrass us in front of a design partner.
        savings_pct=(saved / baseline * 100) if baseline > 0 else 0.0,
        override_pct=overrides / len(rows) * 100,
        classify_p50=_percentile(latencies, 50),
        classify_p95=_percentile(latencies, 95),
        errors=sum(1 for r in rows if r["error"]),
    )


def _verdict(actual: float, target: float, higher_is_better: bool) -> str:
    ok = actual >= target if higher_is_better else actual <= target
    return "PASS" if ok else "MISS"


def _bar(count: int, total: int, width: int = 24) -> str:
    filled = round(count / total * width) if total else 0
    return "█" * filled + "·" * (width - filled)


def render(rows: Sequence[sqlite3.Row]) -> str:
    s = summarize(rows)
    if not s.requests:
        return "No routing decisions logged yet. Send some traffic through the proxy first."

    out: list[str] = []
    out.append("")
    out.append("  ADAPTIVE MODEL ROUTER — SAVINGS REPORT")
    out.append("  " + "─" * 56)
    out.append(f"  {s.requests} routed requests" + (f"  ({s.errors} errored)" if s.errors else ""))
    out.append("")
    out.append(f"  Baseline (no routing)   ${s.baseline:>10.4f}")
    out.append(f"  Actual (routed)         ${s.actual:>10.4f}")
    out.append(f"  Saved                   ${s.saved:>10.4f}")
    out.append("")

    out.append("  AGAINST PRD TARGETS")
    out.append("  " + "─" * 56)
    out.append(f"  Cost reduction     {s.savings_pct:>7.1f}%   target ≥{TARGET_SAVINGS_PCT:.0f}%      "
               f"[{_verdict(s.savings_pct, TARGET_SAVINGS_PCT, True)}]")
    out.append(f"  Override rate      {s.override_pct:>7.1f}%   target <{TARGET_OVERRIDE_PCT:.0f}%      "
               f"[{_verdict(s.override_pct, TARGET_OVERRIDE_PCT, False)}]")
    out.append(f"  Classify p50       {s.classify_p50:>7.1f}ms  target <{TARGET_CLASSIFY_MS:.0f}ms    "
               f"[{_verdict(s.classify_p95, TARGET_CLASSIFY_MS, False)}]")
    out.append(f"  Classify p95       {s.classify_p95:>7.1f}ms")
    out.append("")

    buckets: dict[str, int] = {}
    models: dict[str, int] = {}
    for row in rows:
        buckets[row["bucket"] or "—"] = buckets.get(row["bucket"] or "—", 0) + 1
        models[row["chosen_model"]] = models.get(row["chosen_model"], 0) + 1

    out.append("  WHERE REQUESTS WENT")
    out.append("  " + "─" * 56)
    for bucket, count in sorted(buckets.items(), key=lambda kv: -kv[1]):
        out.append(f"  {bucket:<12} {_bar(count, s.requests)} {count:>4}  "
                   f"{count / s.requests * 100:>5.1f}%")
    out.append("")
    for model, count in sorted(models.items(), key=lambda kv: -kv[1]):
        out.append(f"  {model:<32} {count:>4}  {count / s.requests * 100:>5.1f}%")
    out.append("")

    # Task success rate (PRD §8) is deliberately absent: nothing in the decision log can
    # observe whether the user got a good answer. That signal arrives in Phase 2 with
    # outcome tracking. Claiming it here would be inventing it.
    out.append("  Task success rate is not measured yet — Phase 2 (outcome tracking).")
    out.append("")
    return "\n".join(out)


# The report is drawn with box characters, and the default Windows console codepage
# (cp1252) cannot encode them. Ask for UTF-8; if the console refuses, fall back to ASCII
# rather than dying — the numbers matter, the box drawing does not.
_ASCII_FALLBACK = str.maketrans({"─": "-", "█": "#", "·": ".", "≥": ">=", "—": "-"})


def _emit(text: str) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        print(text)
    except (AttributeError, ValueError, UnicodeEncodeError):
        print(text.translate(_ASCII_FALLBACK))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="router.cli.report", description="Routing savings report")
    parser.add_argument("--db", default=os.getenv("ROUTER_DB_PATH", "router.db"))
    args = parser.parse_args(argv)

    if not os.path.exists(args.db):
        print(f"No decision log at {args.db!r}. Run the proxy and send it some traffic first.")
        return 1

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    try:
        rows = list(conn.execute("SELECT * FROM decisions ORDER BY ts"))
    finally:
        conn.close()

    _emit(render(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
