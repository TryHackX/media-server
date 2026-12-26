[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $TaskName = 'TryHackX Media Transfer Stage',
    # Task Scheduler's default (7) also lowers disk priority, and every stream would wait behind other readers; 5 is normal.
    [ValidateRange(0, 10)]
    [int] $Priority = 5,
    [switch] $Replace
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$MediaPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml'
$SupervisorPath = Join-Path $PSScriptRoot 'run-stage-supervisor-windows.ps1'

if (-not (Test-Path -LiteralPath $MediaPython)) {
    throw (Say "Brak srodowiska Pythona ($MediaPython). Uruchom Install.cmd i wybierz Napraw." "There is no Python environment ($MediaPython). Run Install.cmd and choose Repair.")
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw (Say "Brak prywatnej konfiguracji: $ConfigPath" "The private configuration is missing: $ConfigPath")
}
if (-not (Test-Path -LiteralPath $SupervisorPath)) {
    throw (Say "Brak pliku $SupervisorPath. Wgraj program jeszcze raz (Install.cmd, Aktualizacja)." "$SupervisorPath is missing. Install the program again (Install.cmd, Update).")
}

# "(once)" is there only when start-stage-windows.ps1 was interrupted.
$Existing = @($TaskName, "$TaskName (once)" | Where-Object { Get-ScheduledTask -TaskName $_ -ErrorAction SilentlyContinue })
if ($Existing -contains $TaskName -and -not $Replace) {
    throw (Say "Zadanie $TaskName juz istnieje. Dodaj -Replace, zeby utworzyc je od nowa." "The task $TaskName already exists. Add -Replace to make it anew.")
}
foreach ($Name in $Existing) {
    if ($PSCmdlet.ShouldProcess($Name, 'replace scheduled task')) {
        # Removing a task does not end the program it started.
        Stop-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    }
}

$PowerShell = Join-Path $PSHOME 'powershell.exe'
$Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $SupervisorPath +
    '" -ConfigPath "' + $ConfigPath + '"'
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Arguments -WorkingDirectory $ProjectRoot
# At sign-in as well: with fast startup a shut down ends a service that ran without this task, and switching on is no start of Windows.
$Triggers = @((New-ScheduledTaskTrigger -AtStartup -RandomDelay (New-TimeSpan -Seconds 30)), (New-ScheduledTaskTrigger -AtLogOn))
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
        -Trigger $Triggers `
        -Principal $Principal `
        -Settings $Settings `
        -Description 'Supervised local TryHackX Media Server transfer service; loopback only.' | Out-Null
    Write-Output (Say "Zadanie $TaskName jest zarejestrowane (konto $Identity)." "The task $TaskName is registered (account $Identity).")
}
