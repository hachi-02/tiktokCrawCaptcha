"""Workflow orchestrator (discovery, manual refresh, 08:00 AM watchlist report) & asyncio scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import crawler_demo
import crawler_tiktok
import db
import email_reporter
from job_manager import CrawlConflictError, CrawlLockManager, CrawlTaskError, execute_with_retry
from regions import VN_TZ, get_region_label
import scorer

lock_manager = CrawlLockManager()


async def run_discovery_workflow(
    *,
    region: str = "hcm",
    mode: str = "demo",
    target_new: int = 5,
    min_followers: int = 10_000,
    db_path: str | Path | None = None,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    lock_already_acquired: bool = False,
) -> dict[str, Any]:
    """Discover target_new NEW Food KOLs in the chosen region without repeating existing ones."""
    if not lock_already_acquired:
        lock_manager.acquire(
            "DISCOVER_NEW_KOL",
            mode=mode,
            region=region,
            total=target_new,
            message=f"Đang săn {target_new} KOL mới tại {get_region_label(region)}...",
        )

    started_at = datetime.now(VN_TZ).isoformat()
    added_usernames: list[str] = []
    status = "success"
    summary_msg = ""

    try:
        existing = db.get_existing_usernames(db_path=db_path)
        settings = db.get_settings(db_path=db_path)
        cursor_offset = int(settings.get("discovery_cursor_offset") or 0)

        def _save_single_discovered(bundle: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]) -> None:
            profile, videos, comments = bundle
            uname = profile["username"].lstrip("@").strip().lower()
            kol_rec, norm_videos, classified_cmts, _ = scorer.process_crawled_kol(
                profile,
                videos,
                comments,
                target_region=region,
                prev_snapshot=None,
                source_mode=mode,
                is_auto_tracked=False,
                use_llm=(mode == "tiktok"),
                create_snapshot=False,
            )
            db.upsert_kol_bundle(kol_rec, norm_videos, classified_cmts, None, db_path=db_path)
            if uname not in added_usernames:
                added_usernames.append(uname)
            lock_manager.update(
                done=len(added_usernames),
                total=max(target_new, 1),
                message=f"Đã lưu @{uname} ({len(added_usernames)}/{target_new} KOL mới)...",
            )

        if mode == "tiktok":
            await crawler_tiktok.discover_tiktok_kols(
                region=region,
                target_new=target_new,
                min_followers=min_followers,
                existing_usernames=existing,
                cursor_offset=cursor_offset,
                progress_cb=lambda d, t, m: lock_manager.update(done=d, total=max(t, 1), message=m),
                on_kol_crawled=_save_single_discovered,
                retry_delays=retry_delays,
                db_path=db_path,
            )
        else:
            bundles = await execute_with_retry(
                lambda _attempt: asyncio.sleep(
                    0.15,
                    result=crawler_demo.demo_discover_region(
                        region=region,
                        target_new=target_new,
                        min_followers=min_followers,
                        existing_usernames=existing,
                    ),
                ),
                job_type="DISCOVER_NEW_KOL",
                target_kol=f"khu_vuc_{region}",
                max_retries=3,
                retry_delays=retry_delays,
                progress_cb=lambda msg: lock_manager.update(message=msg),
                db_path=db_path,
            )
            for bundle in bundles:
                _save_single_discovered(bundle)

        db.update_settings({"discovery_cursor_offset": str(cursor_offset + 1)}, db_path=db_path)
        summary_msg = (
            f"Đã săn thêm {len(added_usernames)} KOL mới tại {get_region_label(region)} "
            f"(nguồn {mode.upper()})."
        )
        return {"added_count": len(added_usernames), "usernames": added_usernames, "summary": summary_msg}
    except CrawlTaskError as err:
        status = "error"
        summary_msg = err.reason
        return {"added_count": len(added_usernames), "usernames": added_usernames, "summary": summary_msg, "error": err.reason}
    except Exception as exc:
        status = "error"
        summary_msg = f"Lỗi săn KOL mới ({type(exc).__name__}): {exc}"
        db.add_error_notification(
            job_type="DISCOVER_NEW_KOL",
            target_kol=f"khu_vuc_{region}",
            error_code="DATA_PARSE_ERROR",
            reason=summary_msg,
            retry_count=3,
            db_path=db_path,
        )
        return {"added_count": len(added_usernames), "usernames": added_usernames, "summary": summary_msg, "error": summary_msg}
    finally:
        finished_at = datetime.now(VN_TZ).isoformat()
        db.add_crawl_log(
            job_type="DISCOVER_NEW_KOL",
            region=region,
            mode=mode,
            status=status,
            summary=summary_msg or "Hoàn tất săn KOL mới.",
            started_at=started_at,
            finished_at=finished_at,
            db_path=db_path,
        )
        lock_manager.release(summary_msg)


async def run_manual_refresh_workflow(
    *,
    usernames: list[str],
    mode: str = "demo",
    db_path: str | Path | None = None,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    simulate_fail_users: set[str] | None = None,
    lock_already_acquired: bool = False,
) -> dict[str, Any]:
    """Re-crawl selected existing KOLs to refresh stats, comments, and 5-pillar scores."""
    cleaned = [u.lstrip("@").strip().lower() for u in usernames if u.strip()]
    if not lock_already_acquired:
        lock_manager.acquire(
            "MANUAL_REFRESH_KOL",
            mode=mode,
            total=len(cleaned),
            message=f"Đang cập nhật lại {len(cleaned)} KOL cũ...",
        )

    started_at = datetime.now(VN_TZ).isoformat()
    updated: list[str] = []
    failed: list[dict[str, str]] = []
    status = "success"
    summary_msg = ""

    try:
        if mode == "tiktok":
            def _save_single_refreshed(bundle: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]) -> None:
                profile, videos, comments = bundle
                uname = profile["username"].lower()
                existing_kol = db.get_kol_by_username(uname, db_path=db_path)
                kol_rec, norm_videos, classified_cmts, _ = scorer.process_crawled_kol(
                    profile,
                    videos,
                    comments,
                    target_region=existing_kol["region"] if existing_kol else "nationwide",
                    prev_snapshot=None,
                    source_mode="tiktok",
                    is_auto_tracked=bool(existing_kol["is_auto_tracked"]) if existing_kol else False,
                    use_llm=True,
                    create_snapshot=False,
                )
                db.upsert_kol_bundle(kol_rec, norm_videos, classified_cmts, None, db_path=db_path)
                if uname not in updated:
                    updated.append(uname)
                lock_manager.update(done=len(updated), total=max(len(cleaned), 1))

            await crawler_tiktok.refresh_tiktok_kols(
                cleaned,
                job_type="MANUAL_REFRESH_KOL",
                progress_cb=lambda d, t, m: lock_manager.update(done=d, total=max(t, 1), message=m),
                on_kol_crawled=_save_single_refreshed,
                retry_delays=retry_delays,
                db_path=db_path,
            )
        else:
            total = len(cleaned)
            for idx, uname in enumerate(cleaned, 1):
                lock_manager.update(
                    done=idx - 1,
                    total=max(total, 1),
                    message=f"Đang crawl cập nhật @{uname} ({idx}/{total})...",
                )
                existing_kol = db.get_kol_by_username(uname, db_path=db_path)
                should_fail = bool(simulate_fail_users and uname in simulate_fail_users)
                try:
                    profile, videos, comments = await execute_with_retry(
                        lambda _attempt, u=uname, ek=existing_kol, sf=should_fail: asyncio.sleep(
                            0.05,
                            result=crawler_demo.demo_fetch_single_kol(
                                u,
                                existing_kol=ek,
                                simulate_fail=sf,
                                apply_daily_drift=False,
                            ),
                        ),
                        job_type="MANUAL_REFRESH_KOL",
                        target_kol=uname,
                        max_retries=3,
                        retry_delays=retry_delays,
                        progress_cb=lambda msg: lock_manager.update(message=msg),
                        db_path=db_path,
                    )
                    kol_rec, norm_videos, classified_cmts, _ = scorer.process_crawled_kol(
                        profile,
                        videos,
                        comments,
                        target_region=existing_kol["region"] if existing_kol else "nationwide",
                        prev_snapshot=None,
                        source_mode="demo",
                        is_auto_tracked=bool(existing_kol["is_auto_tracked"]) if existing_kol else False,
                        use_llm=False,
                        create_snapshot=False,
                    )
                    db.upsert_kol_bundle(kol_rec, norm_videos, classified_cmts, None, db_path=db_path)
                    updated.append(uname)
                except CrawlTaskError as err:
                    failed.append({"username": uname, "error_code": err.error_code, "reason": err.reason})
                lock_manager.update(done=idx, total=max(total, 1))

        if failed and not updated:
            status = "error"
        elif failed:
            status = "partial"

        summary_msg = f"Đã cập nhật {len(updated)}/{len(cleaned)} KOL cũ" + (
            f" ({len(failed)} KOL lỗi sau 3 lần retry)." if failed else "."
        )
        return {"updated": updated, "failed": failed, "summary": summary_msg}
    except CrawlTaskError as err:
        status = "error"
        summary_msg = err.reason
        return {"updated": updated, "failed": failed, "summary": summary_msg, "error": err.reason}
    finally:
        finished_at = datetime.now(VN_TZ).isoformat()
        db.add_crawl_log(
            job_type="MANUAL_REFRESH_KOL",
            region="selected",
            mode=mode,
            status=status,
            summary=summary_msg or "Hoàn tất cập nhật KOL.",
            started_at=started_at,
            finished_at=finished_at,
            db_path=db_path,
        )
        lock_manager.release(summary_msg)


async def run_daily_watchlist_report_workflow(
    *,
    mode: str = "demo",
    trigger_source: str = "manual",
    db_path: str | Path | None = None,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    now_dt: datetime | None = None,
    lock_already_acquired: bool = False,
) -> dict[str, Any]:
    """Crawl all watched KOLs, compare against yesterday's snapshot, and send Gmail daily report."""
    tracked = db.list_kols(tracked_only=True, db_path=db_path)
    if not lock_already_acquired:
        lock_manager.acquire(
            "AUTO_DAILY_REPORT",
            mode=mode,
            total=len(tracked),
            message=f"Đang chạy báo cáo tăng trưởng ({len(tracked)} KOL theo dõi)...",
        )

    ref_dt = now_dt or datetime.now(VN_TZ)
    today_str = ref_dt.strftime("%Y-%m-%d")
    started_at = ref_dt.isoformat()
    checked_count = 0
    failed_count = 0
    status = "success"
    summary_msg = ""
    email_res: dict[str, Any] = {"sent": False, "email_status": "not_configured", "message": ""}

    try:
        if not tracked:
            summary_msg = "Chưa có KOL nào được bật Theo dõi 8h sáng. Vui lòng tích chọn KOL cần theo dõi."
            return {"checked": 0, "failed": 0, "email": email_res, "summary": summary_msg}

        lock_manager.update(done=0, total=len(tracked))
        usernames = [k["username"] for k in tracked]

        if mode == "tiktok":
            bundles = await crawler_tiktok.refresh_tiktok_kols(
                usernames,
                job_type="AUTO_DAILY_REPORT",
                progress_cb=lambda d, t, m: lock_manager.update(done=d, total=max(t, 1), message=m),
                retry_delays=retry_delays,
                db_path=db_path,
            )
            bundle_map = {b[0]["username"].lower(): b for b in bundles}
            for idx, kol_row in enumerate(tracked, 1):
                uname = kol_row["username"].lower()
                if uname not in bundle_map:
                    failed_count += 1
                    continue
                profile, videos, comments = bundle_map[uname]
                prev_snap = db.get_previous_snapshot(uname, today_str, db_path=db_path)
                kol_rec, norm_videos, classified_cmts, snap_dict = scorer.process_crawled_kol(
                    profile,
                    videos,
                    comments,
                    target_region=kol_row["region"],
                    prev_snapshot=prev_snap,
                    source_mode="tiktok",
                    is_auto_tracked=True,
                    now_dt=ref_dt,
                    use_llm=True,
                    create_snapshot=True,
                )
                db.upsert_kol_bundle(kol_rec, norm_videos, classified_cmts, snap_dict, db_path=db_path)
                checked_count += 1
                lock_manager.update(done=idx, total=len(tracked))
        else:
            for idx, kol_row in enumerate(tracked, 1):
                uname = kol_row["username"].lower()
                lock_manager.update(
                    done=idx - 1,
                    total=len(tracked),
                    message=f"Đang kiểm tra tăng trưởng @{uname} ({idx}/{len(tracked)})...",
                )
                try:
                    profile, videos, comments = await execute_with_retry(
                        lambda _attempt, u=uname, kr=kol_row: asyncio.sleep(
                            0.05,
                            result=crawler_demo.demo_fetch_single_kol(
                                u,
                                existing_kol=kr,
                                now_dt=ref_dt,
                                apply_daily_drift=True,
                            ),
                        ),
                        job_type="AUTO_DAILY_REPORT",
                        target_kol=uname,
                        max_retries=3,
                        retry_delays=retry_delays,
                        progress_cb=lambda msg: lock_manager.update(message=msg),
                        db_path=db_path,
                    )
                    prev_snap = db.get_previous_snapshot(uname, today_str, db_path=db_path)
                    kol_rec, norm_videos, classified_cmts, snap_dict = scorer.process_crawled_kol(
                        profile,
                        videos,
                        comments,
                        target_region=kol_row["region"],
                        prev_snapshot=prev_snap,
                        source_mode="demo",
                        is_auto_tracked=True,
                        now_dt=ref_dt,
                        use_llm=False,
                        create_snapshot=True,
                    )
                    db.upsert_kol_bundle(kol_rec, norm_videos, classified_cmts, snap_dict, db_path=db_path)
                    checked_count += 1
                except CrawlTaskError:
                    failed_count += 1
                lock_manager.update(done=idx, total=len(tracked))

        report_data = db.get_daily_report(snapshot_date=today_str, db_path=db_path)
        settings = db.get_settings(db_path=db_path)
        lock_manager.update(message="Đang tổng hợp và gửi báo cáo qua Gmail...")
        email_res = await email_reporter.send_daily_report_email(
            report_data,
            settings,
            db_path=db_path,
            retry_delays=tuple(min(d, 5.0) for d in retry_delays),
        )

        updates = {"last_report_at": datetime.now(VN_TZ).isoformat()}
        if trigger_source == "auto_8am":
            updates["last_auto_run_date"] = today_str
        db.update_settings(updates, db_path=db_path)

        if failed_count > 0 or email_res["email_status"] == "failed":
            status = "partial"
        summary_msg = (
            f"Đã kiểm tra {checked_count}/{len(tracked)} KOL theo dõi ngày {today_str}. "
            f"{email_res['message']}"
        )
        return {"checked": checked_count, "failed": failed_count, "email": email_res, "summary": summary_msg}
    except CrawlTaskError as err:
        status = "error"
        summary_msg = err.reason
        return {"checked": checked_count, "failed": failed_count, "email": email_res, "summary": summary_msg, "error": err.reason}
    finally:
        finished_at = datetime.now(VN_TZ).isoformat()
        db.add_crawl_log(
            job_type="AUTO_DAILY_REPORT",
            region="watchlist",
            mode=mode,
            status=status,
            summary=summary_msg or "Hoàn tất báo cáo hằng ngày.",
            started_at=started_at,
            finished_at=finished_at,
            db_path=db_path,
        )
        lock_manager.release(summary_msg)


