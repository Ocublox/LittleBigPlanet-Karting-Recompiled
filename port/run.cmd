@echo off
rem Run the recompiled LittleBigPlanet Karting.
rem %LBPK_BUILD_DIR%\vfs holds junctions into the RPCS3 install of NPUA80848:
rem   vfs\PS3_GAME, vfs\USRDIR, vfs\game\NPUA80848 -> ...\dev_hdd0\game\NPUA80848
rem Game writes therefore land in the real RPCS3 game folder.
rem Each launch's output goes to %LBPK_BUILD_DIR%\logs\play_<date>_<time>.{out,err}.log,
rem and a crash writes a minidump to %LBPK_BUILD_DIR%\crashes (port/main.cpp).
rem LBPK_BUILD_DIR defaults to a folder named LBPKBuild next to this repository;
rem RPCS3_DIR (for the firmware) to C:\Program Files\RPCS3.
setlocal
if not defined LBPK_BUILD_DIR for %%d in ("%~dp0..\..") do set "LBPK_BUILD_DIR=%%~fd\LBPKBuild"
if not defined RPCS3_DIR set "RPCS3_DIR=%ProgramFiles%\RPCS3"
set "PS3_VFS_ROOT=%LBPK_BUILD_DIR%\vfs"
set "PS3_HDD1_ROOT=%LBPK_BUILD_DIR%\vfs\cache"
set "PS3_DEV_FLASH=%RPCS3_DIR%\dev_flash"
set "PS3_REPORT_AV=1"
cd /d "%LBPK_BUILD_DIR%"
if not exist "%LBPK_BUILD_DIR%\logs" mkdir "%LBPK_BUILD_DIR%\logs"
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%t"
echo Logging to %LBPK_BUILD_DIR%\logs\play_%STAMP%.*.log
"%LBPK_BUILD_DIR%\build\LBPKRecomp.exe" "%LBPK_BUILD_DIR%\EBOOT.elf" %* > "%LBPK_BUILD_DIR%\logs\play_%STAMP%.out.log" 2> "%LBPK_BUILD_DIR%\logs\play_%STAMP%.err.log"
