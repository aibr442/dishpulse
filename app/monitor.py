import asyncio
import json
import platform
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from .db import db


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class MonitorState:
    def __init__(self):
        self.status = "starting"
        self.last_batch: list[dict[str, Any]] = []
        self.fail_cycles = 0
        self.success_cycles = 0
        self.open_outage_id: int | None = None
        self.open_outage_started_at: str | None = None
        self.last_telemetry: dict[str, Any] | None = None
        self.running = True

state = MonitorState()

async def ping_target(target: str, timeout_ms: int) -> dict[str, Any]:
    start = time.perf_counter()
    if platform.system().lower() == "windows":
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), target]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, int(timeout_ms / 1000))), target]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), timeout=(timeout_ms / 1000) + 1)
        text = (out + err).decode(errors="ignore")
        latency = None
        m = re.search(r"time[=<]([0-9]+(?:\.[0-9]+)?)\s*ms", text, re.IGNORECASE)
        if not m:
            m = re.search(r"time=([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
        if m:
            latency = float(m.group(1))
        elif proc.returncode == 0:
            latency = round((time.perf_counter() - start) * 1000, 2)
        return {"target": target, "target_type": "ping", "success": 1 if proc.returncode == 0 else 0, "latency_ms": latency, "error": None if proc.returncode == 0 else "ping failed"}
    except Exception as e:
        return {"target": target, "target_type": "ping", "success": 0, "latency_ms": None, "error": str(e)[:250]}

async def http_target(url: str, timeout_ms: int) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_ms / 1000, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": "DishPulse/1.0"})
        ok = 200 <= r.status_code < 400
        return {"target": url, "target_type": "http", "success": 1 if ok else 0, "latency_ms": round((time.perf_counter() - start) * 1000, 2), "error": None if ok else f"HTTP {r.status_code}"}
    except Exception as e:
        return {"target": url, "target_type": "http", "success": 0, "latency_ms": None, "error": str(e)[:250]}

async def run_check_batch() -> list[dict[str, Any]]:
    settings = db.get_settings()
    timeout_ms = int(settings["timeout_ms"])
    batch_id = str(uuid.uuid4())
    ts = utcnow()
    tasks = []
    for target in settings.get("ping_targets", []):
        tasks.append(ping_target(target, timeout_ms))
    for target in settings.get("http_targets", []):
        tasks.append(http_target(target, timeout_ms))
    results = await asyncio.gather(*tasks)
    checks = []
    for r in results:
        r.update({"ts": ts, "batch_id": batch_id})
        checks.append(r)
    db.insert_checks(checks)
    state.last_batch = checks
    return checks


def avg_latency(checks: list[dict[str, Any]]) -> float | None:
    vals = [c["latency_ms"] for c in checks if c.get("success") and c.get("latency_ms") is not None]
    return round(sum(vals) / len(vals), 2) if vals else None

async def monitor_loop() -> None:
    while state.running:
        started = time.perf_counter()
        settings = db.get_settings()
        checks = await run_check_batch()
        all_failed = all(c["success"] == 0 for c in checks) if checks else False
        any_success = any(c["success"] == 1 for c in checks)

        if all_failed:
            state.fail_cycles += 1
            state.success_cycles = 0
        elif any_success:
            state.success_cycles += 1
            state.fail_cycles = 0

        if state.open_outage_id is None and state.fail_cycles >= int(settings["outage_start_fail_cycles"]):
            state.status = "offline"
            failed_targets = [c["target"] for c in checks if c["success"] == 0]
            state.open_outage_started_at = utcnow()
            state.open_outage_id = db.create_outage(state.open_outage_started_at, failed_targets, avg_latency(state.last_batch), state.last_telemetry)
            await maybe_send_telegram("outage_started", {"failed_targets": failed_targets})
        elif state.open_outage_id is not None and state.success_cycles >= int(settings["outage_recovery_success_cycles"]):
            ended_at = utcnow()
            start_dt = datetime.fromisoformat((state.open_outage_started_at or ended_at).replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
            duration_ms = int((end_dt - start_dt).total_seconds() * 1000)
            recovery_targets = [c["target"] for c in checks if c["success"] == 1]
            db.close_outage(state.open_outage_id, ended_at, duration_ms, recovery_targets, avg_latency(checks))
            await maybe_send_telegram("outage_recovered", {"duration_ms": duration_ms, "recovery_targets": recovery_targets})
            state.open_outage_id = None
            state.open_outage_started_at = None
            state.status = "online"
        else:
            state.status = "degraded" if any(c["success"] == 0 for c in checks) else "online"

        elapsed = time.perf_counter() - started
        await asyncio.sleep(max(0.05, float(settings["check_interval_seconds"]) - elapsed))

async def telemetry_loop() -> None:
    while state.running:
        settings = db.get_settings()
        if settings.get("starlink_telemetry_enabled"):
            data = await fetch_starlink_telemetry()
            state.last_telemetry = data
            db.insert_telemetry(data)
        await asyncio.sleep(float(settings.get("starlink_telemetry_interval_seconds", 10)))

async def fetch_starlink_telemetry() -> dict[str, Any]:
    """Fetch Starlink telemetry.

    Priority:
    1) HTTP diagnostics/debug pages from http://192.168.100.1 because modern Gen3/Gen4 kits
       expose useful Diagnostic Data in the local browser UI.
    2) Optional local gRPC module if the user installs it later.

    The app must never crash if telemetry is unavailable.
    """
    ts = utcnow()

    # Newer local web UI fallback. The exact page differs by firmware, so try several URLs
    # and extract the JSON object that contains Starlink diagnostic fields.
    # Note: on some firmware the browser page renders Diagnostic Data through internal JS/API,
    # so this collector tries both likely API-ish paths and normal pages.
    # First, check whether the actual Starlink gRPC port is reachable.
    attempts = []
    grpc_port_open = False
    grpc_module_installed = False
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("192.168.100.1", 9200), timeout=2.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        grpc_port_open = True
        attempts.append({"url": "tcp://192.168.100.1:9200", "status": "open"})
    except Exception as e:
        attempts.append({"url": "tcp://192.168.100.1:9200", "status": "closed_or_blocked", "error": str(e)[:160]})

    urls = [
        "http://192.168.100.1/support/debug",
        "http://192.168.100.1/support/advanced/debug",
        "http://192.168.100.1/debug",
        "http://192.168.100.1/diagnostics",
        "http://192.168.100.1/diagnostic",
        "http://192.168.100.1/api/status",
        "http://192.168.100.1/api/diagnostics",
        "http://192.168.100.1/api/diagnostic",
        "http://192.168.100.1/api/device",
        "http://192.168.100.1/",
    ]
    async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
        for url in urls:
            try:
                r = await client.get(url, headers={
                    "User-Agent": "Mozilla/5.0 DishPulse/1.0",
                    "Accept": "application/json,text/html,*/*",
                })
                attempts.append({"url": url, "status": r.status_code, "content_type": r.headers.get("content-type", ""), "bytes": len(r.text)})
                if r.status_code >= 400:
                    continue
                parsed = _extract_starlink_json(r.text)
                if parsed:
                    return _normalize_http_starlink_data(ts, parsed, source=url)
            except Exception as e:
                attempts.append({"url": url, "error": str(e)[:160]})

    # Optional gRPC fallback. It is intentionally not required, because it can break installs.
    # If it is absent, return a clean diagnostic message instead of an ugly Python import error.
    try:
        import importlib.util
        if importlib.util.find_spec("starlink_grpc") is not None:
            grpc_module_installed = True
            def blocking():
                import starlink_grpc  # type: ignore
                # Reuse the official default target: 192.168.100.1:9200.
                context = starlink_grpc.ChannelContext()
                try:
                    status, obstruction, alerts = starlink_grpc.status_data(context=context)
                    history = None
                    try:
                        # Last 60 seconds gives us richer ping/usage stats without being heavy.
                        history = starlink_grpc.history_stats(60, context=context)
                    except Exception as hist_error:
                        history = {"history_error": str(hist_error)}
                    return status, obstruction, alerts, history
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
            status, obstruction, alerts, history = await asyncio.to_thread(blocking)
            raw = {"source": "grpc", "grpc_port_open": grpc_port_open, "grpc_module_installed": grpc_module_installed, "status": status, "obstruction": obstruction, "alerts": alerts, "history": history}
            obstruction_value = status.get("fraction_obstructed")
            if obstruction_value is None:
                obstruction_value = obstruction.get("fraction_obstructed") or obstruction.get("valid_s")
            currently_obstructed = bool(status.get("currently_obstructed")) or bool(alerts.get("alert_obstructed")) or bool(alerts.get("obstructed"))
            return {
                "ts": ts,
                "reachable": 1,
                "state": str(status.get("state") or "CONNECTED"),
                "obstruction": obstruction_value,
                "currently_obstructed": 1 if currently_obstructed else 0,
                "uptime_seconds": status.get("uptime") or status.get("uptime_s"),
                "alerts": json.dumps(alerts, default=str),
                "latency_ms": status.get("pop_ping_latency_ms") or status.get("ping_latency_ms"),
                "raw_json": json.dumps(raw, default=str),
                "error": None,
            }
    except Exception as e:
        attempts.append({"grpc_error": str(e)[:160]})

    return {
        "ts": ts,
        "reachable": 0,
        "state": None,
        "obstruction": None,
        "currently_obstructed": 0,
        "uptime_seconds": None,
        "alerts": "{}",
        "latency_ms": None,
        "raw_json": json.dumps({"attempts": attempts, "grpc_port_open": grpc_port_open, "grpc_module_installed": grpc_module_installed}, default=str),
        "error": "No Starlink Diagnostic JSON found via HTTP. Check grpc_port_open and grpc_module_installed in raw_json. If grpc_port_open=true but grpc_module_installed=false, run: python -m pip install -r requirements-starlink.txt",
    }


def _extract_starlink_json(text: str) -> dict[str, Any] | None:
    """Extract diagnostic JSON from the Starlink local web UI/debug page."""
    candidates: list[str] = []

    # If the response itself is JSON.
    stripped = text.strip()
    if stripped.startswith("{"):
        candidates.append(stripped)

    # JSON block containing known diagnostic fields.
    markers = ["hardwareVersion", "softwareVersion", "alignmentStats", "disablementCode", "alerts"]
    for marker in markers:
        idx = text.find(marker)
        if idx == -1:
            continue
        start = text.rfind("{", 0, idx)
        if start == -1:
            continue
        # Walk forward and balance braces. This handles pretty JSON embedded in HTML.
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidates.append(text[start:i+1])
                        break

    for c in candidates:
        try:
            obj = json.loads(c)
            found = _find_diag_object(obj)
            if found:
                return found
        except Exception:
            continue
    return None


def _find_diag_object(obj: Any) -> dict[str, Any] | None:
    if isinstance(obj, dict):
        if any(k in obj for k in ("hardwareVersion", "softwareVersion", "alignmentStats", "disablementCode")):
            return obj
        for v in obj.values():
            found = _find_diag_object(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_diag_object(v)
            if found:
                return found
    return None


def _normalize_http_starlink_data(ts: str, data: dict[str, Any], source: str) -> dict[str, Any]:
    alerts = data.get("alerts") or {}
    alignment = data.get("alignmentStats") or {}
    obstructed = bool(alerts.get("obstructed"))
    state = data.get("disablementCode") or data.get("state") or data.get("status") or "HTTP_DIAGNOSTICS"
    raw = {"source": source, "diagnostic": data}
    # The local diagnostic page you pasted does not expose latency/uptime, but keeping
    # the columns ready makes the UI/API compatible with richer gRPC data later.
    return {
        "ts": ts,
        "reachable": 1,
        "state": str(state),
        "obstruction": 1.0 if obstructed else 0.0,
        "currently_obstructed": 1 if obstructed else 0,
        "uptime_seconds": data.get("uptime") or data.get("uptimeS") or data.get("uptime_seconds"),
        "alerts": json.dumps(alerts, default=str),
        "latency_ms": data.get("popPingLatencyMs") or data.get("pingLatencyMs"),
        "raw_json": json.dumps(raw, default=str),
        "error": None,
    }

async def run_speedtest_once() -> dict[str, Any]:
    ts = utcnow()
    try:
        def blocking():
            import speedtest  # type: ignore
            s = speedtest.Speedtest()
            s.get_best_server()
            download = s.download() / 1_000_000
            upload = s.upload() / 1_000_000
            res = s.results.dict()
            return download, upload, res.get("ping")
        download, upload, ping = await asyncio.to_thread(blocking)
        data = {"ts": ts, "provider": "speedtest-cli", "download_mbps": round(download, 2), "upload_mbps": round(upload, 2), "ping_ms": ping, "jitter_ms": None, "error": None}
    except Exception as e:
        data = {"ts": ts, "provider": "speedtest-cli", "download_mbps": None, "upload_mbps": None, "ping_ms": None, "jitter_ms": None, "error": str(e)[:500]}
    db.insert_speedtest(data)
    await maybe_send_telegram("speedtest", data)
    return data

async def speedtest_loop() -> None:
    last_run = 0.0
    while state.running:
        settings = db.get_settings()
        if settings.get("speedtest_enabled"):
            freq = max(1, int(settings.get("speedtest_frequency_hours", 6))) * 3600
            if time.time() - last_run >= freq:
                last_run = time.time()
                await run_speedtest_once()
        await asyncio.sleep(60)

async def cleanup_loop() -> None:
    while state.running:
        db.cleanup()
        await asyncio.sleep(3600)

async def maybe_send_telegram(event: str, payload: dict[str, Any]) -> None:
    settings = db.get_settings()
    if not settings.get("telegram_enabled"):
        return
    if event == "outage_started" and not settings.get("tg_outage_started"):
        return
    if event == "outage_recovered" and not settings.get("tg_outage_recovered"):
        return
    if event == "speedtest" and not settings.get("tg_speedtest"):
        return
    token = settings.get("telegram_bot_token")
    chat_id = settings.get("telegram_chat_id")
    if not token or not chat_id:
        return
    text = build_telegram_message(event, payload, settings)
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat_id, "text": text})
    except Exception:
        pass


def build_telegram_message(event: str, payload: dict[str, Any], settings: dict[str, Any]) -> str:
    if event == "outage_started":
        lines = ["🚨 DishPulse: Starlink outage started"]
        if settings.get("tg_include_targets"):
            lines.append("Failed targets: " + ", ".join(payload.get("failed_targets", [])))
        if settings.get("tg_include_starlink") and state.last_telemetry:
            lines.append(f"Starlink state: {state.last_telemetry.get('state') or 'unknown'}")
        return "\n".join(lines)
    if event == "outage_recovered":
        lines = ["✅ DishPulse: Starlink recovered"]
        if settings.get("tg_include_duration"):
            lines.append(f"Duration: {payload.get('duration_ms', 0) / 1000:.1f}s")
        if settings.get("tg_include_targets"):
            lines.append("Recovered targets: " + ", ".join(payload.get("recovery_targets", [])))
        return "\n".join(lines)
    if event == "speedtest":
        return f"📡 DishPulse speedtest\nDownload: {payload.get('download_mbps')} Mbps\nUpload: {payload.get('upload_mbps')} Mbps\nPing: {payload.get('ping_ms')} ms"
    return f"DishPulse event: {event}"