async def run_tiktok_login_workflow() -> None:
    try:
        res = await crawler_tiktok.open_tiktok_login_session()
        lock_manager.release(res.get("message", "Đã lưu phiên đăng nhập TikTok."))
    except Exception as exc:
        reason = f"Lỗi mở trình duyệt đăng nhập TikTok: {exc}"
        db.add_error_notification(
            job_type="TIKTOK_LOGIN",
            target_kol="tiktok_session",
            error_code="BROWSER_ERROR",
            reason=reason,
            retry_count=0,
        )
        lock_manager.release(reason)


async def scheduler_background_loop(
    stop_event: asyncio.Event,
    db_path: str | Path | None = None,
) -> None:
    """Poll every 30s and trigger 08:00 AM Vietnam-time daily report when enabled."""
    while not stop_event.is_set():
        try:
            settings = db.get_settings(db_path=db_path)
            if settings.get("auto_crawl_enabled") == "true" and lock_manager.state == "IDLE":
                now_vn = datetime.now(VN_TZ)
                today_str = now_vn.strftime("%Y-%m-%d")
                target_str = (settings.get("auto_crawl_time") or "08:00").strip()
                try:
                    hh, mm = (int(part) for part in target_str.split(":", 1))
                except ValueError:
                    hh, mm = 8, 0

                if (now_vn.hour, now_vn.minute) >= (hh, mm) and settings.get("last_auto_run_date") != today_str:
                    db.update_settings({"last_auto_run_date": today_str}, db_path=db_path)
                    await run_daily_watchlist_report_workflow(
                        mode=settings.get("auto_crawl_mode") or "demo",
                        trigger_source="auto_8am",
                        db_path=db_path,
                    )
        except CrawlConflictError:
            pass
        except Exception as exc:
            db.add_error_notification(
                job_type="SCHEDULER_08AM",
                target_kol="auto_scheduler",
                error_code="DATA_PARSE_ERROR",
                reason=f"Lỗi vòng lặp lập lịch 08:00 sáng: {exc}",
                retry_count=0,
                db_path=db_path,
            )

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            continue
