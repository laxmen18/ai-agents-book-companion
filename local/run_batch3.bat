@echo off
cd /d "%~dp0"
set /p PY=<results\python_path.txt
set WAIT_LOG=%~dp0results\run_batch2_log.txt
title Book measurements - batch 3 and reruns - leave open
"%PY%" -u run_batch.py batch3.py
pause
