@echo off
title AAROH Unified Local Backend Server
echo Starting AAROH server on port 8787...
echo.

rem Verify a real Python 3 installation (Windows Store stub returns exit code != 0)
python -c "import sys; assert sys.version_info[0] >= 3" >nul 2>nul
if %errorlevel%==0 (
  python "%~dp0server\aaroh_server.py"
  goto :end
)

py -3 -c "import sys; assert sys.version_info[0] >= 3" >nul 2>nul
if %errorlevel%==0 (
  py -3 "%~dp0server\aaroh_server.py"
  goto :end
)

python3 -c "import sys; assert sys.version_info[0] >= 3" >nul 2>nul
if %errorlevel%==0 (
  python3 "%~dp0server\aaroh_server.py"
  goto :end
)

echo Real Python 3 was not found - using built-in Windows PowerShell server.
echo NOTE: To allow a second computer on the same Wi-Fi to connect without
echo Administrator privileges, install Python 3 from https://www.python.org/
echo (check "Add python.exe to PATH") and re-run this script.
echo.
powershell -ExecutionPolicy Bypass -File "%~dp0server\aaroh-server.ps1" -Port 8787 -BindHost localhost

:end
pause
