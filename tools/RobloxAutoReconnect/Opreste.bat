@echo off
chcp 65001 >nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*autoreconnect.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\RobloxAutoReconnect.bat" >nul 2>nul
echo AutoReconnect a fost oprit si nu mai porneste cu Windows.
echo Ca sa-l pornesti din nou, ruleaza Porneste.bat.
pause
