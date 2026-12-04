@echo off
rem ============================================================================
rem  run_parallel_check.bat - tests whether several processes can read the same
rem  .wire file at the same time, and how much faster that is.
rem  How to use: drag ONE .wire file onto this file (or double-click and follow the question).
rem  The .wire file is only read, never changed or saved. No network access.
rem  The report contains numbers only. Results go to C:\amd_probe_out.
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

set "WIRE=%~1"
if not "%WIRE%"=="" goto :run
echo Drag a .wire file into this window, then press Enter.
set /p "WIRE=File: "
set "WIRE=%WIRE:"=%"

:run
echo.
echo File   : "%WIRE%"
echo Output : "%OUT%"
echo.
"%EXE%" parallel-check --wire "%WIRE%" --out "%OUT%"
echo.
echo ---------------------------------------------------------------------------
echo Report: "%OUT%\parallel_check_report_part1.txt"
echo Open it with Notepad, select ALL the text, copy it and paste it back.
echo ---------------------------------------------------------------------------
if defined AMD_NO_PAUSE goto :end
if exist "%OUT%\parallel_check_report_part1.txt" start "" notepad "%OUT%\parallel_check_report_part1.txt"
goto :end

:noexe
echo ERROR: cannot find "%EXE%"
echo Keep run_parallel_check.bat next to the amd folder (unzip the whole package).

:end
if not defined AMD_NO_PAUSE pause
endlocal
