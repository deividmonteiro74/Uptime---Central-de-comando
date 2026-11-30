@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Uptime - Cofre de senhas
where python >nul 2>nul || (echo Python nao encontrado. Instale o Python 3.11+ e marque Add Python to PATH. & pause & exit /b 1)
python -m pip install --disable-pip-version-check -q -r requirements.txt
python cofre.py
pause
