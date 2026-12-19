@echo off
rem Start LegendPlex Analyzer on Windows.
rem
rem On first use this script creates a Python environment outside the application folder
rem (%LOCALAPPDATA%\legendplex-analyzer\venv, or the folder named in LEGENDPLEX_ANALYZER_VENV) and installs the
rem packages listed in pyproject.toml. Later starts reuse that environment. Arguments are passed to the
rem application, for example:  run.bat --port 8800 --no-browser
setlocal EnableExtensions

set "HERE=%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "OMP_NUM_THREADS=1"
set "OPENBLAS_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"
if not defined LEGENDPLEX_ANALYZER_VENV set "LEGENDPLEX_ANALYZER_VENV=%LOCALAPPDATA%\legendplex-analyzer\venv"

set "PY="
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY=python"
    )
)
if not defined PY (
    echo LegendPlex Analyzer needs Python 3.10 or later, and none was found on this computer.
    echo Install Python from https://www.python.org ^(tick "Add python.exe to PATH"^) and start again.
    pause
    exit /b 1
)

set "VPY="
for /f "usebackq delims=" %%P in (`%PY% "%HERE%legendplex_analyzer\server\bootstrap.py" --venv "%LEGENDPLEX_ANALYZER_VENV%"`) do set "VPY=%%P"
if not defined VPY (
    echo The Python environment of LegendPlex Analyzer could not be prepared; see the messages above.
    pause
    exit /b 1
)
if not exist "%VPY%" (
    echo The Python environment of LegendPlex Analyzer could not be prepared; see the messages above.
    pause
    exit /b 1
)

set "PYTHONPATH=%HERE:~0,-1%;%PYTHONPATH%"
"%VPY%" -m legendplex_analyzer %*
if errorlevel 1 pause
endlocal
