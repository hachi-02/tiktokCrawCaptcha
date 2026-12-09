"""FastAPI application serving REST APIs and interactive TikTok Food KOL Dashboard."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import crawler_demo
import db
import email_reporter
from job_manager import CrawlConflictError
from regions import REGIONS
import scheduler

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

load_dotenv(BASE_DIR / ".env")


class DiscoverRequest(BaseModel):
    region: str = "hcm"
    mode: Literal["demo", "tiktok"] = "demo"
    target_new: int = Field(default=5, ge=1, le=100)
    min_followers: int = Field(default=10_000, ge=0, le=10_000_000)


class RefreshRequest(BaseModel):
    usernames: list[str] = Field(min_length=1)
    mode: Literal["demo", "tiktok"] = "demo"


class DailyReportRunRequest(BaseModel):
    mode: Literal["demo", "tiktok"] = "demo"


class TrackUpdateRequest(BaseModel):
    is_auto_tracked: bool


class TrackBatchRequest(BaseModel):
    usernames: list[str] | None = None
    is_auto_tracked: bool


class SettingsUpdateRequest(BaseModel):
    auto_crawl_enabled: bool | None = None
    auto_crawl_time: str | None = None
    auto_crawl_mode: Literal["demo", "tiktok"] | None = None
    min_followers: int | None = Field(default=None, ge=0)
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_sender_email: str | None = None
    smtp_app_password: str | None = None
    report_recipient_email: str | None = None


class SendEmailRequest(BaseModel):
    date: str | None = None


class MarkReadRequest(BaseModel):
    ids: list[int] | None = None


def _mask_settings(raw: dict[str, str]) -> dict[str, object]:
    has_pw = bool((raw.get("smtp_app_password") or "").strip())
    masked = dict(raw)
    masked["smtp_app_password"] = "********" if has_pw else ""
    masked["has_smtp_password"] = has_pw
    return masked


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if os.getenv("DISABLE_INITIAL_SEED") != "1":
        crawler_demo.seed_initial_demo_if_empty()

    stop_event = asyncio.Event()
    sched_task = asyncio.create_task(scheduler.scheduler_background_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        sched_task.cancel()
        try:
            await sched_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="TikTok Food KOL Intelligence & Daily Report",
    version="2.0.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/dashboard")
async def get_dashboard() -> dict:
    raw_settings = db.get_settings()
    return {
        "regions": list(REGIONS.values()),
        "summary": db.get_dashboard_summary(),
        "settings": _mask_settings(raw_settings),
        "job_state": scheduler.lock_manager.snapshot(),
        "unread_errors_count": db.count_unread_errors(),
        "recent_logs": db.get_crawl_logs(12),
    }


@app.get("/api/kols")
async def get_kols(
    region: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    follower_tier: str | None = Query(default=None),
    search: str | None = Query(default=None),
    tracked_only: bool = Query(default=False),
) -> dict:
    items = db.list_kols(
        region=region,
        tier=tier,
        follower_tier=follower_tier,
        search=search,
        tracked_only=tracked_only,
    )
    return {"count": len(items), "items": items}


@app.get("/api/kols/{username}")
async def get_kol_detail(username: str) -> dict:
    detail = db.get_kol_detail(username)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy KOL @{username}.")
    return detail


@app.patch("/api/kols/{username}/track")
async def toggle_kol_track(username: str, payload: TrackUpdateRequest) -> dict:
    ok = db.set_kol_tracked(username, payload.is_auto_tracked)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy KOL @{username}.")
    return {"username": username, "is_auto_tracked": payload.is_auto_tracked}


@app.post("/api/kols/track-batch")
async def track_batch(payload: TrackBatchRequest) -> dict:
    updated = db.set_batch_tracked(payload.usernames, payload.is_auto_tracked)
    return {"updated": updated, "is_auto_tracked": payload.is_auto_tracked}


@app.delete("/api/kols/{username}")
async def remove_kol(username: str) -> dict:
    ok = db.delete_kol(username)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy KOL @{username}.")
    return {"deleted": True, "username": username}


@app.post("/api/crawl/discover")
async def start_discover_crawl(payload: DiscoverRequest) -> dict:
    if payload.region not in REGIONS and payload.region != "all":
        raise HTTPException(status_code=400, detail="Khu vực không hợp lệ.")
    try:
        scheduler.lock_manager.acquire(
            "DISCOVER_NEW_KOL",
            mode=payload.mode,
            region=payload.region,
            total=payload.target_new,
            message=f"Đang bắt đầu săn {payload.target_new} KOL mới...",
        )
    except CrawlConflictError as err:
        raise HTTPException(status_code=409, detail=err.detail)

    asyncio.create_task(
        scheduler.run_discovery_workflow(
            region=payload.region,
            mode=payload.mode,
            target_new=payload.target_new,
            min_followers=payload.min_followers,
            lock_already_acquired=True,
        )
    )
    return {"started": True, "job_state": scheduler.lock_manager.snapshot()}


@app.post("/api/crawl/refresh")
async def start_refresh_kols(payload: RefreshRequest) -> dict:
    try:
        scheduler.lock_manager.acquire(
            "MANUAL_REFRESH_KOL",
            mode=payload.mode,
            total=len(payload.usernames),
            message=f"Đang chuẩn bị cập nhật {len(payload.usernames)} KOL cũ...",
        )
    except CrawlConflictError as err:
        raise HTTPException(status_code=409, detail=err.detail)

    asyncio.create_task(
        scheduler.run_manual_refresh_workflow(
            usernames=payload.usernames,
            mode=payload.mode,
            lock_already_acquired=True,
        )
    )
    return {"started": True, "job_state": scheduler.lock_manager.snapshot()}


@app.post("/api/crawl/daily-report")
async def start_daily_report_run(payload: DailyReportRunRequest) -> dict:
    tracked = db.list_kols(tracked_only=True)
    try:
        scheduler.lock_manager.acquire(
            "AUTO_DAILY_REPORT",
            mode=payload.mode,
            total=len(tracked),
            message=f"Đang chạy Auto-Crawl kiểm tra {len(tracked)} KOL theo dõi & gửi báo cáo...",
        )
    except CrawlConflictError as err:
        raise HTTPException(status_code=409, detail=err.detail)

    asyncio.create_task(
        scheduler.run_daily_watchlist_report_workflow(
            mode=payload.mode,
            trigger_source="manual",
            lock_already_acquired=True,
        )
    )
    return {"started": True, "job_state": scheduler.lock_manager.snapshot()}


@app.post("/api/tiktok/login-session")
async def start_tiktok_login() -> dict:
    try:
        scheduler.lock_manager.acquire(
            "TIKTOK_LOGIN",
            mode="tiktok",
            total=1,
            message="Đang mở cửa sổ Chrome để sếp đăng nhập TikTok...",
        )
    except CrawlConflictError as err:
        raise HTTPException(status_code=409, detail=err.detail)

    asyncio.create_task(scheduler.run_tiktok_login_workflow())
    return {"started": True, "job_state": scheduler.lock_manager.snapshot()}


@app.put("/api/settings")
async def save_settings(payload: SettingsUpdateRequest) -> dict:
    updates: dict[str, object] = {}
    data = payload.model_dump(exclude_none=True)
    for k, v in data.items():
        if k == "smtp_app_password":
            # Keep previously saved password if UI submits masked placeholder or empty string
            if str(v).strip() in ("", "********"):
                continue
        updates[k] = v

    saved = db.update_settings(updates)
    return {"settings": _mask_settings(saved)}


@app.get("/api/reports/daily")
async def get_daily_report(
    date: str | None = Query(default=None),
    region: str | None = Query(default=None),
) -> dict:
    return db.get_daily_report(snapshot_date=date, region=region)


@app.post("/api/reports/send-email")
async def trigger_send_report_email(payload: SendEmailRequest) -> dict:
    report_data = db.get_daily_report(snapshot_date=payload.date)
    settings = db.get_settings()
    return await email_reporter.send_daily_report_email(report_data, settings)


@app.get("/api/notifications/errors")
async def get_error_notifications() -> dict:
    return {
        "unread_count": db.count_unread_errors(),
        "notifications": db.list_error_notifications(limit=30),
    }


@app.post("/api/notifications/errors/read")
async def read_error_notifications(payload: MarkReadRequest) -> dict:
    updated = db.mark_errors_read(payload.ids)
    return {"marked_read": updated, "unread_count": db.count_unread_errors()}
