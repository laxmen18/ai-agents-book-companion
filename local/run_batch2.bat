@echo off
cd /d "%~dp0"
set /p PY=<results\python_path.txt
title Book measurements - batch 2 - leave open
"%PY%" -u run_batch.py batch2.py
pause
