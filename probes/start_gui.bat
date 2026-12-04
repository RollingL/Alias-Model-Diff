@echo off
rem ============================================================================
rem  start_gui.bat - opens the Alias Model Diff window (graphical interface).
rem  How to use: double-click this file.
rem  Your .wire files are only read, never changed. No network access.
rem ============================================================================
setlocal EnableExtensions
set "EXE=%~dp0AliasModelDiff\AliasModelDiff.exe"
if not exist "%EXE%" goto :noexe
start "" "%EXE%"
goto :end

:noexe
echo ERROR: cannot find "%EXE%"
echo Keep start_gui.bat next to the AliasModelDiff and amd folders (unzip the whole package).
pause

:end
endlocal
