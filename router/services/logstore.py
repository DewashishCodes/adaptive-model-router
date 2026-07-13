"""
The decision log.

One row per routed request. The `saved` column is the entire case study — it is what the
PRD's §10 validation plan asks for and what design-partner outreach will quote.

No credentials, no prompts, no completions are ever written here. Only the decision and
its cost.
"""

import logging
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from typing import Optional

log = logging.getLogger("router.logstore")

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                 REAL    NOT NULL,
    fingerprint        TEXT    NOT NULL,
    requested_model    TEXT    NOT NULL,
    chosen_model       TEXT    NOT NULL,
    tier               TEXT    NOT NULL,
    bucket             TEXT,
    confidence         REAL,
    overridden         INTEGER NOT NULL DEFAULT 0,
    reason             TEXT,
    signals            TEXT,
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    actual_cost        REAL    NOT NULL DEFAULT 0,
    baseline_cost      REAL    NOT NULL DEFAULT 0,
    saved              REAL    NOT NULL DEFAULT 0,
    classify_ms        REAL    NOT NULL DEFAULT 0,
    upstream_ms        REAL    NOT NULL DEFAULT 0,
    streamed           INTEGER NOT NULL DEFAULT 0,
    status_code        INTEGER,
    error              TEXT
);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);
"""


@dataclass
class DecisionRow:
    fingerprint: str
    requested_model: str
    chosen_model: str
    tier: str
    bucket: Optional[str] = None
    confidence: Optional[float] = None
    overridden: bool = False
    reason: str = ""
    signals: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    actual_cost: float = 0.0
    baseline_cost: float = 0.0
    saved: float = 0.0
    classify_ms: float = 0.0
    upstream_ms: float = 0.0
    streamed: bool = False
    status_code: Optional[int] = None
    error: Optional[str] = None
    ts: float = 0.0


class LogStore:
    def __init__(self, path: str):
        # check_same_thread=False because Starlette runs sync work on a threadpool; the
        # lock below is what actually keeps writes safe.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def record(self, row: DecisionRow) -> None:
        """
        Persist one decision.

        Never raises. Logging is an observability concern; it does not get to fail a
        request that the user is waiting on.
        """
        data = asdict(row)
        data["ts"] = row.ts or time.time()
        data["overridden"] = int(row.overridden)
        data["streamed"] = int(row.streamed)

        columns = ", ".join(data)
        placeholders = ", ".join(f":{k}" for k in data)
        try:
            with self._lock:
                self._conn.execute(
                    f"INSERT INTO decisions ({columns}) VALUES ({placeholders})", data
                )
                self._conn.commit()
        except sqlite3.Error:
            log.exception("failed to record routing decision")

    def rows(self) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute("SELECT * FROM decisions ORDER BY ts"))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
