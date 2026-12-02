@echo off
rem ============================================================================
rem  probe_00_env.bat - Alias Model Diff, milestone M0, step 1.
rem  Needs no Python. Only reads file names under the Autodesk folder; it does
rem  not change anything and does not use the network.
rem  Result: probe_00_report.txt next to this file (usually 20-60 lines).
rem  Text is ASCII only on purpose, so it works with any Windows code page.
rem ============================================================================
setlocal EnableExtensions EnableDelayedExpansion
set "ROOT=C:\Program Files\Autodesk"
if defined AMD_ROOT set "ROOT=%AMD_ROOT%"
set "MAXLINES=400"
set "OUT=%~dp0probe_00_report.txt"
set "W=%TEMP%\amd_p00_%RANDOM%"
set "LIST=%W%_files.txt"
set "DIRS=%W%_dirs.txt"
set "RAW=%W%_raw.txt"
set "HITS=%W%_hits.txt"

echo Searching "%ROOT%" ... this can take a minute, please wait.
dir /s /b /a-d "%ROOT%" > "%LIST%" 2>nul
dir /s /b /ad "%ROOT%" > "%DIRS%" 2>nul
call :report > "%RAW%" 2>&1

del "%OUT%" >nul 2>&1
call :cap > "%OUT%" 2>nul
if not exist "%OUT%" set "OUT=%TEMP%\probe_00_report.txt"
if not exist "%OUT%" call :cap > "%OUT%"
del "%LIST%" "%DIRS%" "%RAW%" "%HITS%" >nul 2>&1

echo.
type "%OUT%"
echo.
echo ---------------------------------------------------------------------------
echo Report saved to: "%OUT%"
echo Open it with Notepad, select ALL the text, copy it and paste it back.
echo ---------------------------------------------------------------------------
if not defined AMD_NO_PAUSE pause
endlocal
exit /b 0

rem ---------------------------------------------------------------------------
:cap
rem Print at most MAXLINES lines of RAW (the last line says whether it was cut).
set /a N=0
set /a LIM=MAXLINES-1
for /f "usebackq delims=" %%L in ("%RAW%") do (
  set /a N+=1
  if !N! LEQ !LIM! echo(%%L
)
if !N! GTR !LIM! (echo [cut: !N! lines in total, first !LIM! shown]) else (echo [end of report, !N! lines])
goto :eof

rem ---------------------------------------------------------------------------
:report
echo === AMD probe_00 v1 ===
for /f "delims=" %%L in ('ver') do echo OS: %%L
powershell -NoProfile -Command "$c=Get-CimInstance Win32_ComputerSystem; $o=Get-CimInstance Win32_OperatingSystem; 'SYS: RAM_GB={0:N1} CPU_threads={1} build={2} arch={3}' -f ($c.TotalPhysicalMemory/1GB),$c.NumberOfLogicalProcessors,$o.BuildNumber,$o.OSArchitecture" 2>nul
if errorlevel 1 echo SYS: unknown - powershell failed; arch=%PROCESSOR_ARCHITECTURE% threads=%NUMBER_OF_PROCESSORS%
if not exist "%ROOT%\" echo ROOT: "%ROOT%" NOT FOUND - is Alias installed somewhere else?
if not exist "%ROOT%\" goto :eof
set "TOPS="
for /f "delims=" %%D in ('dir /b /ad "%ROOT%" 2^>nul') do set "TOPS=!TOPS! [%%D]"
echo ROOT: "%ROOT%" contains:!TOPS:~0,200!

set "SRC=%LIST%"
set "RX=\\alias_api_om.*\.pyd$"
call :find PYD 8
if defined FIRST call :samedir "!FIRST!"
set "RX=\\alias_api.*\.pyd$"
call :find PYD_ANY 6
set "RX=\\pythonw*[0-9.]*\.exe$"
call :find PYEXE 10
set "RX=\\python3[0-9]*\.dll$"
call :find PYDLL 10
set "RX=\\open_model\.py$"
call :find OPENMODEL 4
if defined FIRST call :lic "!FIRST!"
set "RX=\\alias_api_om\\__init__\.pyi$"
call :find STUBS 4
set "RX=\\Alias\.exe$"
call :find ALIASEXE 4
if defined FIRST call :ver "!FIRST!"
set "SRC=%DIRS%"
set "RX=\\python_api$"
call :find PYAPIDIR 4
echo === end ===
goto :eof

rem ---------------------------------------------------------------------------
:find
rem %1 = tag, %2 = how many to show. Uses RX (findstr regex) and SRC (list file).
set /a CNT=0
set "FIRST="
set "TAG=%1"
findstr /i /r /c:"%RX%" "%SRC%" > "%HITS%" 2>nul
for /f "usebackq delims=" %%P in ("%HITS%") do (
  set /a CNT+=1
  if !CNT! EQU 1 set "FIRST=%%P"
  if !CNT! LEQ %2 (
    set "EXTRA="
    if /i "!TAG!"=="PYD" call :pyver "%%P"
    if /i "!TAG!"=="PYD_ANY" call :pyver "%%P"
    echo %1: "%%P" %%~zP bytes!EXTRA!
  )
)
if !CNT! EQU 0 echo %1: none found
if !CNT! GTR %2 echo %1: !CNT! found in total, first %2 shown
goto :eof

rem ---------------------------------------------------------------------------
:samedir
rem Python files sitting in the same folder as the first alias_api_om pyd.
set "SD="
for /f "delims=" %%F in ('dir /b /a-d "%~dp1python*.exe" "%~dp1python*.dll" 2^>nul') do set "SD=!SD! %%F"
if defined SD echo PYD_DIR_HAS:!SD:~0,300!
if not defined SD echo PYD_DIR_HAS: no python dll or exe next to the pyd
goto :eof

rem ---------------------------------------------------------------------------
:pyver
rem Which pythonXY.dll does this .pyd import? That tells the Python version.
set "EXTRA= needs:"
for %%V in (3 39 310 311 312 313 314 315) do (
  findstr /i /m /c:"python%%V.dll" "%~1" >nul 2>&1
  if not errorlevel 1 set "EXTRA=!EXTRA! python%%V.dll"
)
goto :eof

rem ---------------------------------------------------------------------------
:lic
rem Show how the bundled example passes the license information.
set /a LN=0
for /f "usebackq delims=" %%L in (`findstr /n /i "set_license_information product_key product_version" "%~1" 2^>nul`) do (
  set /a LN+=1
  if !LN! LEQ 8 echo LICLINE: %%L
)
if !LN! EQU 0 echo LICLINE: no set_license_information line in open_model.py
goto :eof

rem ---------------------------------------------------------------------------
:ver
set "AMD_P00_FILE=%~1"
powershell -NoProfile -Command "$v=(Get-Item -LiteralPath $env:AMD_P00_FILE).VersionInfo; 'ALIASVER: product={0} file={1}' -f $v.ProductVersion,$v.FileVersion" 2>nul
if errorlevel 1 echo ALIASVER: unknown
goto :eof
