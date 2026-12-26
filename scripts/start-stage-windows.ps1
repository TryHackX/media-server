[CmdletBinding()]
param(
    [ValidateRange(1, 120)]
    [int] $WaitSeconds = 30,
    [string] $TaskName = 'TryHackX Media Transfer Stage',
    [string] $ProjectRoot = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
# Not a default above: started with -File, as the .bat does, PowerShell 5.1 does not know $PSScriptRoot there yet.
if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent $PSScriptRoot }
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
$ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml'
$SupervisorPath = Join-Path $ProjectRoot 'scripts\run-stage-supervisor-windows.ps1'
$LogPath = Join-Path $ProjectRoot 'logs\supervisor.log'

if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot '.venv\Scripts\python.exe'))) {
    throw (Say "Brak srodowiska Pythona w $ProjectRoot. Uruchom Zainstaluj.cmd i wybierz Napraw, a przy instalacji recznej: python scripts\install.py" "$ProjectRoot has no Python environment. Run Install.cmd and choose Repair, or by hand: python scripts\install.py")
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw (Say "Brak prywatnej konfiguracji: $ConfigPath" "The private configuration is missing: $ConfigPath")
}

$InServer = $false
$ServerHost = $null
$ServerPort = $null
foreach ($Line in Get-Content -LiteralPath $ConfigPath -Encoding UTF8) {
    if ($Line -match '^\s*\[([^]]+)\]\s*$') {
        $InServer = $Matches[1] -eq 'server'
        continue
    }
    if (-not $InServer) {
        continue
    }
    if ($Line -match '^\s*host\s*=\s*"([^"]+)"\s*$') {
        $ServerHost = $Matches[1]
    }
    if ($Line -match '^\s*port\s*=\s*([0-9]{1,5})\s*$') {
        $ServerPort = [int] $Matches[1]
    }
}
if ($ServerHost -ne '127.0.0.1' -or -not $ServerPort -or $ServerPort -gt 65535) {
    throw (Say "W sekcji [server] pliku $ConfigPath musi byc host = `"127.0.0.1`" i port od 1 do 65535." "The section [server] of $ConfigPath must have host = `"127.0.0.1`" and a port between 1 and 65535.")
}

function Get-ServiceListener {
    return (Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $ServerPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Test-ServiceAlive {
    try { return ((Invoke-RestMethod -Uri "http://127.0.0.1:$ServerPort/health/live" -TimeoutSec 3).status -eq 'ok') } catch { return $false }
}

$Listener = Get-ServiceListener
if ($Listener) {
    if (Test-ServiceAlive) {
        Write-Output (Say "Usluga juz dziala na 127.0.0.1:$ServerPort (PID $($Listener.OwningProcess))." "The service is already running on 127.0.0.1:$ServerPort (PID $($Listener.OwningProcess)).")
        exit 0
    }
    throw (Say "Port $ServerPort zajmuje inny program albo usluga, ktora nie odpowiada (PID $($Listener.OwningProcess)). Uruchom scripts\stop-stage-windows.bat i sprobuj ponownie." "Port $ServerPort is taken by another program, or by a service that does not answer (PID $($Listener.OwningProcess)). Run scripts\stop-stage-windows.bat and try again.")
}

$Started = $false
$ScheduledTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($ScheduledTask) {
    $TaskArguments = ([string] @($ScheduledTask.Actions)[0].Arguments).Replace('/', '\')
    if ($TaskArguments.IndexOf($ProjectRoot + '\', [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        Write-Output (Say "Zadanie $TaskName nalezy do innego folderu. Uruchamiam usluge bez niego." "The task $TaskName belongs to another folder. The service is started without it.")
    } elseif ($ScheduledTask.State -eq 'Running') {
        $Started = $true
    } else {
        try {
            Start-ScheduledTask -TaskName $TaskName
            $Started = $true
        } catch {
            Write-Output (Say "Zadania $TaskName nie da sie uruchomic bez praw administratora. Usluga bedzie dzialac do wylogowania, a po restarcie komputera zadanie ruszy samo." "The task $TaskName cannot be started without administrator rights. The service runs until you sign out, and after a restart of the computer the task starts by itself.")
        }
    }
}
if (-not $Started) {
    Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -WorkingDirectory $ProjectRoot -WindowStyle Hidden `
        -ArgumentList ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $SupervisorPath + '" -ConfigPath "' + $ConfigPath + '"')
}

$Deadline = [DateTime]::UtcNow.AddSeconds($WaitSeconds)
while (-not (Test-ServiceAlive)) {
    if ([DateTime]::UtcNow -gt $Deadline) {
        Get-Content -LiteralPath $LogPath -Tail 20 -Encoding UTF8 -ErrorAction SilentlyContinue
        throw (Say "Usluga nie odpowiedziala w ciagu $WaitSeconds sekund. Powod: $LogPath i logs\media-server.jsonl." "The service did not answer within $WaitSeconds seconds. The reason: $LogPath and logs\media-server.jsonl.")
    }
    Start-Sleep -Milliseconds 500
}
Write-Output (Say "Usluga dziala na 127.0.0.1:$ServerPort (PID $((Get-ServiceListener).OwningProcess))." "The service is running on 127.0.0.1:$ServerPort (PID $((Get-ServiceListener).OwningProcess)).")
