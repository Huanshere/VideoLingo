@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /D "%~dp0"

rem This file only makes sure uv exists. start.py finds, installs, repairs and starts VideoLingo.
set "ZH="
for /f %%I in ('powershell -NoProfile -Command "(Get-UICulture).TwoLetterISOLanguageName"') do if /I "%%I"=="zh" set "ZH=1"

where uv >nul 2>nul
if not errorlevel 1 goto uv_ready
if exist "%USERPROFILE%\.local\bin\uv.exe" goto uv_path
if defined ZH (echo 正在为当前用户安装 uv...) else (echo Installing uv for this user...)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; irm https://astral.sh/uv/install.ps1 | iex"
if errorlevel 1 goto uv_failed
:uv_path
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
:uv_ready

rem An existing Conda installation is used only when there is no VideoLingo venv.
if exist "%USERPROFILE%\.venvs\videolingo\Scripts\python.exe" goto start
if exist ".venv\Scripts\python.exe" goto start
where conda >nul 2>nul
if not errorlevel 1 call conda activate videolingo 2>nul

:start
if /I "%~1"=="--check-only" (
    uv run --no-project --python 3.12 start.py --check
    exit /b
)
if not exist "logs" mkdir "logs"
for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "LOGFILE=logs\videolingo_%%I.log"
uv run --no-project --python 3.12 start.py --log-file "%LOGFILE%"
set "STATUS=%errorlevel%"
pause
exit /b %STATUS%

:uv_failed
if defined ZH (echo uv 安装失败。请检查网络后重新双击 OneKeyStart.bat。) else (echo uv could not be installed. Check your connection and double-click OneKeyStart.bat again.)
pause
exit /b 1
