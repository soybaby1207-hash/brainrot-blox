@echo off
setlocal
title Activar Teleport directo de Roblox

rem Chrome/Edge/Brave/Chromium preguntan al abrir roblox:// una vez por origen.
rem Esta politica de navegador autoriza roblox:// sin dialogo para cualquier
rem origen, en todos los perfiles y usuarios del equipo. Se ejecuta una sola
rem vez por PC y pide administrador porque escribe en HKLM.
rem   activar-tp-silencioso.bat          activa la politica
rem   activar-tp-silencioso.bat quitar   la elimina

net session >nul 2>&1
if errorlevel 1 (
  if "%~1"=="" (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  ) else (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%~1' -Verb RunAs"
  )
  exit /b
)

set "JSON=[{\"allowed_origins\":[\"*\"],\"protocol\":\"roblox\"}]"
set "KEYS=SOFTWARE\Policies\Google\Chrome SOFTWARE\Policies\Microsoft\Edge SOFTWARE\Policies\BraveSoftware\Brave SOFTWARE\Policies\Chromium"

if /i "%~1"=="quitar" goto quitar

set "REG=%TEMP%\brainrot-tp-silencioso.reg"
> "%REG%" echo Windows Registry Editor Version 5.00
>> "%REG%" echo.
for %%K in (%KEYS%) do (
  >> "%REG%" echo [HKEY_LOCAL_MACHINE\%%K]
  >> "%REG%" echo "AutoLaunchProtocolsFromOrigins"="%JSON%"
  >> "%REG%" echo.
)

reg import "%REG%" >nul
set "RC=%errorlevel%"
del "%REG%" >nul 2>&1

if not "%RC%"=="0" (
  echo No se pudo escribir la politica de navegador.
  pause
  exit /b 1
)

set "OK=1"
for %%K in (%KEYS%) do (
  reg query "HKLM\%%K" /v AutoLaunchProtocolsFromOrigins 2>nul | findstr /i /c:"roblox" >nul || set "OK=0"
)
if not "%OK%"=="1" (
  echo La politica no quedo verificada. Vuelve a ejecutar como administrador.
  pause
  exit /b 1
)

echo.
echo Teleport directo activado para Chrome, Edge, Brave y Chromium.
echo Cierra TODAS las ventanas del navegador (o termina sus procesos) y vuelve a abrirlo.
echo Comprueba en chrome://policy o edge://policy que AutoLaunchProtocolsFromOrigins esta activa.
echo.
timeout /t 5 >nul
exit /b 0

:quitar
set "OK=1"
for %%K in (%KEYS%) do (
  reg delete "HKLM\%%K" /v AutoLaunchProtocolsFromOrigins /f >nul 2>&1
  reg query "HKLM\%%K" /v AutoLaunchProtocolsFromOrigins >nul 2>&1 && set "OK=0"
)
if not "%OK%"=="1" (
  echo No se pudo quitar la politica en algun navegador. Vuelve a ejecutar como administrador.
  pause
  exit /b 1
)
echo.
echo Teleport directo desactivado. Reinicia el navegador para volver al aviso normal.
echo.
timeout /t 4 >nul
exit /b 0
