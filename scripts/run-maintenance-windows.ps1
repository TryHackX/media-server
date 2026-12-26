<#
.SYNOPSIS
    One scheduled run: catalogue scan, metadata queue, film lookups and the
    weekly library digest.

.DESCRIPTION
    This is the body of the Task Scheduler job registered by
    scripts\register-maintenance-task-windows.ps1. The two halves are
    deliberately independent: a Filmweb outage must not hold back the mail, and
    the mail must not hide a failed scan, so the digest runs even when the
    Python side reported an error and the exit code carries the sum of both.

    A scheduled task has no systemd journal, so both outputs are appended to
    logs\maintenance.log, which is trimmed so it cannot grow without end.

    Keep this file pure ASCII: Windows PowerShell 5.1 reads a .ps1 without a BOM
    using the system ANSI code page, and a stray accent breaks parsing.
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
# Both children report in Polish. Python picks the console code page for a
# redirected stdout unless told otherwise, and PHP always writes UTF-8, so this
# makes the two agree before anything reaches the log.
$env:PYTHONIOENCODING = 'utf-8'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ConfigPath) { $ConfigPath = Join-Path $ProjectRoot 'config\config.local.toml' }
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$LogDirectory = Join-Path $ProjectRoot 'logs'
$LogPath = Join-Path $LogDirectory 'maintenance.log'
$MaxLogBytes = 1MB
$KeepLines = 400

if (-not (Test-Path -LiteralPath $Python)) { throw "Brak srodowiska Pythona ($Python). Uruchom Zainstaluj.cmd i wybierz Napraw." }
if (-not (Test-Path -LiteralPath $ConfigPath)) { throw "Brak prywatnej konfiguracji: $ConfigPath" }
if (-not (Test-Path -LiteralPath $LogDirectory)) { New-Item -ItemType Directory -Path $LogDirectory | Out-Null }

# Add-Content -Encoding utf8 stamps a BOM into the middle of nothing on 5.1;
# the .NET writer appends plain UTF-8 the way every reader expects.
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
    <#
        Start-Process rather than a plain call: it yields the native exit code
        without folding stderr into the PowerShell pipeline, which in 5.1 turns
        every stderr line into an error record and breaks $?.
    #>
    param([string] $Label, [string] $Exe, [string[]] $Arguments)

    $stdout = [System.IO.Path]::GetTempFileName()
    $stderr = [System.IO.Path]::GetTempFileName()
    try {
        $quoted = $Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
        $process = Start-Process -FilePath $Exe -ArgumentList $quoted -WorkingDirectory $ProjectRoot `
            -NoNewWindow -Wait -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        $code = $process.ExitCode
        Write-Log "$Label - kod $code"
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

Write-Log '--- przebieg rozpoczety ---'
if (Test-UpdateInProgress) {
    Write-Log '--- pominiety: trwa aktualizacja serwera ---'
    exit 0
}

# A run missed while the computer was off starts together with Windows, often before the database does.
$database = Get-DatabaseAddress
$deadline = [DateTime]::UtcNow.AddSeconds($DatabaseWaitSeconds)
while (-not (Test-Port $database.Host $database.Port)) {
    if ([DateTime]::UtcNow -ge $deadline) {
        Write-Log "--- przerwany: baza nie odpowiada na $($database.Host):$($database.Port), czekano $DatabaseWaitSeconds s. Uruchom WampServer ---"
        exit 1
    }
    Start-Sleep -Seconds ([Math]::Min(10, [Math]::Max(1, $DatabaseWaitSeconds)))
}

$failures = 0
$maintenanceCode = Invoke-Step -Label 'biblioteka' -Exe $Python -Arguments @(
    '-m', 'media_server', '--config', $ConfigPath, 'maintenance',
    '--metadata-limit', "$MetadataLimit", '--titles-limit', "$TitlesLimit"
)
if ($maintenanceCode -ne 0) { $failures++ }

if ($SkipDigest) {
    Write-Log 'przeglad nowosci - pominiety (-SkipDigest)'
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
        Write-Log ("przeglad nowosci - BLAD: nie ma $PhpPath. " + $(if ($phpExe) { "Tym razem uzyto $phpExe. " } else { '' }) + 'Uruchom Zainstaluj.cmd i wybierz Napraw.')
    }
    if ($null -eq $phpExe) {
        if (-not $PhpPath) { Write-Log 'przeglad nowosci - POMINIETY: nie znaleziono PHP (zarejestruj zadanie z opcja -PhpPath)' }
    } else {
        $previous = $env:TRYHACKX_BRIDGE_CONFIG
        $env:TRYHACKX_BRIDGE_CONFIG = $ConfigPath
        try {
            $digestCode = Invoke-Step -Label 'przeglad nowosci' -Exe $phpExe -Arguments @(
                (Join-Path $ProjectRoot 'integrations\php\stage\digest.php')
            )
            if ($digestCode -ne 0) { $failures++ }
        } finally {
            $env:TRYHACKX_BRIDGE_CONFIG = $previous
        }
    }
}

Write-Log "--- przebieg zakonczony, nieudane czesci: $failures ---"

if ((Get-Item -LiteralPath $LogPath).Length -gt $MaxLogBytes) {
    $tail = Get-Content -LiteralPath $LogPath -Tail $KeepLines -Encoding UTF8
    [System.IO.File]::WriteAllLines($LogPath, $tail, $Utf8)
}

exit $failures
