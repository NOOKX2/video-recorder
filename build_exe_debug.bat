@echo off
REM ============================================================
REM  build_exe_debug.bat
REM  Same as build_exe.bat, but keeps the console window visible
REM  so you can actually SEE the Python error if NambRec crashes
REM  on startup. Use this once to diagnose a crash, then go back
REM  to build_exe.bat for the normal (silent/windowed) build.
REM
REM  IMPORTANT: run this from an already-open Command Prompt, then
REM  run the resulting dist\NambRec_debug.exe from that same
REM  Command Prompt too (don't double-click it in Explorer) --
REM  otherwise the console closes before you can read the error.
REM ============================================================

echo ==============================================
echo   DEBUG build (console visible) of NambRec
echo ==============================================
echo.

if not exist "camera_recorder_gui.py" (
    echo [ERROR] camera_recorder_gui.py not found.
    echo Place this script in the same folder as camera_recorder_gui.py.
    pause
    exit /b 1
)

set ICON_ARG=
if exist "Logo_NambRec.ico" set ICON_ARG=--icon=Logo_NambRec.ico --add-data "Logo_NambRec.ico;."

set CV2_DATA=
for /f "delims=" %%i in ('python -c "import cv2, os; print(os.path.join(os.path.dirname(cv2.__file__), 'data'))"') do set CV2_DATA=%%i
set CV2_DATA_ARG=
if exist "%CV2_DATA%" set CV2_DATA_ARG=--add-data "%CV2_DATA%;cv2\data"

set FFMPEG_PATH=
for /f "delims=" %%i in ('python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"') do set FFMPEG_PATH=%%i
set FFMPEG_ARG=
if exist "%FFMPEG_PATH%" set FFMPEG_ARG=--add-binary "%FFMPEG_PATH%;."

echo Building NambRec_debug.exe with console enabled ...
python -m PyInstaller --onefile --console --name NambRec_debug %ICON_ARG% %CV2_DATA_ARG% %FFMPEG_ARG% camera_recorder_gui.py
if errorlevel 1 (
    echo [ERROR] Build failed -- see the message above, that's the actual problem.
    pause
    exit /b 1
)

echo.
echo Done. Now run it from THIS SAME Command Prompt window:
echo     dist\NambRec_debug.exe
echo.
echo Whatever traceback/error prints, copy it and share it to get this fixed.
echo.
pause
