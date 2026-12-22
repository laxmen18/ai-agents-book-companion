@echo off
cd /d "%~dp0"
set OLLAMA_NUM_PARALLEL=8
set /p PY=<results\python_path.txt
"%PY%" batch1.py --quick > results\quick_log.txt 2>&1
type results\quick_log.txt
echo QUICK RUN FINISHED >> results\quick_log.txt
echo.
echo Quick run finished. Claude reads results\quick_log.txt.
pause
