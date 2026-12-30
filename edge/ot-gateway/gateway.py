#!/usr/bin/env python3
"""
AgriOS OT Telemetry Store-and-Forward Edge Gateway (Zero External Dependencies).

Polls Mycodo / InfluxDB HTTP endpoints or ingests MQTT JSON-lines streams,
buffers raw samples in a durable local SQLite WAL queue during hub outages,
aggregates N raw samples into 1 ClimateRollup per room/window, and flushes
idempotently to the AgriOS Hub (`POST /api/telemetry/rollup`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Thresholds:
    min_temp_c: float = 16.0
    max_temp_c: float = 22.0
    min_rh_pct: float = 80.0
    max_rh_pct: float = 95.0
    max_co2_ppm: float = 1200.0


def utc_iso(ts_ms: int) -> str:
    return (
        dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


class GatewayQueue:
    """Durable SQLite WAL store-and-forward queue for raw samples and rollups."""

    def __init__(self, db_path: str) -> None:
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, timeout=10.0)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS raw_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL,
                lot_id TEXT NOT NULL DEFAULT '',
                ts_ms INTEGER NOT NULL,
                temp_c REAL NOT NULL,
                rh_pct REAL NOT NULL,
                co2_ppm REAL NOT NULL,
                rolled_up INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_raw_unrolled
                ON raw_samples(rolled_up, room_id, lot_id, ts_ms);

            CREATE TABLE IF NOT EXISTS pending_rollups (
                id TEXT PRIMARY KEY,
                room_id TEXT NOT NULL,
                lot_id TEXT NOT NULL DEFAULT '',
                window_start TEXT NOT NULL,
                window_end TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_retry_ms INTEGER NOT NULL DEFAULT 0,
                sent INTEGER NOT NULL DEFAULT 0,
                created_at_ms INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_pending_unsent
                ON pending_rollups(sent, next_retry_ms);
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def buffer_samples(self, samples: Iterable[Dict[str, Any]]) -> int:
        rows: List[Tuple[str, str, int, float, float, float]] = []
        now_ms = int(time.time() * 1000)
        for s in samples:
            room_id = str(s.get("room_id") or "").strip()
            if not room_id:
                continue
            lot_id = str(s.get("lot_id") or "").strip()
            ts_ms = int(s.get("ts_ms") or now_ms)
            temp_c = float(s["temp_c"])
            rh_pct = float(s["rh_pct"])
            co2_ppm = float(s.get("co2_ppm", 0.0))
            rows.append((room_id, lot_id, ts_ms, temp_c, rh_pct, co2_ppm))
        if not rows:
            return 0
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO raw_samples (room_id, lot_id, ts_ms, temp_c, rh_pct, co2_ppm)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def aggregate_pending(
        self,
        thresholds: Thresholds,
        window_sec: int = 900,
    ) -> List[Dict[str, Any]]:
        """Group unrolled samples by (room_id, lot_id, time_bucket) into ClimateRollups."""
        cur = self.conn.execute(
            """
            SELECT id, room_id, lot_id, ts_ms, temp_c, rh_pct, co2_ppm
            FROM raw_samples
            WHERE rolled_up = 0
            ORDER BY room_id, lot_id, ts_ms
            """
        )
        rows = cur.fetchall()
        if not rows:
            return []

        window_ms = max(1, int(window_sec)) * 1000
        buckets: Dict[Tuple[str, str, int], List[Tuple[int, int, float, float, float]]] = {}
        for row_id, room_id, lot_id, ts_ms, temp_c, rh_pct, co2_ppm in rows:
            bucket_start = (ts_ms // window_ms) * window_ms
            buckets.setdefault((room_id, lot_id, bucket_start), []).append(
                (row_id, ts_ms, temp_c, rh_pct, co2_ppm)
            )

        rollups: List[Dict[str, Any]] = []
        now_ms = int(time.time() * 1000)
        with self.conn:
            for (room_id, lot_id, bucket_start), items in buckets.items():
                temps = [x[2] for x in items]
                rhs = [x[3] for x in items]
                co2s = [x[4] for x in items]

                temp_low = sum(1 for v in temps if v < thresholds.min_temp_c)
                temp_high = sum(1 for v in temps if v > thresholds.max_temp_c)
                rh_low = sum(1 for v in rhs if v < thresholds.min_rh_pct)
                rh_high = sum(1 for v in rhs if v > thresholds.max_rh_pct)
                co2_high = sum(1 for v in co2s if v > thresholds.max_co2_ppm)

                breach_count = 0
                for _, _, t_val, r_val, c_val in items:
                    if (
                        t_val < thresholds.min_temp_c
                        or t_val > thresholds.max_temp_c
                        or r_val < thresholds.min_rh_pct
                        or r_val > thresholds.max_rh_pct
                        or c_val > thresholds.max_co2_ppm
                    ):
                        breach_count += 1

                parts: List[str] = []
                if temp_low:
                    parts.append(f"temp_low:{temp_low}")
                if temp_high:
                    parts.append(f"temp_high:{temp_high}")
                if rh_low:
                    parts.append(f"rh_low:{rh_low}")
                if rh_high:
                    parts.append(f"rh_high:{rh_high}")
                if co2_high:
                    parts.append(f"co2_high:{co2_high}")
                summary = "; ".join(parts) if parts else "ok"

                ws = utc_iso(bucket_start)
                we = utc_iso(bucket_start + window_ms)
                rollup_id = (
                    f"rollup-{room_id}-{lot_id}-{ws}" if lot_id else f"rollup-{room_id}-{ws}"
                )
                rollup = {
                    "id": rollup_id,
                    "room_id": room_id,
                    "lot_id": lot_id,
                    "window_start": ws,
                    "window_end": we,
                    "sample_count": len(items),
                    "temp_min": min(temps),
                    "temp_avg": sum(temps) / len(temps),
                    "temp_max": max(temps),
                    "rh_min": min(rhs),
                    "rh_avg": sum(rhs) / len(rhs),
                    "rh_max": max(rhs),
                    "co2_max": max(co2s),
                    "breach_count": breach_count,
                    "breach_summary": summary,
                }
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO pending_rollups
                        (id, room_id, lot_id, window_start, window_end, payload_json, sent, created_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        rollup_id,
                        room_id,
                        lot_id,
                        ws,
                        we,
                        json.dumps(rollup, separators=(",", ":")),
                        now_ms,
                    ),
                )
                sample_ids = [(x[0],) for x in items]
                self.conn.executemany(
                    "UPDATE raw_samples SET rolled_up = 1 WHERE id = ?",
                    sample_ids,
                )
                rollups.append(rollup)
            self.conn.execute("DELETE FROM raw_samples WHERE rolled_up = 1")
        return rollups

    def flush(
        self,
        hub_url: str,
        bearer_token: str = "",
        timeout_sec: float = 10.0,
        force: bool = False,
    ) -> Tuple[int, int]:
        """Flush unsent rollups idempotently to `POST <hub_url>/api/telemetry/rollup`."""
        now_ms = int(time.time() * 1000)
        if force:
            rows = self.conn.execute(
                "SELECT id, payload_json, attempts FROM pending_rollups WHERE sent = 0 ORDER BY created_at_ms"
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT id, payload_json, attempts
                FROM pending_rollups
                WHERE sent = 0 AND next_retry_ms <= ?
                ORDER BY created_at_ms
                """,
                (now_ms,),
            ).fetchall()

        sent_ok = 0
        failed = 0
        endpoint = hub_url.rstrip("/") + "/api/telemetry/rollup"

        for rollup_id, payload_json, attempts in rows:
            headers = {
                "Content-Type": "application/json",
                "X-Idempotency-Key": rollup_id,
                "User-Agent": "AgriOS-OT-Gateway/1.0",
            }
            if bearer_token:
                headers["Authorization"] = f"Bearer {bearer_token}"
            req = urllib.request.Request(
                endpoint,
                data=payload_json.encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    if 200 <= resp.status < 300:
                        with self.conn:
                            self.conn.execute(
                                "UPDATE pending_rollups SET sent = 1 WHERE id = ?",
                                (rollup_id,),
                            )
                        sent_ok += 1
                        continue
            except (urllib.error.URLError, OSError):
                pass

            # Exponential backoff capped at 5 minutes during hub outage
            next_attempts = int(attempts) + 1
            backoff_ms = min(300_000, 2_000 * (2 ** min(next_attempts, 8)))
            with self.conn:
                self.conn.execute(
                    """
                    UPDATE pending_rollups
                    SET attempts = ?, next_retry_ms = ?
                    WHERE id = ?
                    """,
                    (next_attempts, now_ms + backoff_ms, rollup_id),
                )
            failed += 1
        return sent_ok, failed

    def pending_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM pending_rollups WHERE sent = 0"
        ).fetchone()
        return int(row[0]) if row else 0


