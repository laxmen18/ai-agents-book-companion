@echo off
cd /d "%~dp0"
set /p PY=<results\python_path.txt
title Book measurements - leave open
"%PY%" -u run_all.py
pause
