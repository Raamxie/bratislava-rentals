@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM Use the project venv if present, otherwise the `py` launcher.
if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
) else (
    set "PY=py"
)

echo Fetching latest from GitHub...
git pull --rebase origin main
if errorlevel 1 (
    echo.
    echo Git pull failed. Fix the problem above, then run this again.
    pause
    exit /b 1
)

echo.
echo Running Facebook collector (all groups + Marketplace)...
echo The browser will open - log in / clear any checkpoint if prompted.
"%PY%" scripts\fb_collect.py --marketplace
if errorlevel 1 (
    echo.
    echo Collector failed. See the output above - usually a login or
    echo checkpoint wall. Nothing was committed.
    pause
    exit /b 1
)

echo.
echo Rebuilding static dashboard...
"%PY%" scripts\build_static.py
if errorlevel 1 (
    echo.
    echo Static build failed. The collector data is saved locally but
    echo was not pushed.
    pause
    exit /b 1
)

git add data\listings.json docs
git diff --cached --quiet
if not errorlevel 1 (
    echo.
    echo No changes to commit. Already up to date.
    pause
    exit /b 0
)

echo.
echo Committing and pushing...
git commit -m "Facebook collection run"
if errorlevel 1 (
    echo Commit failed.
    pause
    exit /b 1
)

git pull --rebase origin main
if errorlevel 1 (
    git rebase --abort
    echo.
    echo A conflict appeared while pushing - the bot probably committed
    echo fresh data in the meantime. Nothing was pushed. Just run this
    echo file again.
    pause
    exit /b 1
)

git push origin main
if errorlevel 1 (
    echo.
    echo Push failed. Your commit is saved locally - run this file again.
    pause
    exit /b 1
)

echo.
echo Done. GitHub Actions will re-scrape and refresh the live site.
pause
exit /b 0
