@echo off
rem Run the recompiled LittleBigPlanet Karting with the Tools menu (-debug):
rem scene export / whole-scene recording, Spam X, etc. Extra arguments are
rem passed through. Logs go to %LBPK_BUILD_DIR%\logs like run.cmd.
call "%~dp0run.cmd" -debug %*
