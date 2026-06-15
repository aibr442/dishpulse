import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Body
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .db import db
from .monitor import state, monitor_loop, telemetry_loop, speedtest_loop, cleanup_loop, run_speedtest_once

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="DishPulse", version="0.1.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

_tasks: list[asyncio.Task] = []

@app.on_event("startup")
async def startup() -> None:
    _tasks.extend([
        asyncio.create_task(monitor_loop()),
        asyncio.create_task(telemetry_loop()),
        asyncio.create_task(speedtest_loop()),
        asyncio.create_task(cleanup_loop()),
    ])

@app.on_event("shutdown")
async def shutdown() -> None:
    state.running = False
    for t in _tasks:
        t.cancel()

@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/status")
async def api_status() -> dict[str, Any]:
    return {
        "status": state.status,
        "fail_cycles": state.fail_cycles,
        "success_cycles": state.success_cycles,
        "last_batch": state.last_batch,
        "summary": db.summary(),
        "telemetry": db.latest_telemetry(),
        "speedtests": db.latest_speedtests(5),
    }

@app.get("/api/settings")
async def api_get_settings() -> dict[str, Any]:
    return db.get_settings()

@app.post("/api/settings")
async def api_update_settings(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    before = db.get_settings()
    updated = db.update_settings(payload)
    if payload.get("autostart_enabled") != before.get("autostart_enabled"):
        set_autostart(bool(payload.get("autostart_enabled")))
    return updated

@app.get("/api/checks")
async def api_checks(limit: int = 200) -> list[dict[str, Any]]:
    return db.latest_checks(limit)

@app.get("/api/outages")
async def api_outages(limit: int = 100) -> list[dict[str, Any]]:
    return db.latest_outages(limit)

@app.get("/api/analytics")
async def api_analytics() -> dict[str, Any]:
    return db.analytics()

@app.get("/api/speedtests")
async def api_speedtests(limit: int = 50) -> list[dict[str, Any]]:
    return db.latest_speedtests(limit)

@app.post("/api/speedtest/run")
async def api_speedtest_run() -> dict[str, Any]:
    return await run_speedtest_once()

@app.post("/api/starlink/fetch")
async def api_starlink_fetch() -> dict[str, Any]:
    from .monitor import fetch_starlink_telemetry
    data = await fetch_starlink_telemetry()
    state.last_telemetry = data
    db.insert_telemetry(data)
    return data

@app.get("/api/starlink/history")
async def api_starlink_history(limit: int = 60) -> list[dict[str, Any]]:
    return db.latest_telemetry_rows(limit)

@app.post("/api/telegram/test")
async def api_telegram_test() -> dict[str, str]:
    from .monitor import maybe_send_telegram
    await maybe_send_telegram("speedtest", {"download_mbps": "test", "upload_mbps": "test", "ping_ms": "test"})
    return {"ok": "sent-if-telegram-is-configured"}


def set_autostart(enabled: bool) -> None:
    # Windows-only convenience. If it fails, the UI setting still saves; user can run as admin if needed.
    if sys.platform != "win32":
        return
    task_name = "DishPulse"
    project = Path("C:/projects/dishpulse")
    run_ps1 = project / "run.ps1"
    if enabled:
        cmd = [
            "schtasks", "/Create", "/F", "/SC", "ONLOGON", "/TN", task_name,
            "/TR", f'powershell.exe -ExecutionPolicy Bypass -File "{run_ps1}"'
        ]
    else:
        cmd = ["schtasks", "/Delete", "/F", "/TN", task_name]
    try:
        subprocess.run(cmd, check=False, capture_output=True, text=True)
    except Exception:
        pass
