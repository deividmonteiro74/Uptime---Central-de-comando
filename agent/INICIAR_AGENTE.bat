@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Uptime - Agente
where python >nul 2>nul || (echo Python nao encontrado. Instale o Python 3.11+ e marque Add Python to PATH. & pause & exit /b 1)
if not exist ".env" (echo Falta o arquivo .env. Copie o .env.example para .env e preencha. & pause & exit /b 1)
python -m pip install --disable-pip-version-check -q -r requirements.txt
:loop
python agent.py
echo Agente parou. Reiniciando em 10 segundos...
timeout /t 10 >nul
goto loop
