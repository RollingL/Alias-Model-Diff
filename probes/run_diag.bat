@echo off
rem ============================================================================
rem  run_diag.bat - details of ONE object from the last comparison (run_diff first).
rem  How to use: double-click this file, then paste the object name.
rem  Reads only the results of the last comparison. No .wire file is opened. No network access.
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

echo Paste the object path (or a unique part of its name) from the report, then press Enter.
set /p "NODE=Object: "
echo.
"%EXE%" diag --run-dir "%OUT%" --node "%NODE%"
echo.
echo ---------------------------------------------------------------------------
echo Report: "%OUT%\diag_report_part1.txt"
echo Open it with Notepad, select ALL the text, copy it and paste it back.
echo ---------------------------------------------------------------------------
if defined AMD_NO_PAUSE goto :end
if exist "%OUT%\diag_report_part1.txt" start "" notepad "%OUT%\diag_report_part1.txt"
goto :end

:noexe

set "OUT=%SystemDrive%\amd_probe_out"
if defined AMD_OUT set "OUT=%AMD_OUT%"
if not exist "%OUT%\" mkdir "%OUT%" >nul 2>&1
if not exist "%OUT%\" set "OUT=%USERPROFILE%\amd_probe_out"
if not exist "%OUT%\" mkdir "%OUT%" >nul 2>&1

set "OLD=%~1"
set "NEW=%~2"
if not "%OLD%"=="" if not "%NEW%"=="" goto :run

echo Step 1: drag the OLD version .wire file into this window, then press Enter.
set /p "OLD=OLD file: "
echo.
echo Step 2: drag the NEW version .wire file into this window, then press Enter.
set /p "NEW=NEW file: "
set "OLD=%OLD:"=%"
set "NEW=%NEW:"=%"

:run
echo.
echo Old file : "%OLD%"
echo New file : "%NEW%"
echo Output   : "%OUT%"
echo.
"%EXE%" diff --old "%OLD%" --new "%NEW%" --out "%OUT%" --deleted-wire
echo.
echo ---------------------------------------------------------------------------
echo Report: "%OUT%\diff_report_part1.txt"
echo Open it with Notepad, select ALL the text, copy it and paste it back.
echo Exported files (open them in Alias and VRED): "%OUT%\*_Diff.wire" and "%OUT%\*_Deleted.wire"
echo ---------------------------------------------------------------------------
if defined AMD_NO_PAUSE goto :end
if exist "%OUT%\diff_report_part1.txt" start "" notepad "%OUT%\diff_report_part1.txt"
goto :end

:noexe
echo ERROR: cannot find "%EXE%"
echo Keep run_diag.bat next to the amd folder (unzip the whole package).

:end
if not defined AMD_NO_PAUSE pause
endlocal
