@echo off
chcp 65001 >nul
title CleanBoost - Setup on Windows
echo ============================================
echo  CleanBoost - Setup on Windows
echo  (Only needed once. After that, just git pull and run.)
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found!
  echo Download Python 3.11+ from: https://www.python.org/downloads/
  echo IMPORTANT: tick "Add python.exe to PATH" during install.
  pause
  exit /b 1
)

echo [1/3] Creating virtual environment .venv ...
rem ---------------------------------------------------------------
rem If the project folder was MOVED or RENAMED, the old .venv still
rem has launchers (pip.exe) with the PREVIOUS absolute path baked in.
rem pip then dies with:  Fatal error in launcher: Unable to create
rem process using '...OLD...\python.exe' ...  Detect that and rebuild.
rem ---------------------------------------------------------------
if exist ".venv\Scripts\pip.exe" (
  ".venv\Scripts\pip.exe" --version >nul 2>nul
  if errorlevel 1 (
    echo Existing .venv is broken - the project folder was moved/renamed.
    echo Rebuilding the virtual environment at the new location...
    rmdir /s /q .venv
  )
)
python -m venv .venv
if errorlevel 1 (
  echo [ERROR] Could not create .venv
  pause
  exit /b 1
)

echo [2/3] Installing libraries ...
rem Use "python -m pip" - NOT the pip.exe launcher. The launcher embeds
rem an absolute path and breaks when the folder moves; "python -m pip"
rem always works.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Failed to install libraries. Check your connection and retry.
  pause
  exit /b 1
)

echo [3/3] Verifying ...
".venv\Scripts\python.exe" check_env.py
".venv\Scripts\python.exe" -c "import psutil, yaml, customtkinter; print('OK - all libraries present')"

echo.
echo ============================================
echo  DONE!
echo  - Open the app: double-click run_cleanboost.bat
echo  - Full rights (recommended): right-click
echo    run_cleanboost.bat -^> Run as administrator
echo  - Schedule auto-clean: .venv\Scripts\python main.py schedule install
echo.
echo  Later updates: just run git_pull.bat, then double-click
echo  run_cleanboost.bat - new libraries install automatically.
echo  If you MOVE this project folder: just run this setup again
echo  (it detects and rebuilds the broken .venv automatically).
echo ============================================
pause
