@echo off
setlocal
cd /d "%~dp0"
if "%BRAINROT_PORT%"=="" set BRAINROT_PORT=8080
if "%VORTEX_PASSWORD%"=="" set VORTEX_PASSWORD=wbabyklk
echo BRAINROT server: http://127.0.0.1:%BRAINROT_PORT%  (admin: byvortex2k)
python "%~dp0server.py"
