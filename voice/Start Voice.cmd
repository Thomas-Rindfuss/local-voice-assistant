@echo off
title Muse Glimmer Voice
"%~dp0.venv\Scripts\python.exe" -W ignore "%~dp0server.py" --open 2>"%~dp0voice.log"
echo The voice server stopped. If that wasn't on purpose, see voice.log in this folder.
pause
