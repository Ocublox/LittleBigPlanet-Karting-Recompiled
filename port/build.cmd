@echo off
rem Configure and build LBPKRecomp with clang-cl + Ninja.
rem Lifted code lives in %LBPK_BUILD_DIR%\recompiled, build output in
rem %LBPK_BUILD_DIR%\build. LBPK_BUILD_DIR defaults to a folder named LBPKBuild
rem next to this repository (see port\lbpk_paths.py).
setlocal
set "PORT=%~dp0"
set "SDK=%PORT%..\tools\ps3recomp"
if not defined LBPK_BUILD_DIR for %%d in ("%PORT%..\..") do set "LBPK_BUILD_DIR=%%~fd\LBPKBuild"
rem If the work folder is a junction/symlink, use its target: CMake's cache
rem records one spelling of the path, and another spelling of the same folder
rem would reconfigure (and recompile) everything.
for /f "usebackq delims=" %%t in (`powershell -NoProfile -Command "$i = Get-Item -LiteralPath $env:LBPK_BUILD_DIR -ErrorAction SilentlyContinue; if ($i -and $i.LinkType) { @($i.Target)[0] } elseif ($i) { $i.FullName }"`) do set "LBPK_BUILD_DIR=%%t"
set "BUILD=%LBPK_BUILD_DIR%\build"
set "RECOMP=%LBPK_BUILD_DIR%\recompiled"
set "SPU=%LBPK_BUILD_DIR%\spu"
rem Lifted libsre (firmware LLE); leave the directory empty/missing for HLE SPURS.
set "PRX=%LBPK_BUILD_DIR%\recomp_prx"

rem Visual Studio's x64 build environment: VCVARS if set, else the newest
rem install that has the C++ tools AND clang-cl ("C++ Clang tools for
rem Windows"), found with vswhere. (No parenthesised block: the ")" in
rem %ProgramFiles(x86)% would end it early.)
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not defined VCVARS for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 Microsoft.VisualStudio.Component.VC.Llvm.Clang -property installationPath`) do set "VCVARS=%%i\VC\Auxiliary\Build\vcvars64.bat"
if not defined VCVARS echo Visual Studio with the C++ Clang tools not found: set VCVARS to its vcvars64.bat & exit /b 1
call "%VCVARS%" >nul || exit /b 1
set "PATH=%ProgramFiles%\CMake\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

rem Configure every time: cheap, and keeps cache paths in sync with this script.
cmake -S "%PORT%." -B "%BUILD%" -G Ninja ^
  -DCMAKE_BUILD_TYPE=Release ^
  -DCMAKE_C_COMPILER=clang-cl -DCMAKE_CXX_COMPILER=clang-cl ^
  -DPS3RECOMP_DIR="%SDK%" -DRECOMP_DIR="%RECOMP%" -DSPU_DIR="%SPU%" -DLBPK_PRX_DIR="%PRX%" ^
  -DPython3_EXECUTABLE="%SDK%\.venv\Scripts\python.exe" >nul || exit /b 1
cmake --build "%BUILD%" %*
