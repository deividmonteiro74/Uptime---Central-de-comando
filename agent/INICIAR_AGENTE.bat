@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Uptime - Agente
where python >nul 2>nul || (echo Python nao encontrado. Rode o INSTALAR.bat desta pasta. & pause & exit /b 1)
if not exist ".env" (echo Falta a configuracao. Rode o INSTALAR.bat desta pasta. & pause & exit /b 1)
:loop
python -m pip install --disable-pip-version-check -q -r requirements.txt
python agent.py
if %errorlevel%==3 (timeout /t 8 >nul & exit /b 0)
if %errorlevel%==4 (echo Versao nova instalada. Abrindo de novo... & goto loop)
echo Agente parou. Reiniciando em 10 segundos...
timeout /t 10 >nul
goto loop
