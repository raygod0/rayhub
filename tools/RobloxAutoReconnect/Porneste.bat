@echo off
chcp 65001 >nul
setlocal
set "DIR=%~dp0"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"

findstr /r /c:"^PLACE_ID=1234567890" "%DIR%setari.txt" >nul && findstr /r /c:"^PRIVATE_LINK=$" "%DIR%setari.txt" >nul && (
  echo Deschide setari.txt si pune Place ID-ul jocului la PLACE_ID ^(sau linkul la PRIVATE_LINK^).
  start "" notepad "%DIR%setari.txt"
  pause
  exit /b 1
)

where pyw >nul 2>nul && (set "PYW=pyw" & set "PY=py") || (set "PYW=pythonw" & set "PY=python")
%PY% --version >nul 2>nul || (
  echo Nu am gasit Python. Instaleaza-l de pe python.org si bifeaza "Add python.exe to PATH".
  pause
  exit /b 1
)

echo Instalez psutil...
%PY% -m pip install --quiet --disable-pip-version-check psutil

rem Opreste o copie care ruleaza deja, ca sa nu fie doua.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*autoreconnect.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul

rem Porneste automat la fiecare logare in Windows.
> "%STARTUP%\RobloxAutoReconnect.bat" echo @start "" %PYW% "%DIR%autoreconnect.py"

start "" %PYW% "%DIR%autoreconnect.py"

echo.
echo Gata! AutoReconnect ruleaza in fundal si porneste singur cu Windows.
echo Ce face vezi in autoreconnect.log, in acest folder.
echo Ca sa-l opresti, ruleaza Opreste.bat.
pause
