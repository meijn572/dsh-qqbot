@echo off
setlocal
cd /d "%~dp0..\.." || exit /b 1
node experiments/real_trial_002/setup.mjs || exit /b 1
node scripts/chatgpt.mjs sign-in --data-dir ".state\real-trial-002\run"
pause
