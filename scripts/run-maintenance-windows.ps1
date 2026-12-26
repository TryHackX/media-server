<#
.SYNOPSIS
    One scheduled run: the scan, reading files, genres of films and the weekly digest.

.DESCRIPTION
    Started by the task of scripts\register-maintenance-task-windows.ps1. The digest goes out even when the scan failed, and the
    exit code says when either did. Both write to logs\maintenance.log, which is kept short.

    ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the system's code page.
#>
[CmdletBinding()]
param(
    [string] $ConfigPath,
    [int] $MetadataLimit = 100000,
    [int] $TitlesLimit = 50,
    # php.exe for the digest when PHP is not on PATH (WampServer does not put it there).
    [string] $PhpPath = '',
    [ValidateRange(0, 3600)]
    [int] $DatabaseWaitSeconds = 300,
    [switch] $SkipDigest
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
# Python would write in the console's code page and PHP in UTF-8; this makes the two agree.
$env:PYTHONIOENCODING = 'utf-8'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ConfigPath) { $ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml' }
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$LogDirectory = Join-Path $ProjectRoot 'logs'
$LogPath = Join-Path $LogDirectory 'maintenance.log'
$MaxLogBytes = 1MB
$KeepLines = 400

if (-not (Test-Path -LiteralPath $Python)) { throw (Say "Brak srodowiska Pythona ($Python). Uruchom Install.cmd i wybierz Napraw." "There is no Python environment ($Python). Run Install.cmd and choose Repair.") }
if (-not (Test-Path -LiteralPath $ConfigPath)) { throw (Say "Brak prywatnej konfiguracji: $ConfigPath" "The private configuration is missing: $ConfigPath") }
if (-not (Test-Path -LiteralPath $LogDirectory)) { New-Item -ItemType Directory -Path $LogDirectory | Out-Null }

# Add-Content -Encoding utf8 would put a BOM into the middle of the log on 5.1.
$Utf8 = New-Object System.Text.UTF8Encoding $false

function Add-Log {
    param([string] $Text)
    [System.IO.File]::AppendAllText($LogPath, $Text + [Environment]::NewLine, $Utf8)
}

function Write-Log {
    param([string] $Message)
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Add-Log "$stamp  $Message"
}

function Invoke-Step {
    <# Start-Process, because in 5.1 a plain call turns every line of stderr into an error record. #>
    param([string] $Label, [string] $Exe, [string[]] $Arguments)

    $stdout = [System.IO.Path]::GetTempFileName()
    $stderr = [System.IO.Path]::GetTempFileName()
    try {
        $quoted = $Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
        $process = Start-Process -FilePath $Exe -ArgumentList $quoted -WorkingDirectory $ProjectRoot `
            -NoNewWindow -Wait -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        $code = $process.ExitCode
        Write-Log (Say "$Label - kod $code" "$Label - code $code")
        foreach ($file in @($stdout, $stderr)) {
            $text = (Get-Content -LiteralPath $file -Raw -Encoding UTF8 -ErrorAction SilentlyContinue)
            if ($text) { Add-Log $text.TrimEnd() }
        }
        return $code
    } finally {
        Remove-Item -LiteralPath $stdout, $stderr -Force -ErrorAction SilentlyContinue
    }
}

function Test-UpdateInProgress {
    $marker = Join-Path $ProjectRoot 'config\installer.update.json'
    if (-not (Test-Path -LiteralPath $marker)) { return $false }
    try { return ((Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json).service -ne 'running') } catch { return $true }
}

function Get-DatabaseAddress {
    $address = @{ Host = '127.0.0.1'; Port = 3306 }
    $section = ''
    foreach ($line in Get-Content -LiteralPath $ConfigPath -Encoding UTF8) {
        if ($line -match '^\s*\[([^]]+)\]\s*$') { $section = $Matches[1]; continue }
        if ($section -ne 'database') { continue }
        if ($line -match '^\s*host\s*=\s*"([^"]+)"') { $address.Host = $Matches[1] }
        if ($line -match '^\s*port\s*=\s*([0-9]{1,5})\s*$') { $address.Port = [int] $Matches[1] }
    }
    return $address
}

function Test-Port {
    param([string] $Address, [int] $Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try { return ($client.ConnectAsync($Address, $Port).Wait(3000) -and $client.Connected) } catch { return $false } finally { $client.Dispose() }
}

Write-Log (Say '--- przebieg rozpoczety ---' '--- the run has begun ---')
if (Test-UpdateInProgress) {
    Write-Log (Say '--- pominiety: trwa aktualizacja serwera ---' '--- skipped: the server is being updated ---')
    exit 0
}

# A run missed while the computer was off starts together with Windows, often before the database does.
$database = Get-DatabaseAddress
$deadline = [DateTime]::UtcNow.AddSeconds($DatabaseWaitSeconds)
while (-not (Test-Port $database.Host $database.Port)) {
    if ([DateTime]::UtcNow -ge $deadline) {
        Write-Log (Say "--- przerwany: baza nie odpowiada na $($database.Host):$($database.Port), czekano $DatabaseWaitSeconds s. Uruchom WampServer ---" "--- stopped: the database does not answer on $($database.Host):$($database.Port), waited $DatabaseWaitSeconds s. Start WampServer ---")
        exit 1
    }
    Start-Sleep -Seconds ([Math]::Min(10, [Math]::Max(1, $DatabaseWaitSeconds)))
}

$failures = 0
$maintenanceCode = Invoke-Step -Label (Say 'biblioteka' 'library') -Exe $Python -Arguments @(
    '-m', 'media_server', '--config', $ConfigPath, 'maintenance',
    '--metadata-limit', "$MetadataLimit", '--titles-limit', "$TitlesLimit"
)
if ($maintenanceCode -ne 0) { $failures++ }

if ($SkipDigest) {
    Write-Log (Say 'przeglad nowosci - pominiety (-SkipDigest)' 'digest - skipped (-SkipDigest)')
} else {
    $phpExe = $null
    if (-not $PhpPath) {
        $php = (Get-Command php -ErrorAction SilentlyContinue)
        if ($null -ne $php) { $phpExe = $php.Source }
    } elseif (Test-Path -LiteralPath $PhpPath -PathType Leaf) {
        $phpExe = $PhpPath
    } else {
        # WampServer keeps each PHP in a folder of its own, and an update takes the old one away.
        $failures++
        $versions = Split-Path -Parent (Split-Path -Parent $PhpPath)
        $phpExe = @(Get-ChildItem -Path (Join-Path $versions 'php8.*\php.exe') -ErrorAction SilentlyContinue |
            Sort-Object { [version] ($_.Directory.Name -replace '[^0-9.]', '') } | ForEach-Object { $_.FullName }) | Select-Object -Last 1
        $instead = if ($phpExe) { Say "Tym razem uzyto $phpExe. " "This time $phpExe was used. " } else { '' }
        Write-Log (Say "przeglad nowosci - BLAD: nie ma $PhpPath. ${instead}Uruchom Install.cmd i wybierz Napraw." "digest - ERROR: $PhpPath is gone. ${instead}Run Install.cmd and choose Repair.")
    }
    if ($null -eq $phpExe) {
        if (-not $PhpPath) { Write-Log (Say 'przeglad nowosci - POMINIETY: nie znaleziono PHP (zarejestruj zadanie z opcja -PhpPath)' 'digest - SKIPPED: PHP was not found (register the task with -PhpPath)') }
    } else {
        $previous = $env:TRYHACKX_BRIDGE_CONFIG
        $env:TRYHACKX_BRIDGE_CONFIG = $ConfigPath
        try {
            $digestCode = Invoke-Step -Label (Say 'przeglad nowosci' 'digest') -Exe $phpExe -Arguments @(
                (Join-Path $ProjectRoot 'integrations\php\stage\digest.php')
            )
            if ($digestCode -ne 0) { $failures++ }
        } finally {
            $env:TRYHACKX_BRIDGE_CONFIG = $previous
        }
    }
}

Write-Log (Say "--- przebieg zakonczony, nieudane czesci: $failures ---" "--- the run has ended, parts that failed: $failures ---")

if ((Get-Item -LiteralPath $LogPath).Length -gt $MaxLogBytes) {
    $tail = Get-Content -LiteralPath $LogPath -Tail $KeepLines -Encoding UTF8
    [System.IO.File]::WriteAllLines($LogPath, $tail, $Utf8)
}

exit $failures
