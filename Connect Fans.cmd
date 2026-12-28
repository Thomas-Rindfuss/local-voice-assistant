@echo off
title Connect Fans
mode con: cols=100 lines=50
"%~dp0voice\.venv\Scripts\python.exe" "%~dp0agent\connect_fans.py"
pause
