@echo off
setlocal
title Activar Teleport directo de Roblox

rem Chrome/Edge/Brave/Chromium preguntan al abrir roblox:// una vez por origen.
rem Esta politica de navegador autoriza roblox:// sin dialogo para cualquier
rem origen, en todos los perfiles del equipo. Se ejecuta una sola vez y pide
rem permisos de administrador porque escribe en HKLM.

net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

set "JSON=[{\"allowed_origins\":[\"*\"],\"protocol\":\"roblox\"}]"
set "REG=%TEMP%\brainrot-tp-silencioso.reg"
> "%REG%" echo Windows Registry Editor Version 5.00
>> "%REG%" echo.
>> "%REG%" echo [HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Google\Chrome]
>> "%REG%" echo "AutoLaunchProtocolsFromOrigins"="%JSON%"
>> "%REG%" echo.
>> "%REG%" echo [HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Microsoft\Edge]
>> "%REG%" echo "AutoLaunchProtocolsFromOrigins"="%JSON%"
>> "%REG%" echo.
>> "%REG%" echo [HKEY_LOCAL_MACHINE\SOFTWARE\Policies\BraveSoftware\Brave]
>> "%REG%" echo "AutoLaunchProtocolsFromOrigins"="%JSON%"
>> "%REG%" echo.
>> "%REG%" echo [HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Chromium]
>> "%REG%" echo "AutoLaunchProtocolsFromOrigins"="%JSON%"

reg import "%REG%" >nul
set "RC=%errorlevel%"
del "%REG%" >nul 2>&1

if not "%RC%"=="0" (
  echo No se pudo escribir la politica de navegador.
  pause
  exit /b 1
)

set "OK=1"
reg query "HKLM\SOFTWARE\Policies\Google\Chrome" /v AutoLaunchProtocolsFromOrigins >nul 2>&1 || set "OK=0"
reg query "HKLM\SOFTWARE\Policies\Microsoft\Edge" /v AutoLaunchProtocolsFromOrigins >nul 2>&1 || set "OK=0"
reg query "HKLM\SOFTWARE\Policies\BraveSoftware\Brave" /v AutoLaunchProtocolsFromOrigins >nul 2>&1 || set "OK=0"
reg query "HKLM\SOFTWARE\Policies\Chromium" /v AutoLaunchProtocolsFromOrigins >nul 2>&1 || set "OK=0"
if not "%OK%"=="1" (
  echo La politica no quedo verificada. Vuelve a ejecutar como administrador.
  pause
  exit /b 1
)

echo.
echo Teleport directo activado para Chrome, Edge, Brave y Chromium.
echo Cierra TODAS las ventanas del navegador (o mates sus procesos) y vuelve a abrirlo.
echo Comprueba en chrome://policy que AutoLaunchProtocolsFromOrigins esta activa.
echo.
timeout /t 5 >nul
exit /b 0
