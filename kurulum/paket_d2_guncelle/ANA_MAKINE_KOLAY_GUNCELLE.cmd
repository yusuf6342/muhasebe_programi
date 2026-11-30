@echo off
setlocal EnableExtensions
REM Ana Makine — kolay güncelle (Rol=ANA, PG host 127.0.0.1)
set "KOK=%~dp0"
if "%KOK:~-1%"=="\" set "KOK=%KOK:~0,-1%"
REM USB kökünde çalışıyorsa SonGuncelleme\paket; aksi halde bu klasör paket köküdür
set "PAKET="
if exist "%KOK%\SonGuncelleme\paket\kurulum\00_D2_GUNCELLE.ps1" set "PAKET=%KOK%\SonGuncelleme\paket"
if not defined PAKET if exist "%KOK%\kurulum\00_D2_GUNCELLE.ps1" set "PAKET=%KOK%"
if not defined PAKET (
  echo HATA: Guncelleme paketi bulunamadi.
  pause
  exit /b 1
)
echo Ana Makine guncelleme: %PAKET%
powershell -NoProfile -ExecutionPolicy Bypass -File "%PAKET%\kurulum\00_D2_GUNCELLE.ps1" -PaketKok "%PAKET%" -Rol ANA
set ERR=%ERRORLEVEL%
if not "%ERR%"=="0" echo Hata: %ERR%
echo.
pause
exit /b %ERR%
