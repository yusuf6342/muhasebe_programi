@echo off
setlocal EnableExtensions
REM Paket icinden cagrilir. kurulum yoksa USB kokundeki GUNCELLE.cmd'ye yonlendirir.
set "KOK=%~dp0"
if "%KOK:~-1%"=="\" set "KOK=%KOK:~0,-1%"
cd /d "%KOK%" || exit /b 1

set "PS1=%KOK%\kurulum\00_D2_GUNCELLE.ps1"
set "EXE=%KOK%\CinMuhasebe\CinMuhasebe.exe"

if exist "%PS1%" if exist "%EXE%" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -PaketKok "%KOK%" -Rol AUTO
  set ERR=%ERRORLEVEL%
  if not "%ERR%"=="0" echo Hata: %ERR%
  echo.
  pause
  exit /b %ERR%
)

REM Eksik paket: iki ust klasordeki GUNCELLE.cmd (Surumler\x -> USB kok)
set "UST=%KOK%\..\.."
for %%I in ("%UST%") do set "UST=%%~fI"
if exist "%UST%\GUNCELLE.cmd" (
  echo UYARI: Bu klasorde kurulum\ eksik. USB kok GUNCELLE.cmd aciliyor:
  echo   %UST%\GUNCELLE.cmd
  call "%UST%\GUNCELLE.cmd"
  exit /b %ERRORLEVEL%
)
if exist "%KOK%\..\GUNCELLE.cmd" (
  for %%I in ("%KOK%\..") do set "UST=%%~fI"
  call "%UST%\GUNCELLE.cmd"
  exit /b %ERRORLEVEL%
)

echo HATA: kurulum\00_D2_GUNCELLE.ps1 bulunamadi:
echo   %PS1%
echo USB kokundeki GUNCELLE.cmd dosyasini calistirin.
pause
exit /b 1
