@echo off
cd /d "%~dp0"
"D:\zzanaconda\python.exe" "serial_assistant.py"
if errorlevel 1 pause
