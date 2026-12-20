@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "BR_JSON_ASCII=1"
set "BR_BASE=%LOCALAPPDATA%\BuildingReview"
if /i not "%LOCALAPPDATA:#!sandbox=%"=="%LOCALAPPDATA%" set "BR_BASE=%USERPROFILE%\AppData\Local\BuildingReview"
if defined BUILDING_REVIEW_HOME set "BR_BASE=%BUILDING_REVIEW_HOME%"
set "BR_PY="
set "BR_SWITCH="
set "BR_FALLBACK="
if exist "%BR_BASE%\venv\Scripts\python.exe" (
 set "BR_CURRENT=%BR_BASE%\venv\Scripts\python.exe"
 call :test_interpreter
)
for %%V in (312 311 313) do (
 set "BR_CURRENT=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
 call :test_interpreter
 set "BR_CURRENT=%USERPROFILE%\AppData\Local\Programs\Python\Python%%V\python.exe"
 call :test_interpreter
 set "BR_CURRENT=%ProgramFiles%\Python%%V\python.exe"
 call :test_interpreter
)
if defined BR_PY goto :execute
for /f "delims=" %%A in ('%SystemRoot%\System32\where.exe $PATH:py.exe 2^>nul') do (
 set "BR_LAUNCHER=%%A"
 call :launcher
)
if not defined BR_PY for /f "delims=" %%A in ('%SystemRoot%\System32\where.exe $PATH:python.exe 2^>nul') do (
 set "BR_CURRENT=%%A"
 call :test_interpreter
)
:execute
if not defined BR_PY set "BR_PY=%BR_FALLBACK%"
if not defined BR_PY (
 echo {"status":"python_missing","next":"Install 64-bit Python 3.12 or specify an existing Python 3.11-3.13 x64 interpreter."}
 exit /b 2
)
"%BR_PY%" %BR_SWITCH% -B -X utf8 "%~dp0doctor.py" --task auto
exit /b %errorlevel%
:launcher
if defined BR_PY exit /b
if /i "%BR_LAUNCHER%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\py.exe" exit /b
for %%V in (3.12 3.11 3.13) do (
 if not defined BR_PY (
  "%BR_LAUNCHER%" -%%V -B -X utf8 -c "import sys;sys.exit(0 if sys.maxsize>2**32 else 2)" >nul 2>nul
  if not errorlevel 1 (
   set "BR_PY=%BR_LAUNCHER%"
   set "BR_SWITCH=-%%V"
  )
 )
)
exit /b
:test_interpreter
if defined BR_PY exit /b
if not exist "%BR_CURRENT%" exit /b
if /i "%BR_CURRENT%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" exit /b
"%BR_CURRENT%" -B -X utf8 -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12),(3,13)) and sys.maxsize>2**32 else 2)" >nul 2>nul
if errorlevel 1 exit /b
if not defined BR_FALLBACK set "BR_FALLBACK=%BR_CURRENT%"
"%BR_CURRENT%" -B -X utf8 -c "import pymupdf,PIL,win32com.client" >nul 2>nul
if not errorlevel 1 set "BR_PY=%BR_CURRENT%"
exit /b
