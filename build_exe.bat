@echo off
REM ============================================================
REM  build_exe.bat
REM  Builds camera_recorder_gui.py into a standalone NambRec.exe.
REM  Run this on Windows only. Python must already be installed.
REM ============================================================

echo ==============================================
echo   Building NambRec.exe from camera_recorder_gui.py
echo ==============================================
echo.

if not exist "camera_recorder_gui.py" (
    echo [ERROR] camera_recorder_gui.py not found.
    echo Place build_exe.bat in the same folder as camera_recorder_gui.py.
    pause
    exit /b 1
)

set ICON_ARG=
if exist "Logo_NambRec.ico" (
    echo [i] Logo_NambRec.ico found - it will be used as the app icon.
    set ICON_ARG=--icon=Logo_NambRec.ico --add-data "Logo_NambRec.ico;."
) else (
    echo [i] Logo_NambRec.ico not found in this folder - building without a custom icon.
    echo     Place Logo_NambRec.ico next to this script to brand the .exe and app window.
)

echo.
echo [1/5] Installing / updating required packages ...
python -m pip install --upgrade pyinstaller opencv-python pillow numpy psutil sounddevice imageio-ffmpeg noisereduce
if errorlevel 1 (
    echo [ERROR] Failed to install required packages.
    echo Please make sure Python and pip are installed correctly.
    pause
    exit /b 1
)

echo.
echo [2/5] Locating OpenCV's face-detection data (needed for Auto Zoom) ...
set CV2_DATA=
for /f "delims=" %%i in ('python -c "import cv2, os; print(os.path.join(os.path.dirname(cv2.__file__), 'data'))"') do set CV2_DATA=%%i

set CV2_DATA_ARG=
if exist "%CV2_DATA%" (
    echo [i] Found: %CV2_DATA%
    set CV2_DATA_ARG=--add-data "%CV2_DATA%;cv2\data"
) else (
    echo [i] Could not locate OpenCV's data folder - Auto Zoom will quietly
    echo     disable itself at runtime if this happens (no crash).
)

echo.
echo [3/5] Locating a portable ffmpeg binary (needed to combine audio+video) ...
set FFMPEG_PATH=
for /f "delims=" %%i in ('python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"') do set FFMPEG_PATH=%%i

set FFMPEG_ARG=
if exist "%FFMPEG_PATH%" (
    echo [i] Found: %FFMPEG_PATH%
    set FFMPEG_ARG=--add-binary "%FFMPEG_PATH%;."
) else (
    echo [i] Could not locate a portable ffmpeg binary - recordings with audio
    echo     will quietly fall back to video-only (no crash).
)

echo.
echo [4/5] Building NambRec.exe (this may take a minute) ...
python -m PyInstaller --onefile --windowed --name NambRec %ICON_ARG% %CV2_DATA_ARG% %FFMPEG_ARG% camera_recorder_gui.py
if errorlevel 1 (
    echo [ERROR] Build failed. See the error message above.
    pause
    exit /b 1
)

echo.
echo [5/5] Done!
echo Your executable is at: dist\NambRec.exe
echo Copy dist\NambRec.exe to any Windows 11 machine and run it directly.
echo (No need to install Python, OpenCV, etc. on the target machine.)
echo.
echo Want an installer that lets people choose "Create a Desktop icon"?
echo See NambRec_setup.iss (build it with Inno Setup) in this folder.
echo.
pause
