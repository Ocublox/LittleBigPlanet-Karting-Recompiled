@echo off
rem Run the recompiled LittleBigPlanet Karting.
rem D:\LBPKBuild\vfs holds junctions into the RPCS3 install of NPUA80848:
rem   vfs\PS3_GAME, vfs\USRDIR, vfs\game\NPUA80848 -> ...\dev_hdd0\game\NPUA80848
rem Game writes therefore land in the real RPCS3 game folder.
rem Each launch's output goes to D:\LBPKBuild\logs\play_<date>_<time>.{out,err}.log,
rem and a crash writes a minidump to D:\LBPKBuild\crashes (port/main.cpp).
setlocal
set "PS3_VFS_ROOT=D:\LBPKBuild\vfs"
set "PS3_HDD1_ROOT=D:\LBPKBuild\vfs\cache"
set "PS3_DEV_FLASH=C:\Program Files\RPCS3\dev_flash"
set "PS3_REPORT_AV=1"
cd /d D:\LBPKBuild
if not exist "D:\LBPKBuild\logs" mkdir "D:\LBPKBuild\logs"
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%t"
echo Logging to D:\LBPKBuild\logs\play_%STAMP%.*.log
"D:\LBPKBuild\build\LBPKRecomp.exe" "D:\LBPKBuild\EBOOT.elf" %* > "D:\LBPKBuild\logs\play_%STAMP%.out.log" 2> "D:\LBPKBuild\logs\play_%STAMP%.err.log"
