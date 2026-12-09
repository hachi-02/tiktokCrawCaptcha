"""Automated verification suite for TikTok Food KOL Crawler, 5-Pillar Scorer, Lock, Retry & Gmail Report."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as fastapi_app
import db
import email_reporter
from job_manager import CrawlTaskError, execute_with_retry
from regions import VN_TZ
import scheduler
import scorer


def test_multi_run_discovery_dedup(tmp_path: Path) -> None:
    db_path = tmp_path / "dedup.db"
    db.init_db(db_path)

    res1 = asyncio.run(
        scheduler.run_discovery_workflow(
            region="hcm",
            mode="demo",
            target_new=3,
            min_followers=10_000,
            db_path=db_path,
            retry_delays=(0.0, 0.0, 0.0),
        )
    )
    res2 = asyncio.run(
        scheduler.run_discovery_workflow(
            region="hcm",
            mode="demo",
            target_new=3,
            min_followers=10_000,
            db_path=db_path,
            retry_delays=(0.0, 0.0, 0.0),
        )
    )

    assert res1["added_count"] == 3
    assert res2["added_count"] == 3
    assert set(res1["usernames"]).isdisjoint(set(res2["usernames"]))

    kols = db.list_kols(db_path=db_path)
    assert len(kols) == 6
    assert all(k["follower_count"] >= 10_000 for k in kols)


def test_five_pillar_scoring_and_comment_trust() -> None:
    now_dt = datetime.now(VN_TZ)
    y_ts = int((now_dt - timedelta(days=1)).timestamp())
    profile = {
        "username": "test_food_kol",
        "nickname": "Test Ẩm Thực",
        "region": "hcm",
        "bio": "Review quán ngon Sài Gòn Q1. Booking: test@gmail.com",
        "follower_count": 120_000,
        "heart_count": 3_200_000,
        "video_count": 150,
    }
    videos = [
        {
            "video_id": f"v_{i}",
            "desc": "Review quán phở ngon chuẩn vị Sài Gòn #reviewanngon",
            "create_time": y_ts - i * 2 * 86400,
            "views": 90_000,
            "likes": 6_500,
            "comments": 420,
            "shares": 210,
            "collects": 310,
        }
        for i in range(6)
    ]

    pos_comments = [
        {"comment_id": "c1", "video_id": "v_0", "comment_text": "Quán này ngon thật, review có tâm cực kỳ uy tín!", "digg_count": 500},
        {"comment_id": "c2", "video_id": "v_0", "comment_text": "Ăn rồi ngon lắm, đáng tiền.", "digg_count": 200},
    ]
    neg_comments = [
        {"comment_id": "c3", "video_id": "v_0", "comment_text": "Quán ăn dở tệ toàn bột ngọt, quảng cáo lố nhận tiền PR lùa gà!", "digg_count": 500},
        {"comment_id": "c4", "video_id": "v_0", "comment_text": "Chạy mất dép, không quay lại.", "digg_count": 250},
    ]

    kol_pos, _, _, _ = scorer.process_crawled_kol(
        profile, videos, pos_comments, target_region="hcm", use_llm=False, now_dt=now_dt
    )
    kol_neg, _, _, _ = scorer.process_crawled_kol(
        profile, videos, neg_comments, target_region="hcm", use_llm=False, now_dt=now_dt
    )

    assert kol_pos["is_food_kol"] is True
    assert kol_pos["trust_score"] >= 18.0
    assert kol_pos["positive_pct"] == 100.0
    assert kol_neg["trust_score"] < 10.0
    assert kol_neg["negative_pct"] == 100.0
    assert kol_pos["total_score"] > kol_neg["total_score"]

    # Non-food profile is locked to Tier C (also tests no false positive on "toàn quốc" vs "ốc")
    non_food_profile = {
        **profile,
        "username": "nonfood_vlog",
        "nickname": "Minh Anh Daily",
        "bio": "Daily vlog du lịch toàn quốc và thời trang tốc độ cao",
    }
    non_food_videos = [{**v, "desc": "Phối đồ đi làm cuối tuần toàn quốc #ootd"} for v in videos]
    kol_nf, _, _, _ = scorer.process_crawled_kol(
        non_food_profile, non_food_videos, [], target_region="hcm", use_llm=False, now_dt=now_dt
    )
    assert kol_nf["is_food_kol"] is False
    assert kol_nf["tier"] == "C"


def test_watchlist_daily_report_and_gmail_smtp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "daily.db"
    db.init_db(db_path)
    db.update_settings(
        {
            "smtp_host": "smtp.gmail.com",
            "smtp_port": "587",
            "smtp_sender_email": "bot@gmail.com",
            "smtp_app_password": "abcd efgh ijkl mnop",
            "report_recipient_email": "sep@company.vn",
        },
        db_path=db_path,
    )

    now_dt = datetime.now(VN_TZ)
    yesterday_dt = now_dt - timedelta(days=1)

    # Tracked KOL with yesterday baseline snapshot
    tracked_profile = {
        "username": "ansapsaigon_real",
        "nickname": "Ăn Sập Sài Gòn",
        "region": "hcm",
        "bio": "Review quán ngon Sài Gòn",
        "follower_count": 480_000,
        "heart_count": 14_000_000,
        "video_count": 410,
    }
    y_snap = {
        "snapshot_date": yesterday_dt.strftime("%Y-%m-%d"),
        "follower_count": 480_000,
        "delta_followers": 0,
        "delta_followers_pct": 0.0,
        "engagement_rate": 6.5,
        "delta_engagement": 0.0,
        "videos_yesterday_count": 0,
        "videos_yesterday_views": 0,
        "videos_yesterday": [],
        "growth_level": "Mới theo dõi",
    }
    db.upsert_kol_bundle(
        {**tracked_profile, "is_auto_tracked": True, "total_score": 85.0, "tier": "S"},
        [],
        [],
        y_snap,
        db_path=db_path,
    )

    # Untracked KOL should NOT appear in daily report
    db.upsert_kol_bundle(
        {
            "username": "cantho_monngon",
            "nickname": "Lúa Miền Tây",
            "region": "cantho",
            "follower_count": 112_000,
            "is_auto_tracked": False,
        },
        [],
        [],
        None,
        db_path=db_path,
    )

    smtp_mock = MagicMock()
    smtp_ctx = MagicMock()
    smtp_ctx.__enter__.return_value = smtp_mock
    smtp_ctx.__exit__.return_value = False
    monkeypatch.setattr(email_reporter.smtplib, "SMTP", MagicMock(return_value=smtp_ctx))

    res = asyncio.run(
        scheduler.run_daily_watchlist_report_workflow(
            mode="demo",
            trigger_source="auto_8am",
            db_path=db_path,
            retry_delays=(0.0, 0.0, 0.0),
            now_dt=now_dt,
        )
    )
    assert res["checked"] == 1
    assert res["email"]["sent"] is True
    assert smtp_mock.login.called
    assert smtp_mock.send_message.called

    sent_msg = smtp_mock.send_message.call_args[0][0]
    assert sent_msg["To"] == "sep@company.vn"
    assert "ansapsaigon_real" in sent_msg.as_string()

    report = db.get_daily_report(snapshot_date=now_dt.strftime("%Y-%m-%d"), db_path=db_path)
    assert len(report["rows"]) == 1
    row1 = report["rows"][0]
    assert row1["username"] == "ansapsaigon_real"
    assert row1["videos_yesterday_count"] >= 1
    first_delta = row1["delta_followers"]
    assert first_delta != 0

    # Re-run on SAME day must still compare against yesterday's baseline (not reset delta to 0)
    asyncio.run(
        scheduler.run_daily_watchlist_report_workflow(
            mode="demo",
            trigger_source="manual",
            db_path=db_path,
            retry_delays=(0.0, 0.0, 0.0),
            now_dt=now_dt,
        )
    )
    report2 = db.get_daily_report(snapshot_date=now_dt.strftime("%Y-%m-%d"), db_path=db_path)
    assert report2["rows"][0]["delta_followers"] != 0


def test_retry_three_times_and_error_notification(tmp_path: Path) -> None:
    db_path = tmp_path / "retry.db"
    db.init_db(db_path)

    attempts = 0

    async def always_timeout(_attempt: int) -> None:
        nonlocal attempts
        attempts += 1
        raise TimeoutError("Simulated TikTok timeout")

    with pytest.raises(CrawlTaskError) as exc_info:
        asyncio.run(
            execute_with_retry(
                always_timeout,
                job_type="MANUAL_REFRESH_KOL",
                target_kol="kol_loi_ket_noi",
                max_retries=3,
                retry_delays=(0.0, 0.0, 0.0),
                db_path=db_path,
            )
        )

    assert attempts == 4  # 1 initial attempt + 3 retries
    assert exc_info.value.error_code == "NETWORK_TIMEOUT"
    assert exc_info.value.retry_count == 3

    notifs = db.list_error_notifications(db_path=db_path)
    assert len(notifs) == 1
    assert notifs[0]["target_kol"] == "kol_loi_ket_noi"
    assert notifs[0]["retry_count"] == 3
    assert notifs[0]["error_code"] == "NETWORK_TIMEOUT"
    assert db.count_unread_errors(db_path=db_path) == 1

    db.mark_errors_read(db_path=db_path)
    assert db.count_unread_errors(db_path=db_path) == 0


def test_conflict_lock_409_and_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "api.db"
    monkeypatch.setenv("KOL_DB_PATH", str(db_path))
    monkeypatch.delenv("DISABLE_INITIAL_SEED", raising=False)

    with TestClient(fastapi_app.app) as client:
        # Dashboard & seeded KOLs
        dash = client.get("/api/dashboard")
        assert dash.status_code == 200
        djson = dash.json()
        assert djson["summary"]["total_kols"] == 6
        assert djson["summary"]["tracked_kols"] == 4

        kols_res = client.get("/api/kols")
        assert kols_res.status_code == 200
        assert kols_res.json()["count"] == 6

        detail_res = client.get("/api/kols/ansapsaigon_real")
        assert detail_res.status_code == 200
        assert len(detail_res.json()["comments"]) > 0

        # Password masking check in settings
        put_res = client.put(
            "/api/settings",
            json={
                "auto_crawl_enabled": True,
                "smtp_sender_email": "bot@gmail.com",
                "smtp_app_password": "secret_app_password",
                "report_recipient_email": "sep@company.vn",
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["settings"]["smtp_app_password"] == "********"
        assert put_res.json()["settings"]["has_smtp_password"] is True

        # Ensure file export routes are not present
        assert client.get("/api/reports/export.xlsx").status_code == 404

        # Simulate active AUTO_DAILY_REPORT lock -> manual re-crawl MUST return 409 Conflict
        scheduler.lock_manager.acquire("AUTO_DAILY_REPORT", mode="demo", total=4)
        scheduler.lock_manager.update(done=2, total=4)
        try:
            conflict_res = client.post(
                "/api/crawl/refresh",
                json={"usernames": ["ansapsaigon_real"], "mode": "demo"},
            )
            assert conflict_res.status_code == 409
            assert "Auto-Crawl" in conflict_res.json()["detail"]
        finally:
            scheduler.lock_manager.release()


def test_spider_overlay_script_and_fatal_session_guard(tmp_path: Path) -> None:
    import inspect
    import crawler_tiktok
    import spider_overlay

    launch_src = inspect.getsource(crawler_tiktok._launch_persistent_context)
    assert "--start-maximized" in launch_src
    assert '"chromium_sandbox": True' in launch_src
    assert "--no-sandbox" in launch_src
    assert "--disable-blink-features=AutomationControlled" not in launch_src
    assert 'common_args["no_viewport"] = True' in launch_src
    assert hasattr(crawler_tiktok, "_focus_and_maximize_window")

    script = spider_overlay.SPIDER_INIT_SCRIPT
    assert ".innerHTML" not in script
    assert "window.__foodkolSpider" in script
    assert "foodkol-spider-layer" in script
    assert "foodkol-ik-canvas" in script
    assert "solveKnee" in script
    assert "findDomFoothold" in script
    assert "fk-dom-magenta" in script
    assert "fk-dom-tilt-left" in script
    assert "foodkol-spider-hud" in script
    assert "pointer-events: none" in script

    db_path = tmp_path / "fatal_guard.db"
    db.init_db(db_path)
    calls = 0

    async def fatal_auth_gate(_attempt: int) -> None:
        nonlocal calls
        calls += 1
        raise CrawlTaskError(
            "SESSION_AUTH_REQUIRED",
            "TikTok yêu cầu xác minh tay.",
            is_fatal_session=True,
        )

    with pytest.raises(CrawlTaskError) as exc_info:
        asyncio.run(
            execute_with_retry(
                fatal_auth_gate,
                job_type="DISCOVER_NEW_KOL",
                target_kol="eatwpeach",
                max_retries=3,
                retry_delays=(0.0, 0.0, 0.0),
                db_path=db_path,
            )
        )

    assert calls == 1  # Must NOT re-hammer TikTok 3 extra times on CAPTCHA/auth gate
    assert exc_info.value.retry_count == 0


def test_streaming_tiktok_discovery_persists_partial_kols(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import crawler_tiktok

    db_path = tmp_path / "streaming.db"
    db.init_db(db_path)

    async def fake_discover_tiktok_kols(
        region: str,
        target_new: int,
        min_followers: int,
        existing_usernames: set[str],
        cursor_offset: int = 0,
        progress_cb=None,
        on_kol_crawled=None,
        retry_delays=(0.0, 0.0, 0.0),
        db_path=None,
    ):
        first_bundle = (
            {
                "username": "eatwpeach_live",
                "nickname": "Đào Eat With Peach",
                "bio": "Review quán ăn ngon Sài Gòn Q1. Booking: peach@food.vn",
                "follower_count": 215_000,
                "heart_count": 6_400_000,
                "video_count": 180,
            },
            [
                {
                    "video_id": "v_peach_1",
                    "desc": "Review quán bún bò ngon xuất sắc tại Sài Gòn #reviewanngon",
                    "create_time": int(datetime.now(VN_TZ).timestamp()) - 86400,
                    "views": 150_000,
                    "likes": 12_000,
                    "comments": 340,
                    "shares": 180,
                    "collects": 420,
                }
            ],
            [
                {
                    "comment_id": "cp1",
                    "video_id": "v_peach_1",
                    "comment_text": "Quán này ngon thật, review có tâm cực kỳ uy tín!",
                    "digg_count": 260,
                }
            ],
        )
        if on_kol_crawled:
            on_kol_crawled(first_bundle)
        # Simulate stopping on 2nd KOL due to uncompleted manual verification
        raise CrawlTaskError("SESSION_AUTH_REQUIRED", "Dừng ở kênh thứ 2.", is_fatal_session=True)

    monkeypatch.setattr(crawler_tiktok, "discover_tiktok_kols", fake_discover_tiktok_kols)

    res = asyncio.run(
        scheduler.run_discovery_workflow(
            region="hcm",
            mode="tiktok",
            target_new=2,
            min_followers=10_000,
            db_path=db_path,
            retry_delays=(0.0, 0.0, 0.0),
        )
    )

    assert res["added_count"] == 1
    saved = db.get_kol_by_username("eatwpeach_live", db_path=db_path)
    assert saved is not None
    assert saved["follower_count"] == 215_000
    assert saved["is_food_kol"] is True


def test_windows_selector_event_loop_proactor_bridge() -> None:
    """Ensure Playwright subprocess creation works even when uvicorn --reload uses SelectorEventLoop."""
    import sys
    import crawler_tiktok

    if sys.platform != "win32":
        return

    async def spawn_subproc() -> str:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "print('proactor_ok')",
            stdout=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        return out.decode("utf-8").strip()

    selector_loop = asyncio.SelectorEventLoop()
    try:
        # Direct subprocess on SelectorEventLoop raises NotImplementedError on Windows,
        # whereas _run_on_proactor_if_needed bridges cleanly to ProactorEventLoop.
        result = selector_loop.run_until_complete(
            crawler_tiktok._run_on_proactor_if_needed(spawn_subproc)
        )
        assert result == "proactor_ok"
    finally:
        selector_loop.close()


def test_captcha_gate_captures_screen_to_temp_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import crawler_tiktok

    captcha_db = tmp_path / "captcha_screen.db"

    shots = iter([b"\x89PNG\r\n\x1a\nFAKE_CAPTCHA_1", b"\x89PNG\r\n\x1a\nFAKE_CAPTCHA_2"])

    class FakePage:
        url = "https://www.tiktok.com/search?q=an+vat"

        async def bring_to_front(self) -> None:
            return None

        async def screenshot(self, type: str = "png") -> bytes:
            assert type == "png"
            return next(shots)

    visible_states = iter([True, True, False])
    sig_states = iter(
        [
            "https://captcha.example/img_1.jpg",
            "https://captcha.example/img_2.jpg",
        ]
    )
    events: list[str] = []
    clear_calls: list[str] = []
    real_clear = db.clear_captcha_screen

    def spy_clear(name: str = "screen", db_path: str | Path | None = None) -> None:
        clear_calls.append(name)
        real_clear(name=name, db_path=db_path)

    async def fake_visible(_page) -> bool:
        return next(visible_states, False)

    async def fake_sig(_page) -> str:
        return next(sig_states, "")

    async def fake_noop(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(crawler_tiktok, "_is_real_captcha_visible", fake_visible)
    monkeypatch.setattr(crawler_tiktok, "_get_captcha_image_signature", fake_sig)
    monkeypatch.setattr(crawler_tiktok, "clear_captcha_screen", spy_clear)
    monkeypatch.setattr(crawler_tiktok, "spider_park_for_captcha", fake_noop)
    monkeypatch.setattr(crawler_tiktok, "spider_say", fake_noop)
    monkeypatch.setattr(crawler_tiktok.asyncio, "sleep", fake_noop)

    asyncio.run(
        crawler_tiktok._check_ui_verification_gate(
            FakePage(),
            wait_seconds=5,
            progress_cb=events.append,
            captcha_db_path=captcha_db,
        )
    )

    assert captcha_db.exists()
    assert clear_calls == ["screen", "screen"]
    assert any("screen" in msg for msg in events)
    assert any("Phát hiện ảnh CAPTCHA mới" in msg for msg in events)

    record = db.get_captcha_screen("screen", db_path=captcha_db)
    assert record is not None
    assert record["name"] == "screen"
    assert record["image_blob"] == b"\x89PNG\r\n\x1a\nFAKE_CAPTCHA_2"
    assert record["page_url"] == "https://www.tiktok.com/search?q=an+vat"
    with db.get_conn(captcha_db) as conn:
        row_count = conn.execute("SELECT COUNT(*) FROM captcha_screens").fetchone()[0]
    assert row_count == 1