def parse_jsonl_lines(lines: Iterable[str]) -> List[Dict[str, Any]]:
    samples: List[Dict[str, Any]] = []
    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and "temp_c" in obj and "rh_pct" in obj:
                samples.append(obj)
        except json.JSONDecodeError:
            continue
    return samples


def poll_http_sensor_endpoint(url: str, room_id: str, lot_id: str, timeout_sec: float = 10.0) -> List[Dict[str, Any]]:
    """Poll a Mycodo / InfluxDB JSON endpoint and normalize readings."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AgriOS-OT-Gateway/1.0"})
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    now_ms = int(time.time() * 1000)
    if isinstance(data, list):
        return [
            {
                "room_id": item.get("room_id", room_id),
                "lot_id": item.get("lot_id", lot_id),
                "ts_ms": int(item.get("ts_ms", now_ms)),
                "temp_c": float(item["temp_c"]),
                "rh_pct": float(item["rh_pct"]),
                "co2_ppm": float(item.get("co2_ppm", 0.0)),
            }
            for item in data
            if isinstance(item, dict) and "temp_c" in item and "rh_pct" in item
        ]
    if isinstance(data, dict) and "temp_c" in data and "rh_pct" in data:
        return [
            {
                "room_id": data.get("room_id", room_id),
                "lot_id": data.get("lot_id", lot_id),
                "ts_ms": int(data.get("ts_ms", now_ms)),
                "temp_c": float(data["temp_c"]),
                "rh_pct": float(data["rh_pct"]),
                "co2_ppm": float(data.get("co2_ppm", 0.0)),
            }
        ]
    return []


def run_self_test() -> int:
    """Offline store-and-forward verification: buffer -> hub down -> aggregate -> hub up -> idempotent flush."""
    received: List[Tuple[str, Dict[str, Any]]] = []

    class MockHubHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            key = self.headers.get("X-Idempotency-Key", "")
            received.append((key, json.loads(raw)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "ot_queue.sqlite")
        q = GatewayQueue(db_path)
        try:
            base_ms = 1780272000000
            samples = [
                {
                    "room_id": "fruiting-room-1",
                    "lot_id": "blk-1",
                    "ts_ms": base_ms + i * 500,
                    "temp_c": 25.0 if i < 5 else 19.0,
                    "rh_pct": 88.0,
                    "co2_ppm": 1500.0 if i < 5 else 700.0,
                }
                for i in range(1000)
            ]
            buffered = q.buffer_samples(samples)
            assert buffered == 1000, f"expected 1000 buffered, got {buffered}"

            rollups = q.aggregate_pending(Thresholds(), window_sec=900)
            assert len(rollups) == 1, f"expected 1 rollup, got {len(rollups)}"
            assert rollups[0]["sample_count"] == 1000
            assert rollups[0]["breach_count"] == 5
            assert q.pending_count() == 1

            # Simulate hub outage (unreachable closed port)
            ok_down, fail_down = q.flush("http://127.0.0.1:1", timeout_sec=0.5, force=True)
            assert ok_down == 0 and fail_down == 1 and q.pending_count() == 1

            # Start mock hub and flush pending rollup
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockHubHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                ok_up, fail_up = q.flush(f"http://127.0.0.1:{port}", timeout_sec=2.0, force=True)
                assert ok_up == 1 and fail_up == 0 and q.pending_count() == 0
                assert len(received) == 1
                assert received[0][0] == rollups[0]["id"]
                assert received[0][1]["sample_count"] == 1000
                # Second flush is a no-op (idempotent)
                ok_again, fail_again = q.flush(f"http://127.0.0.1:{port}", timeout_sec=2.0, force=True)
                assert ok_again == 0 and fail_again == 0 and len(received) == 1
            finally:
                server.shutdown()
                server.server_close()
        finally:
            q.close()
    print("SELF_TEST_OK: buffered 1000 samples -> 1 rollup -> survived outage -> idempotent flush verified")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AgriOS OT Telemetry Store-and-Forward Edge Gateway")
    parser.add_argument("--db", default="ot_gateway_queue.sqlite", help="Local SQLite WAL buffer path")
    parser.add_argument("--hub-url", default="http://127.0.0.1:8080", help="AgriOS Hub base URL")
    parser.add_argument("--token", default=os.environ.get("AGRI_HUB_TOKEN", ""), help="Optional Bearer token")
    parser.add_argument("--room-id", default="fruiting-room-1", help="Default room_id for HTTP polling")
    parser.add_argument("--lot-id", default="", help="Optional lot_id tag")
    parser.add_argument("--window-sec", type=int, default=900, help="Rollup aggregation window in seconds")
    parser.add_argument("--poll-url", default="", help="Mycodo/InfluxDB JSON endpoint URL to poll")
    parser.add_argument("--ingest-jsonl", default="", help="Path to MQTT/JSON-lines file (or '-' for stdin)")
    parser.add_argument("--aggregate", action="store_true", help="Aggregate buffered raw samples into rollups")
    parser.add_argument("--flush", action="store_true", help="Flush pending rollups to hub")
    parser.add_argument("--daemon", action="store_true", help="Run continuous poll/aggregate/flush loop")
    parser.add_argument("--interval-sec", type=int, default=30, help="Daemon loop interval in seconds")
    parser.add_argument("--self-test", action="store_true", help="Run offline store-and-forward self-test")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    thresholds = Thresholds()
    queue = GatewayQueue(args.db)
    try:
        if args.ingest_jsonl:
            if args.ingest_jsonl == "-":
                samples = parse_jsonl_lines(sys.stdin)
            else:
                with open(args.ingest_jsonl, "r", encoding="utf-8") as fh:
                    samples = parse_jsonl_lines(fh)
            count = queue.buffer_samples(samples)
            print(f"buffered={count}")

        if args.poll_url and not args.daemon:
            samples = poll_http_sensor_endpoint(args.poll_url, args.room_id, args.lot_id)
            count = queue.buffer_samples(samples)
            print(f"polled={count}")

        if args.aggregate and not args.daemon:
            rollups = queue.aggregate_pending(thresholds, window_sec=args.window_sec)
            print(f"aggregated={len(rollups)}")

        if args.flush and not args.daemon:
            ok, fail = queue.flush(args.hub_url, bearer_token=args.token, force=True)
            print(f"flushed_ok={ok} failed={fail} pending={queue.pending_count()}")

        if args.daemon:
            while True:
                if args.poll_url:
                    try:
                        samples = poll_http_sensor_endpoint(args.poll_url, args.room_id, args.lot_id)
                        queue.buffer_samples(samples)
                    except (urllib.error.URLError, OSError, ValueError) as exc:
                        print(f"poll_error={exc}", file=sys.stderr)
                queue.aggregate_pending(thresholds, window_sec=args.window_sec)
                ok, fail = queue.flush(args.hub_url, bearer_token=args.token)
                if ok or fail:
                    print(f"daemon_flush ok={ok} fail={fail} pending={queue.pending_count()}")
                time.sleep(max(1, args.interval_sec))
    finally:
        queue.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
