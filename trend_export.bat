@echo off
"%~dp0python\python.exe" "%~dp0trend_export.py" %*
exit /b %ERRORLEVEL%
