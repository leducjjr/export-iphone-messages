@echo off
REM Exports iPhone Messages from the newest local (unencrypted) iPhone backup into a new
REM time-stamped folder: .\exports\Messages_YYYY-MM-DD_HHMMSS (next to this file).
REM Keep this file in the same folder as export_iphone_messages.py.
REM Extra options can be added after the script name, for example:
REM   --since 2025-01-01   --no-attachments   --no-compare
REM   --backup "%USERPROFILE%\Apple\MobileSync\Backup\<device-id>"

cd /d "%~dp0"
py -3 export_iphone_messages.py --output-root .\exports %*
if errorlevel 1 (
    echo.
    echo Export failed - see the message above.
)
REM Pause only when double-clicked (not when run by Task Scheduler)
echo %cmdcmdline% | find /i "%~0" >nul && pause
