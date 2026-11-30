@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0wdroz_heroku.ps1" %*
pause
