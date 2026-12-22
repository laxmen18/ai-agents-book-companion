@echo off
cd /d "%~dp0"
set /p PY=<results\python_path.txt
title Book measurements - fix 3 - leave open
"%PY%" -u run_fix3.py
pause
