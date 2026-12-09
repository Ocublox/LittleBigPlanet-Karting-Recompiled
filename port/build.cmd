@echo off
rem Configure and build LBPKRecomp with clang-cl + Ninja.
rem Lifted code lives in D:\LBPKBuild\recompiled, build output in D:\LBPKBuild\build
rem (both kept outside OneDrive on purpose).
setlocal
set "PORT=%~dp0"
set "SDK=%PORT%..\tools\ps3recomp"
set "BUILD=D:\LBPKBuild\build"
set "RECOMP=D:\LBPKBuild\recompiled"
set "SPU=D:\LBPKBuild\spu"
rem Lifted libsre (firmware LLE); leave the directory empty/missing for HLE SPURS.
set "PRX=D:\LBPKBuild\recomp_prx"

call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set "PATH=C:\Program Files\CMake\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

rem Configure every time: cheap, and keeps cache paths in sync with this script.
cmake -S "%PORT%." -B "%BUILD%" -G Ninja ^
  -DCMAKE_BUILD_TYPE=Release ^
  -DCMAKE_C_COMPILER=clang-cl -DCMAKE_CXX_COMPILER=clang-cl ^
  -DPS3RECOMP_DIR="%SDK%" -DRECOMP_DIR="%RECOMP%" -DSPU_DIR="%SPU%" -DLBPK_PRX_DIR="%PRX%" ^
  -DPython3_EXECUTABLE="%SDK%\.venv\Scripts\python.exe" >nul || exit /b 1
cmake --build "%BUILD%" %*
