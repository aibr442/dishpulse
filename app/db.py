import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "dishpulse.sqlite3"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

DEFAULT_SETTINGS: dict[str, Any] = {
    "language": "ru",
    "theme": "dark",
    "check_interval_seconds": 0.5,
    "timeout_ms": 1000,
    "outage_start_fail_cycles": 3,
    "outage_recovery_success_cycles": 2,
    "ping_targets": ["1.1.1.1", "8.8.8.8", "9.9.9.9"],
    "http_targets": ["https://www.google.com/generate_204", "https://cloudflare.com/cdn-cgi/trace"],
    "retention_raw_days": 14,
    "retention_telemetry_days": 14,
    "starlink_telemetry_enabled": True,
    "starlink_telemetry_interval_seconds": 10,
    "speedtest_enabled": False,
    "speedtest_frequency_hours": 6,
    "telegram_enabled": False,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "tg_outage_started": True,
    "tg_outage_recovered": True,
    "tg_include_duration": True,
    "tg_include_targets": True,
    "tg_include_starlink": True,
    "tg_speedtest": False,
    "tg_daily_summary": True,
    "autostart_enabled": False,
}

class Database:
    def __init__(self, path: Path = DB_PATH):
        self.path = path
        self.lock = threading.RLock()
        self._init()

    def connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    def _init(self) -> None:
        with self.lock, self.connect() as con:
            con.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS connectivity_checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    batch_id TEXT NOT NULL,
                    target TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    latency_ms REAL,
                    error TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_checks_ts ON connectivity_checks(ts);
                CREATE INDEX IF NOT EXISTS idx_checks_batch ON connectivity_checks(batch_id);

                CREATE TABLE IF NOT EXISTS outage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    duration_ms INTEGER,
                    failed_targets TEXT,
                    recovery_targets TEXT,
                    avg_latency_before REAL,
                    avg_latency_after REAL,
                    telemetry_snapshot TEXT,
                    notes TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_outage_started ON outage_events(started_at);

                CREATE TABLE IF NOT EXISTS starlink_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    reachable INTEGER NOT NULL,
                    state TEXT,
                    obstruction REAL,
                    currently_obstructed INTEGER,
                    uptime_seconds REAL,
                    alerts TEXT,
                    latency_ms REAL,
                    raw_json TEXT,
                    error TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON starlink_telemetry(ts);

                CREATE TABLE IF NOT EXISTS speedtest_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    download_mbps REAL,
                    upload_mbps REAL,
                    ping_ms REAL,
                    jitter_ms REAL,
                    error TEXT
                );

                CREATE TABLE IF NOT EXISTS daily_summary (
                    date TEXT PRIMARY KEY,
                    total_checks INTEGER NOT NULL DEFAULT 0,
                    failed_checks INTEGER NOT NULL DEFAULT 0,
                    outage_count INTEGER NOT NULL DEFAULT 0,
                    total_downtime_ms INTEGER NOT NULL DEFAULT 0,
                    uptime_percent REAL,
                    avg_latency_ms REAL,
                    longest_outage_ms INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            for k, v in DEFAULT_SETTINGS.items():
                con.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )

    def get_settings(self) -> dict[str, Any]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT key, value FROM settings").fetchall()
            data = DEFAULT_SETTINGS.copy()
            for row in rows:
                try:
                    data[row["key"]] = json.loads(row["value"])
                except Exception:
                    data[row["key"]] = row["value"]
            return data

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS)
        with self.lock, self.connect() as con:
            for k, v in payload.items():
                if k in allowed:
                    con.execute(
                        "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                        (k, json.dumps(v)),
                    )
        return self.get_settings()

    def insert_checks(self, checks: list[dict[str, Any]]) -> None:
        with self.lock, self.connect() as con:
            con.executemany(
                """
                INSERT INTO connectivity_checks
                (ts, batch_id, target, target_type, success, latency_ms, error)
                VALUES (:ts, :batch_id, :target, :target_type, :success, :latency_ms, :error)
                """,
                checks,
            )

    def create_outage(self, started_at: str, failed_targets: list[str], avg_before: float | None, telemetry: dict[str, Any] | None) -> int:
        with self.lock, self.connect() as con:
            cur = con.execute(
                """
                INSERT INTO outage_events(started_at, failed_targets, avg_latency_before, telemetry_snapshot, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (started_at, json.dumps(failed_targets), avg_before, json.dumps(telemetry or {}), "auto-detected"),
            )
            return int(cur.lastrowid)

    def close_outage(self, outage_id: int, ended_at: str, duration_ms: int, recovery_targets: list[str], avg_after: float | None) -> None:
        with self.lock, self.connect() as con:
            con.execute(
                """
                UPDATE outage_events
                SET ended_at=?, duration_ms=?, recovery_targets=?, avg_latency_after=?
                WHERE id=?
                """,
                (ended_at, duration_ms, json.dumps(recovery_targets), avg_after, outage_id),
            )

    def insert_telemetry(self, data: dict[str, Any]) -> None:
        with self.lock, self.connect() as con:
            con.execute(
                """
                INSERT INTO starlink_telemetry
                (ts, reachable, state, obstruction, currently_obstructed, uptime_seconds, alerts, latency_ms, raw_json, error)
                VALUES (:ts, :reachable, :state, :obstruction, :currently_obstructed, :uptime_seconds, :alerts, :latency_ms, :raw_json, :error)
                """,
                data,
            )

    def insert_speedtest(self, data: dict[str, Any]) -> None:
        with self.lock, self.connect() as con:
            con.execute(
                """
                INSERT INTO speedtest_results
                (ts, provider, download_mbps, upload_mbps, ping_ms, jitter_ms, error)
                VALUES (:ts, :provider, :download_mbps, :upload_mbps, :ping_ms, :jitter_ms, :error)
                """,
                data,
            )

    def latest_checks(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT * FROM connectivity_checks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows][::-1]

    def latest_outages(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT * FROM outage_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def latest_telemetry(self) -> dict[str, Any] | None:
        with self.lock, self.connect() as con:
            row = con.execute("SELECT * FROM starlink_telemetry ORDER BY id DESC LIMIT 1").fetchone()
            return dict(row) if row else None

    def latest_telemetry_rows(self, limit: int = 60) -> list[dict[str, Any]]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT * FROM starlink_telemetry ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows][::-1]

    def latest_speedtests(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT * FROM speedtest_results ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def summary(self) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        with self.lock, self.connect() as con:
            checks_today = con.execute("SELECT COUNT(*) c, SUM(CASE WHEN success=0 THEN 1 ELSE 0 END) f, AVG(latency_ms) a FROM connectivity_checks WHERE ts >= ?", (today,)).fetchone()
            outages_today = con.execute("SELECT COUNT(*) c, COALESCE(SUM(duration_ms),0) d, COALESCE(MAX(duration_ms),0) m FROM outage_events WHERE started_at >= ?", (today,)).fetchone()
            open_outage = con.execute("SELECT * FROM outage_events WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
            total_batches = con.execute("SELECT COUNT(DISTINCT batch_id) c FROM connectivity_checks WHERE ts >= ?", (today,)).fetchone()["c"] or 0
            downtime_ms = outages_today["d"] or 0
            elapsed_ms = max(1, int((datetime.now(timezone.utc) - datetime.combine(datetime.now(timezone.utc).date(), datetime.min.time(), tzinfo=timezone.utc)).total_seconds() * 1000))
            uptime = max(0.0, 100.0 * (1.0 - downtime_ms / elapsed_ms))
            return {
                "today_checks": checks_today["c"] or 0,
                "today_failed_checks": checks_today["f"] or 0,
                "today_avg_latency_ms": checks_today["a"],
                "today_outages": outages_today["c"] or 0,
                "today_downtime_ms": downtime_ms,
                "today_longest_outage_ms": outages_today["m"] or 0,
                "today_uptime_percent": uptime,
                "open_outage": dict(open_outage) if open_outage else None,
                "total_batches_today": total_batches,
            }

    def analytics(self) -> dict[str, Any]:
        with self.lock, self.connect() as con:
            rows = con.execute("SELECT started_at, duration_ms FROM outage_events WHERE duration_ms IS NOT NULL ORDER BY started_at DESC LIMIT 1000").fetchall()
            outages = [dict(r) for r in rows]
        by_hour = {str(h).zfill(2): 0 for h in range(24)}
        by_weekday_hour: dict[str, int] = {}
        durations = []
        for o in outages:
            try:
                dt = datetime.fromisoformat(o["started_at"].replace("Z", "+00:00"))
            except Exception:
                continue
            hour = str(dt.hour).zfill(2)
            by_hour[hour] += 1
            key = f"{dt.weekday()}-{hour}"
            by_weekday_hour[key] = by_weekday_hour.get(key, 0) + 1
            if o.get("duration_ms"):
                durations.append(o["duration_ms"])
        recurring = []
        total = max(1, len(outages))
        for hour, count in by_hour.items():
            if count >= 3 and count / total >= 0.15:
                recurring.append({"window": f"{hour}:00-{hour}:59", "count": count, "share_percent": round(count / total * 100, 1)})
        return {
            "outages_analyzed": len(outages),
            "outages_by_hour": by_hour,
            "weekday_hour_heatmap": by_weekday_hour,
            "duration_ms": durations[:200],
            "recurring_windows": recurring[:10],
        }

    def cleanup(self) -> None:
        s = self.get_settings()
        raw_cutoff = (datetime.now(timezone.utc) - timedelta(days=int(s["retention_raw_days"]))).isoformat()
        tel_cutoff = (datetime.now(timezone.utc) - timedelta(days=int(s["retention_telemetry_days"]))).isoformat()
        with self.lock, self.connect() as con:
            con.execute("DELETE FROM connectivity_checks WHERE ts < ?", (raw_cutoff,))
            con.execute("DELETE FROM starlink_telemetry WHERE ts < ?", (tel_cutoff,))


db = Database()
