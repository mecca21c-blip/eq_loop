@echo off
setlocal EnableExtensions
cd /d "%~dp0"

git rev-parse --is-inside-work-tree 1>nul 2>nul
if errorlevel 1 (
  echo [ERROR] This folder is not a git repository.
  exit /b 1
)

echo [1/3] git add -A
git add -A

git diff --cached --quiet
if errorlevel 1 (
  if "%~1"=="" (
    echo [2/3] git commit ^(default message: Update^)
    git commit -m "Update"
  ) else (
    echo [2/3] git commit
    git commit -m "%*"
  )
  if errorlevel 1 (
    echo [ERROR] Commit failed.
    exit /b 1
  )
) else (
  echo [2/3] Nothing new to commit. ^(Pushing existing commits only.^)
)

echo [3/3] git push origin main
git push -u origin main
if errorlevel 1 (
  echo.
  echo [ERROR] Push failed. On GitHub, create an empty repo named EQ_LOOP under mecca21c-blip,
  echo         then sign in when Git asks ^(HTTPS^) and run this batch again.
  echo         https://github.com/new
  exit /b 1
)

echo.
echo Done. Branch: main / Remote: origin
exit /b 0
