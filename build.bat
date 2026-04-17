@echo off
setlocal

echo ============================================================
echo   RMSD_Cluster - Windows Standalone Build
echo ============================================================

:: ---------------------------------------------------------------------------
:: Python from the rmsd_cluster conda/miniforge environment
:: ---------------------------------------------------------------------------
set PYTHON=%USERPROFILE%\miniforge3\envs\rmsd_cluster\python.exe

if not exist "%PYTHON%" (
    echo ERROR: Python not found at:
    echo   %PYTHON%
    echo Please edit PYTHON= in this script to point at your environment.
    exit /b 1
)

echo Python : %PYTHON%
echo.

:: ---------------------------------------------------------------------------
:: Clean previous build artefacts
:: ---------------------------------------------------------------------------
echo Cleaning previous build...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist

:: ---------------------------------------------------------------------------
:: Run PyInstaller
:: ---------------------------------------------------------------------------
echo Building (this may take a few minutes)...
echo.

"%PYTHON%" -m PyInstaller RMSD_Cluster.spec --noconfirm

if %errorlevel% neq 0 (
    echo.
    echo ============================================================
    echo   BUILD FAILED  —  see output above for details
    echo ============================================================
    exit /b 1
)

echo.
echo ============================================================
echo   Build complete!
echo   Executable : dist\RMSD_Cluster\RMSD_Cluster.exe
echo   Folder     : dist\RMSD_Cluster\
echo.
echo   To distribute: zip the entire dist\RMSD_Cluster\ folder.
echo   Note: Windows Defender may flag the exe on first run.
echo         Right-click -> Properties -> Unblock if needed.
echo ============================================================

endlocal
