@echo off
cd /d "%~dp0"
docker compose build || goto error
docker compose run --rm --no-deps radar python /app/radar.py --setup || goto error
docker compose up -d || goto error
echo ResellerRadar started. Open the address from /web in Telegram.
pause
exit /b 0
:error
echo Docker startup failed. Check Docker Desktop and the messages above.
pause
exit /b 1
