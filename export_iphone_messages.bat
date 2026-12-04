@echo off
REM Exports iPhone Messages from the newest local (unencrypted) iPhone backup.
REM   .\exports\Archive\        all messages ever exported (open exports\index.html)
REM   .\exports\Messages_...\   one small folder per run; ones older than 30 days are removed
REM Keep this file in the same folder as export_iphone_messages.py.
REM
REM Extra options can be added after the file name, for example:
REM   --since 2025-01-01   --no-attachments   --keep-days 60   --keep-days 0 (keep all)
REM   --backup "%USERPROFILE%\Apple\MobileSync\Backup\<device-id>"
REM
REM From Task Scheduler, add the argument  --scheduled  so the window doesn't wait for a key press.

cd /d "%~dp0"
py -3 export_iphone_messages.py --output-root .\exports %*
set RESULT=%ERRORLEVEL%
if not "%RESULT%"=="0" (
    echo.
    echo Export failed - see the message above.
)
echo %* | find /i "--scheduled" >nul && exit /b %RESULT%
pause
exit /b %RESULT%
