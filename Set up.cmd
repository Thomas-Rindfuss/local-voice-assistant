@echo off
title Set up
"%~dp0voice\.venv\Scripts\python.exe" -W ignore "%~dp0set_up.py" %*
pause
