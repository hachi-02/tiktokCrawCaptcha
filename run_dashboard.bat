@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   FoodKOL Radar - TikTok Food KOL Crawler ^& Daily Report
echo   Mo trinh duyet tai: http://127.0.0.1:8000
echo ============================================================
start "" "http://127.0.0.1:8000"
python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
pause

cd d:\LOTRINH_JD\KOLCRAW_TEST_TIKTOK
python -m uvicorn app:app --host 127.0.0.1 --port 8000