<#
.SYNOPSIS
    Registers the daily maintenance run in Task Scheduler.

.DESCRIPTION
    One task beside the service supervisor does everything that should happen on
    its own: the catalogue scan, the metadata queue, the film lookups and the
    library digest. -MultipleInstances IgnoreNew keeps a run longer than a day
    from starting a second one; the scan, the queue and the lookups hold locks of
    their own in the database too.

    Registration needs an elevated PowerShell/UAC once.

    Keep this file pure ASCII: Windows PowerShell 5.1 reads a .ps1 without a BOM
    using the system ANSI code page, and a stray accent breaks parsing.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $TaskName = 'TryHackX Media Maintenance',
    [string] $At = '04:15',
    # php.exe for the weekly digest. WampServer does not put PHP on PATH, and without
    # this the task would log "php is not on PATH" every night for ever.
    [string] $PhpPath = '',
    # How many queued files one nightly run reads tags and video facts from.
    [ValidateRange(1, 100000)]
    [int] $MetadataLimit = 100000,
    [switch] $Replace
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$MediaPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml'
$RunnerPath = Join-Path $PSScriptRoot 'run-maintenance-windows.ps1'

if (-not (Test-Path -LiteralPath $MediaPython)) {
    throw (Say "Brak srodowiska Pythona ($MediaPython). Uruchom Zainstaluj.cmd i wybierz Napraw." "There is no Python environment ($MediaPython). Run Install.cmd and choose Repair.")
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw (Say "Brak prywatnej konfiguracji: $ConfigPath" "The private configuration is missing: $ConfigPath")
}
if (-not (Test-Path -LiteralPath $RunnerPath)) {
    throw (Say "Brak pliku $RunnerPath. Wgraj program jeszcze raz (Zainstaluj.cmd, Aktualizacja)." "$RunnerPath is missing. Install the program again (Install.cmd, Update).")
}
if ($PhpPath -and -not (Test-Path -LiteralPath $PhpPath -PathType Leaf)) {
    throw (Say "Nie ma programu PHP: $PhpPath" "There is no PHP program: $PhpPath")
}

$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Existing -and -not $Replace) {
    throw (Say "Zadanie $TaskName juz istnieje. Dodaj -Replace, zeby utworzyc je od nowa." "The task $TaskName already exists. Add -Replace to make it anew.")
}
if ($Existing -and $Replace -and $PSCmdlet.ShouldProcess($TaskName, 'replace scheduled task')) {
    # Removing a task does not end the program it started.
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

$PowerShell = Join-Path $PSHOME 'powershell.exe'
$Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $RunnerPath +
    '" -ConfigPath "' + $ConfigPath + '"'
if ($MetadataLimit -ne 100000) {
    $Arguments += ' -MetadataLimit ' + $MetadataLimit
}
if ($PhpPath) {
    $Arguments += ' -PhpPath "' + $PhpPath + '"'
}
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Arguments -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $At -RandomDelay (New-TimeSpan -Minutes 15)
$Identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $Identity -LogonType S4U -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6) `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

if ($PSCmdlet.ShouldProcess($TaskName, 'register daily maintenance task')) {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Principal $Principal `
        -Settings $Settings `
        -Description 'Daily TryHackX Media Server maintenance: catalogue scan, metadata queue, film lookups, digest.' | Out-Null
    Write-Output (Say "Zadanie $TaskName jest zarejestrowane (konto $Identity, codziennie o $At)." "The task $TaskName is registered (account $Identity, every day at $At).")
}
