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
REM Capture the pre-rebase HEAD and merge-base first: during a conflicted
REM rebase HEAD points at origin/main, but these refs still exist. The
REM initial pull can conflict on data/listings.json (a bot run landed
REM while a local Facebook run was unpushed), so resolve it with the
REM semantic merge instead of aborting before the collector ever runs.
set "LOCAL_HEAD="
for /f %%H in ('git rev-parse HEAD') do set "LOCAL_HEAD=%%H"
set "MERGE_BASE="
for /f %%H in ('git merge-base HEAD origin/main') do set "MERGE_BASE=%%H"
git pull --rebase origin main
if not errorlevel 1 set "FIRST_PULL_OK=1"
if not defined FIRST_PULL_OK if exist ".git\rebase-merge" if defined LOCAL_HEAD if defined MERGE_BASE (
    echo.
    echo Rebase conflict - auto-merging generated data...
    "%PY%" scripts\merge_listings.py %MERGE_BASE% %LOCAL_HEAD% origin/main data\listings.json
    if not errorlevel 1 (
        git add data\listings.json docs
        set "GIT_EDITOR=true"
        git rebase --continue
        if not errorlevel 1 set "FIRST_PULL_OK=1"
    )
)
if not defined FIRST_PULL_OK (
    if exist ".git\rebase-merge" git rebase --abort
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

REM Capture the pre-rebase HEAD and merge-base first: during a conflicted
REM rebase HEAD points at origin/main, but these refs still exist.
set "LOCAL_HEAD="
for /f %%H in ('git rev-parse HEAD') do set "LOCAL_HEAD=%%H"
set "MERGE_BASE="
for /f %%H in ('git merge-base HEAD origin/main') do set "MERGE_BASE=%%H"

git pull --rebase origin main
if errorlevel 1 (
    set "PULL_FAILED=1"
    REM data/listings.json + docs/index.html are generated files, so a
    REM textual conflict usually means the bot only refreshed timestamps
    REM while this run added Facebook listings. Merge semantically and
    REM regenerate the dashboard instead of losing one side.
    if exist ".git\rebase-merge" if defined LOCAL_HEAD if defined MERGE_BASE (
        echo.
        echo Rebase conflict - auto-merging generated data...
        "%PY%" scripts\merge_listings.py %MERGE_BASE% %LOCAL_HEAD% origin/main data\listings.json
        if not errorlevel 1 (
            "%PY%" scripts\build_static.py
            if not errorlevel 1 (
                git add data\listings.json docs
                set "GIT_EDITOR=true"
                git rebase --continue
                if not errorlevel 1 set "REBASE_OK=1"
            )
        )
    )
)

if defined PULL_FAILED (
    if not defined REBASE_OK (
        git rebase --abort
        echo.
        echo A conflict appeared while pushing - the bot probably committed
        echo fresh data in the meantime. Nothing was pushed. Just run this
        echo file again.
        pause
        exit /b 1
    )
)

git push origin main
if errorlevel 1 (
    echo.
    echo Push failed. Your commit is saved locally - run this file again.
    pause
    exit /b 1
)

REM Notify only now that the collection is pushed (see
REM scripts/notify_pending.py). Pull first so a cloud commit landing
REM in between is not overwritten by the claim commit.
git pull --rebase origin main
if errorlevel 1 (
    if exist ".git\rebase-merge" git rebase --abort
    echo Notification deferred: pull failed. Run this file again.
    pause
    exit /b 1
)
"%PY%" scripts\notify_pending.py
if errorlevel 1 (
    echo Notification failed - listings stay pending for the next run.
) else (
    "%PY%" scripts\build_static.py
    git add data\listings.json docs
    git diff --cached --quiet
    if errorlevel 1 (
        git commit -m "Notify new listings"
        git push origin main
        if errorlevel 1 echo Notification claim push failed - listings stay pending for the next run.
    )
)

echo.
echo Done. GitHub Actions will re-scrape and refresh the live site.
pause
exit /b 0
