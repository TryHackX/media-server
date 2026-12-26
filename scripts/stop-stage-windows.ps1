[CmdletBinding()]
param(
    [string] $TaskName = 'TryHackX Media Transfer Stage',
    # The wizard stops an installed server with the script of its own, newer package.
    [string] $ProjectRoot = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
# Not a default above: started with -File, as the .bat does, PowerShell 5.1 does not know $PSScriptRoot there yet.
if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent $PSScriptRoot }
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
$ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml'

if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw (Say "Brak prywatnej konfiguracji: $ConfigPath" "The private configuration is missing: $ConfigPath")
}

$InServer = $false
$ServerPort = $null
foreach ($Line in Get-Content -LiteralPath $ConfigPath -Encoding UTF8) {
    if ($Line -match '^\s*\[([^]]+)\]\s*$') {
        $InServer = $Matches[1] -eq 'server'
        continue
    }
    if ($InServer -and $Line -match '^\s*port\s*=\s*([0-9]{1,5})\s*$') {
        $ServerPort = [int] $Matches[1]
    }
}
if (-not $ServerPort -or $ServerPort -gt 65535) {
    throw (Say "Nie mozna odczytac portu uslugi z sekcji [server] w $ConfigPath" "The port of the service cannot be read from the section [server] of $ConfigPath")
}

function Test-Mentions {
    param([string] $Text, [string] $Path)
    return ($Text.Replace('/', '\').IndexOf($Path, [StringComparison]::OrdinalIgnoreCase) -ge 0)
}

function Get-Listener {
    return (Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $ServerPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Wait-Until {
    param([scriptblock] $Done, [int] $Seconds = 10)
    $Deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    while (-not (& $Done)) {
        if ([DateTime]::UtcNow -gt $Deadline) { return $false }
        Start-Sleep -Milliseconds 250
    }
    return $true
}

$NoRights = $false
# The task before the port: between two starts nobody listens, and the supervisor is still there.
$ScheduledTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($ScheduledTask -and $ScheduledTask.State -eq 'Running') {
    $TaskArguments = [string] @($ScheduledTask.Actions)[0].Arguments
    if (-not (Test-Mentions $TaskArguments ($ProjectRoot + '\'))) {
        Write-Output (Say "Zadanie $TaskName nalezy do innego folderu i dziala dalej." "The task $TaskName belongs to another folder and keeps running.")
    } else {
        try { Stop-ScheduledTask -TaskName $TaskName } catch { $NoRights = $true }
        if (-not $NoRights -and -not (Wait-Until { (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue).State -ne 'Running' })) {
            throw (Say "Zadanie $TaskName nie zatrzymalo sie w ciagu 10 sekund. Zatrzymaj je w Harmonogramie zadan." "The task $TaskName did not stop within 10 seconds. Stop it in Task Scheduler.")
        }
    }
}

# A supervisor started by hand, or left behind by a task that was registered again, would bring the service back.
$Supervisors = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
        $_.CommandLine -and $_.CommandLine.Contains('run-stage-supervisor-windows.ps1') -and (Test-Mentions $_.CommandLine $ConfigPath)
    })
foreach ($Supervisor in $Supervisors) {
    Stop-Process -Id $Supervisor.ProcessId -Force -ErrorAction SilentlyContinue
}

if (-not (Wait-Until { -not (Get-Listener) } $(if ($Supervisors.Count -gt 0 -or $ScheduledTask) { 10 } else { 0 }))) {
    $Listener = Get-Listener
    $Server = Get-CimInstance Win32_Process -Filter "ProcessId=$($Listener.OwningProcess)"
    $CommandLine = [string] $Server.CommandLine
    if ($Server.Name -ne 'python.exe' -or -not $CommandLine.Contains('-m media_server') -or -not (Test-Mentions $CommandLine $ConfigPath)) {
        throw (Say "Port $ServerPort zajmuje inny program ($($Server.Name), PID $($Listener.OwningProcess)), a nie usluga z $ProjectRoot. Nic nie zostalo zatrzymane." "Port $ServerPort is taken by another program ($($Server.Name), PID $($Listener.OwningProcess)), not by the service of $ProjectRoot. Nothing was stopped.")
    }
    $Parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($Server.ParentProcessId)" -ErrorAction SilentlyContinue
    Stop-Process -Id $Server.ProcessId -Force
    # The interpreter of a virtual environment runs the real one as its child.
    if ($Parent -and $Parent.Name -eq 'python.exe' -and ([string] $Parent.CommandLine).Contains('-m media_server')) {
        Stop-Process -Id $Parent.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if (-not (Wait-Until { -not (Get-Listener) })) {
        throw (Say "Usluga na porcie $ServerPort nie zatrzymala sie w ciagu 10 sekund. Uruchom ponownie komputer albo zakoncz proces $($Server.ProcessId) w Menedzerze zadan." "The service on port $ServerPort did not stop within 10 seconds. Restart the computer or end the process $($Server.ProcessId) in Task Manager.")
    }
}
Write-Output (Say "Usluga na 127.0.0.1:$ServerPort jest zatrzymana." "The service on 127.0.0.1:$ServerPort is stopped.")
if ($NoRights) {
    Write-Output (Say "Bez praw administratora nie da sie zatrzymac zadania $TaskName, wiec moze ono uruchomic usluge ponownie." "The task $TaskName cannot be stopped without administrator rights, so it may start the service again.")
}
