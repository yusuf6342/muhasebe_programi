@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM ============================================================
REM  Tek baslatici: USB veya kopya klasorunde GUNCELLE.cmd
REM  Surucu harfine / gelistirme yoluna bagimli degil (%~dp0).
REM  Gecerli paket = CinMuhasebe\CinMuhasebe.exe + kurulum\00_D2_GUNCELLE.ps1
REM ============================================================

set "KOK=%~dp0"
if "%KOK:~-1%"=="\" set "KOK=%KOK:~0,-1%"
cd /d "%KOK%" || (
  echo HATA: Klasore girilemedi: %KOK%
  pause
  exit /b 1
)

set "SECICI=%KOK%\GUNCELLE_PAKET_SEC.ps1"
if not exist "%SECICI%" (
  echo HATA: GUNCELLE_PAKET_SEC.ps1 bu klasorde yok:
  echo   %SECICI%
  pause
  exit /b 1
)

REM Oncelik 1: SonGuncelleme\paket (aktif paket)
set "PAKET="
if exist "%KOK%\SonGuncelleme\paket\kurulum\00_D2_GUNCELLE.ps1" if exist "%KOK%\SonGuncelleme\paket\CinMuhasebe\CinMuhasebe.exe" (
  set "PAKET=%KOK%\SonGuncelleme\paket"
)

REM Oncelik 2: secici (Surumler / eski adaylar; eksik kurulum elenir)
if not defined PAKET (
  for /f "usebackq delims=" %%I in (`powershell -NoProfile -ExecutionPolicy Bypass -File "%SECICI%" -Kok "%KOK%" 2^>nul`) do set "PAKET=%%I"
)

if not defined PAKET (
  echo.
  echo HATA: Gecerli guncelleme paketi bulunamadi.
  echo Aranan: SonGuncelleme\paket  ^(CinMuhasebe.exe + kurulum\00_D2_GUNCELLE.ps1^)
  echo Kok: %KOK%
  pause
  exit /b 1
)

set "PS1=%PAKET%\kurulum\00_D2_GUNCELLE.ps1"
set "EXE=%PAKET%\CinMuhasebe\CinMuhasebe.exe"
if not exist "%PS1%" (
  echo HATA: kurulum\00_D2_GUNCELLE.ps1 eksik:
  echo   %PS1%
  echo Bu klasor yarim kopya olabilir. SonGuncelleme\paket kullanin.
  pause
  exit /b 1
)
if not exist "%EXE%" (
  echo HATA: CinMuhasebe.exe eksik:
  echo   %EXE%
  pause
  exit /b 1
)

echo.
echo  ============================================
echo   Cin Muhasebe — DNM D2 Kurulum / Guncelleme
echo  ============================================
echo   Kok  : %KOK%
echo   Paket: %PAKET%
echo.
echo   [1] Otomatik  (bu PC'nin kayitli rolune gore)
echo   [2] Ana Makine
echo   [3] Terminal 2
echo   [4] Vazgec
echo.
choice /C 1234 /N /M "Seciminiz"
set "SEC=%ERRORLEVEL%"
if "%SEC%"=="4" exit /b 0

set "ROL=AUTO"
if "%SEC%"=="1" set "ROL=AUTO"
if "%SEC%"=="2" set "ROL=ANA"
if "%SEC%"=="3" set "ROL=TERMINAL2"

echo.
echo Rol=%ROL% — basliyor...
echo Uygulama aciksa kaydedip normal kapatin; zorla kapatilmaz.
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -PaketKok "%PAKET%" -Rol %ROL%
set ERR=%ERRORLEVEL%
if not "%ERR%"=="0" (
  echo.
  echo HATA kodu: %ERR%
  echo Ayrinti: %%LOCALAPPDATA%%\CinMuhasebe\DNM_D2\GUNCELLEME_LOG.txt
)
echo.
pause
exit /b %ERR%
