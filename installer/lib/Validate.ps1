<#
    What a page and an unattended run both check before anything changes.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Test-SetupMediaFolder {
    <# Problems with one media folder: @{ Errors = @(...); Warnings = @(...) }. Reads only. -Known: it is served already, so when it is not there now its drive may only be unplugged. #>
    param([string] $Path, [string] $ProjectRoot, [string[]] $Others = @(), [switch] $Known)
    $errors = @(); $warnings = @()
    $trimmed = ([string] $Path).Trim()
    if (-not $trimmed) { return @{ Errors = @((T 'media.error.empty')); Warnings = @() } }
    if ($trimmed -notmatch '^[A-Za-z]:\\' -and $trimmed -notmatch '^\\\\[^\\]+\\[^\\]+') {
        return @{ Errors = @((T 'media.error.relative' $trimmed)); Warnings = @() }
    }
    $full = $trimmed
    try { $full = [System.IO.Path]::GetFullPath($trimmed) } catch { return @{ Errors = @((T 'media.error.invalid' $trimmed)); Warnings = @() } }
    if (-not (Test-Path -LiteralPath $full -PathType Container)) {
        if ($Known) { $warnings += (T 'media.warn.away' $full) } else { $errors += (T 'media.error.missing' $full) }
    }
    $normal = $full.TrimEnd('\') + '\'
    if ($ProjectRoot) {
        $project = [System.IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\') + '\'
        if ($normal.StartsWith($project, [StringComparison]::OrdinalIgnoreCase) -or $project.StartsWith($normal, [StringComparison]::OrdinalIgnoreCase)) {
            $errors += (T 'media.error.project' $full)
        }
    }
    foreach ($system in @($env:SystemRoot, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($system -and $normal.StartsWith($system.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $errors += (T 'media.error.system' $full) }
    }
    foreach ($other in $Others) {
        if (-not $other) { continue }
        $otherNormal = $other.TrimEnd('\') + '\'
        if ($otherNormal -ieq $normal) { $errors += (T 'media.error.duplicate' $full) }
        elseif ($normal.StartsWith($otherNormal, [StringComparison]::OrdinalIgnoreCase) -or $otherNormal.StartsWith($normal, [StringComparison]::OrdinalIgnoreCase)) {
            $errors += (T 'media.error.nested' $full $other)
        }
    }
    if ($full.StartsWith('\\')) {
        if (-not $Known) { $warnings += (T 'media.warn.network') }
        return @{ Errors = @($errors); Warnings = @($warnings); Network = (-not $Known) }
    } else {
        $root = [System.IO.Path]::GetPathRoot($full)
        if ($root -ieq $full -or $root -ieq ($full + '\')) { $warnings += (T 'media.warn.driveRoot' $root) }
        try { if ((New-Object System.IO.DriveInfo $root).DriveType -eq 'Network') { $errors += (T 'media.error.mapped' $root) } } catch { }
    }
    return @{ Errors = @($errors); Warnings = @($warnings) }
}

function Test-SetupSharesFromTask {
    <# The shared folders a background task cannot open: it keeps no password, so only a task of the same kind can tell. This one lives for a few seconds. #>
    param([string[]] $Paths)
    $quote = { param($text) "'" + ([string] $text).Replace("'", "''") + "'" }
    $closed = @()
    foreach ($path in $Paths) {
        $name = 'TryHackX Media Share Test ' + [Guid]::NewGuid().ToString('N')
        $answer = Join-Path ([System.IO.Path]::GetTempPath()) ('thx-share-' + [Guid]::NewGuid().ToString('N') + '.txt')
        $look = "`$said = try { `$null = Get-ChildItem -LiteralPath $(& $quote $path) -ErrorAction Stop; 'open' } catch { 'closed' }; [System.IO.File]::WriteAllText($(& $quote $answer), `$said)"
        $said = ''
        Write-SetupLog (T 'log.share.task' $path $name) 'cmd'
        try {
            $action = New-ScheduledTaskAction -Execute (Get-SetupPowerShell) -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand ' + [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($look)))
            $principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType S4U -RunLevel Limited
            Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -ErrorAction Stop | Out-Null
            Start-ScheduledTask -TaskName $name -ErrorAction Stop
            $deadline = [DateTime]::UtcNow.AddSeconds(30)
            while (-not $said -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 300
                if (Test-Path -LiteralPath $answer) { $said = [System.IO.File]::ReadAllText($answer) }
            }
        } catch { Write-SetupLog ([string] $_.Exception.Message) 'warn' }
        finally {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $answer -Force -ErrorAction SilentlyContinue
        }
        if ($said -ne 'open') { $closed += $path }
    }
    return , @($closed)
}

function Test-SetupProgramTree {
    <# Whether a folder holds this program and nothing private: what an uninstall leaves for the owner to delete. #>
    param([string] $Path)
    $project = Join-Path $Path 'pyproject.toml'
    if (-not (Test-Path -LiteralPath $project -PathType Leaf)) { return $false }
    return ([System.IO.File]::ReadAllText($project) -match '(?m)^\s*name\s*=\s*"tryhackx-media-server"')
}

function Test-SetupTargetFolder {
    <# Problems with the installation folder: a list of sentences, empty when it is fine. #>
    param([string] $Path, [string] $SourceRoot, $Wamp, [string] $ResumeRoot = '')
    $trimmed = ([string] $Path).Trim()
    if ($trimmed -notmatch '^[A-Za-z]:\\.+') { return @((T 'location.error.absolute')) }
    if ($trimmed -match '[^\x20-\x7E]') { return @((T 'location.error.ascii')) }
    if ($trimmed -match '["<>|?*]' -or $trimmed.Substring(2).Contains(':')) { return @((T 'location.error.characters')) }
    # Apache reads [ ] in a <Directory> path as a pattern, so the rules would miss the folder.
    if ($trimmed -match '[\[\]]') { return @((T 'location.error.brackets')) }
    $full = $trimmed
    try { $full = [System.IO.Path]::GetFullPath($trimmed).TrimEnd('\') } catch { return @((T 'location.error.characters')) }
    $problems = @()
    $sourceFull = [System.IO.Path]::GetFullPath($SourceRoot).TrimEnd('\')
    # Copying a folder into itself makes robocopy nest a half copy inside the copy.
    if ($full -ine $sourceFull -and ($full + '\').StartsWith($sourceFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
        $problems += (T 'location.error.inside' $sourceFull)
    }
    if ($Wamp -and $Wamp.Found) {
        $www = (Join-Path $Wamp.InstallDir 'www').TrimEnd('\') + '\'
        if (($full + '\').StartsWith($www, [StringComparison]::OrdinalIgnoreCase)) { $problems += (T 'location.error.webroot' $www) }
    }
    foreach ($system in @($env:SystemRoot)) {
        if ($system -and ($full + '\').StartsWith($system.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $problems += (T 'location.error.system') }
    }
    $same = ($full -ieq $sourceFull)
    # Finishing an installation that stopped half way: its folder is the one to use.
    $resuming = ($ResumeRoot -and $full -ieq $ResumeRoot.TrimEnd('\'))
    if (-not $same -and -not $resuming -and (Test-Path -LiteralPath $full)) {
        if (Test-Path -LiteralPath (Join-Path $full 'config\config.local.toml')) { $problems += (T 'location.error.installed' $full) }
        elseif (-not (Test-SetupProgramTree $full) -and @(Get-ChildItem -LiteralPath $full -Force -ErrorAction SilentlyContinue | Select-Object -First 1).Count -gt 0) { $problems += (T 'location.error.notEmpty' $full) }
    }
    $disk = Get-SetupDisk $full
    if ($disk.Drive) {
        if ($disk.Type -ne 'Fixed') { $problems += (T 'location.error.drive') }
        # Files without rights of their own: neither the folder nor the private configuration could be closed.
        elseif (@('NTFS', 'ReFS') -notcontains $disk.Format) { $problems += (T 'location.error.format' $disk.Drive $disk.Format) }
        elseif ($disk.FreeBytes -lt 1GB) { $problems += (T 'location.error.space' $disk.Drive ([Math]::Round($disk.FreeBytes / 1MB))) }
    }
    return @($problems)
}

function Test-SetupAdminAccount {
    <# The application's own rules (src/media_server/accounts.py), checked before anything is installed. #>
    param([string] $Username, [string] $Email, [string] $Password, [string] $Repeat)
    $problems = @()
    if ($Username -notmatch '^[A-Za-z0-9._-]{3,32}$') { $problems += (T 'admin.error.username') }
    if ($Email) {
        $at = $Email.LastIndexOf('@')
        if ($at -lt 1 -or $Email.Substring($at + 1) -notmatch '\.' -or $Email -match '\s' -or $Email.Length -gt 254) { $problems += (T 'admin.error.email') }
    }
    # Characters, as the panel counts them: four bytes each in UTF-32, whatever the letter.
    if ([System.Text.Encoding]::UTF32.GetByteCount([string] $Password) -lt 4 * 12) { $problems += (T 'admin.error.short') }
    elseif ([System.Text.Encoding]::UTF8.GetByteCount([string] $Password) -gt 4096) { $problems += (T 'admin.error.long') }
    elseif ($Password -ne $Repeat) { $problems += (T 'admin.error.mismatch') }
    return @($problems)
}
