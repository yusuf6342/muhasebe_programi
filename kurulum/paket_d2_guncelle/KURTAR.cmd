@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo Ana makine uygulama guncelleme 1.1.48 (tzdata)
echo DB / baglanti / kisayol korunur. CinMuhasebe'yi kaydedip NORMAL kapatin.
echo.
pause

rem %%~dp0 sonunda \ vardir; -PaketKok "%%~dp0" CMD'de \" uretir (yola " yapisir).
rem %%~dp0. guvenli; betik yolu da Trim eder.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0ANA_UYGULAMA_KURTAR.ps1" -PaketKok "%~dp0."
set ERR=%ERRORLEVEL%
echo.
if not "%ERR%"=="0" echo HATA kodu: %ERR%
pause
endlocal & exit /b %ERR%
