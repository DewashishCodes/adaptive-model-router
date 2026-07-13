import sqlite3

import pytest

from router.cli.report import render, summarize
from router.services.logstore import DecisionRow, LogStore


@pytest.fixture
def store(tmp_path) -> LogStore:
    return LogStore(str(tmp_path / "r.db"))


def row(**kw) -> DecisionRow:
    base = dict(
        fingerprint="f", requested_model="claude-opus-4-8",
        chosen_model="claude-haiku-4-5-20251001", tier="cheap", bucket="trivial",
        baseline_cost=1.0, actual_cost=0.1, saved=0.9, classify_ms=1.0,
    )
    base.update(kw)
    return DecisionRow(**base)


def test_empty_log_says_so_instead_of_dividing_by_zero(store):
    assert summarize(store.rows()).requests == 0
    assert "No routing decisions" in render(store.rows())


def test_savings_percentage(store):
    for _ in range(3):
        store.record(row())
    summary = summarize(store.rows())
    assert summary.requests == 3
    assert summary.saved == pytest.approx(2.7)
    assert summary.savings_pct == pytest.approx(90.0)


def test_zero_baseline_does_not_report_100_percent_saved(store):
    # A log full of unpriced models has a zero baseline. A "100% saved" headline from a
    # zero denominator is exactly the number that would embarrass us in front of a
    # design partner.
    store.record(row(baseline_cost=0.0, actual_cost=0.0, saved=0.0))
    assert summarize(store.rows()).savings_pct == 0.0


def test_override_rate(store):
    store.record(row(overridden=True))
    store.record(row())
    store.record(row())
    store.record(row())
    assert summarize(store.rows()).override_pct == pytest.approx(25.0)


def test_latency_percentiles(store):
    for ms in [1.0, 2.0, 3.0, 100.0]:
        store.record(row(classify_ms=ms))
    summary = summarize(store.rows())
    assert summary.classify_p50 <= summary.classify_p95
    assert summary.classify_p95 == 100.0


def test_errors_are_counted(store):
    store.record(row(error="rate_limit_error"))
    store.record(row())
    assert summarize(store.rows()).errors == 1


def test_render_reports_verdicts_against_prd_targets(store):
    store.record(row())
    output = render(store.rows())
    assert "PASS" in output
    assert "Cost reduction" in output
    # Task success rate cannot be derived from the log — the report must not pretend to.
    assert "not measured yet" in output
