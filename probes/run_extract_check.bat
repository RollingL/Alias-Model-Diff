@echo off
rem ============================================================================
rem  run_extract_check.bat - milestone M1 check: extracts one .wire twice and compares.
rem  How to use: drag ONE representative .wire file onto this file.
rem  The .wire file is only read, never changed or saved. No network access.
rem  Results go to C:\amd_probe_out (plain English path on purpose).
rem ============================================================================
setlocal EnableExtensions
set "HERE=%~dp0"
set "EXE=%HERE%amd\amd.exe"
if not exist "%EXE%" goto :noexe

set "OUT=%SystemDrive%\amd_probe_out"
if defined AMD_OUT set "OUT=%AMD_OUT%"
if not exist "%OUT%\" mkdir "%OUT%" >nul 2>&1
if not exist "%OUT%\" set "OUT=%USERPROFILE%\amd_probe_out"
if not exist "%OUT%\" mkdir "%OUT%" >nul 2>&1

if "%~1"=="" goto :nofile
echo Real file : "%~1"
echo Output    : "%OUT%"
echo.
"%EXE%" extract-check --wire "%~1" --out "%OUT%"
goto :done

:nofile
echo No .wire file was given.
echo Close this window, then DRAG a .wire file onto run_extract_check.bat.
goto :end

:noexe
echo ERROR: cannot find "%EXE%"
echo Keep run_extract_check.bat next to the amd folder (unzip the whole package).
goto :end

:done
echo.
echo ---------------------------------------------------------------------------
echo Report: "%OUT%\extract_check_report_part1.txt"
echo Open it with Notepad, select ALL the text, copy it and paste it back.
echo ---------------------------------------------------------------------------
if defined AMD_NO_PAUSE goto :end
if exist "%OUT%\extract_check_report_part1.txt" start "" notepad "%OUT%\extract_check_report_part1.txt"

:end
if not defined AMD_NO_PAUSE pause
endlocal
