@echo off
rem TryHackX Media Server: installer and configurator for Windows (WampServer).
rem Double-click it. The wizard speaks the language of Windows, Polish or English, and asks for administrator rights itself.
rem
rem   Install.cmd                 the wizard (an installation, or a change of settings)
rem   Install.cmd -DryRun         changes nothing, only shows what it would do
rem   Install.cmd -Language pl    the language of your choice, pl or en
rem
rem The execution policy is bypassed for this one process only.
setlocal
rem Started from PowerShell 7 it would inherit 7's PSModulePath (7's modules first), and Windows
rem PowerShell 5.1 would then pick 7's Microsoft.PowerShell.Utility. Without it, 5.1 builds its own default.
set "PSModulePath="
title TryHackX Media Server
set "SETUP=%~dp0installer\Setup.ps1"
if not exist "%SETUP%" (
  echo.
  echo installer\Setup.ps1 was not found.
  echo Extract the whole archive and run Install.cmd from the extracted folder.
  echo.
  echo Nie znaleziono installer\Setup.ps1.
  echo Rozpakuj cale archiwum i uruchom Install.cmd z rozpakowanego folderu.
  echo.
  pause
  exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%SETUP%" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if "%~1"=="" (
  echo.
  echo The wizard ended with an error ^(code %CODE%^). / Kreator zakonczyl sie bledem ^(kod %CODE%^).
  pause
)
exit /b %CODE%
