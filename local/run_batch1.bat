@echo off
cd /d "%~dp0"
set OLLAMA_NUM_PARALLEL=8
set HF_HOME=D:\hf
set /p PY=<results\python_path.txt
echo Batch 1 started %date% %time% > results\batch1_log.txt
"%PY%" -u batch1.py >> results\batch1_log.txt 2>&1
"%PY%" -u ch05_tokenizers.py >> results\batch1_log.txt 2>&1
echo BATCH 1 FINISHED %date% %time% >> results\batch1_log.txt
echo Batch 1 finished. You can close this window.
pause
