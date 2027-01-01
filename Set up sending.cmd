@echo off
title Set up sending
"%~dp0voice\.venv\Scripts\python.exe" -W ignore "%~dp0sender\setup.py" %*
pause
