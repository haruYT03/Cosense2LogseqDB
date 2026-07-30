@echo off
cd /d "%~dp0"
echo Converting... please wait.
where py >nul 2>&1
if %errorlevel%==0 (
  py cosense2logseq.py export.json logseq_graph > log.txt 2>&1
) else (
  python cosense2logseq.py export.json logseq_graph > log.txt 2>&1
)
echo.
echo ---- result ----
type log.txt
echo ----------------
echo Done. Check log.txt for details.
pause
