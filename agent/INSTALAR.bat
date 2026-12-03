@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Uptime - Instalar o agente
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0INSTALAR.ps1"
pause
