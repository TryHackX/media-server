[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $TaskName = 'TryHackX Media Transfer Stage',
    # Task Scheduler's default (7) starts the service below normal, which also means low
    # disk I/O priority: every stream to a viewer then waits behind any other reader of the
    # media disk. 5 is normal priority for CPU and I/O.
    [ValidateRange(0, 10)]
    [int] $Priority = 5,
    [switch] $Replace
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$MediaPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml'
$SupervisorPath = Join-Path $PSScriptRoot 'run-stage-supervisor-windows.ps1'

if (-not (Test-Path -LiteralPath $MediaPython)) {
    throw "Brak srodowiska Pythona ($MediaPython). Uruchom Zainstaluj.cmd i wybierz Napraw."
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw "Brak prywatnej konfiguracji: $ConfigPath"
}
if (-not (Test-Path -LiteralPath $SupervisorPath)) {
    throw "Brak pliku $SupervisorPath. Wgraj program jeszcze raz (Zainstaluj.cmd, Aktualizacja)."
}

$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Existing -and -not $Replace) {
    throw "Zadanie $TaskName juz istnieje. Dodaj -Replace, zeby utworzyc je od nowa."
}
if ($Existing -and $Replace -and $PSCmdlet.ShouldProcess($TaskName, 'replace scheduled task')) {
    # Removing a task does not end the program it started.
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

$PowerShell = Join-Path $PSHOME 'powershell.exe'
$Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $SupervisorPath +
    '" -ConfigPath "' + $ConfigPath + '"'
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Arguments -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -AtStartup -RandomDelay (New-TimeSpan -Seconds 30)
$Identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $Identity -LogonType S4U -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -Priority $Priority

if ($PSCmdlet.ShouldProcess($TaskName, 'register supervised startup task')) {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Principal $Principal `
        -Settings $Settings `
        -Description 'Supervised local TryHackX Media Server transfer service; loopback only.' | Out-Null
    Write-Output "Zadanie $TaskName jest zarejestrowane (konto $Identity)."
}
