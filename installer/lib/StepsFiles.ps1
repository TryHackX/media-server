<#
    Steps on the files of the installation: the copy, the interface, the rights, Python and the configuration.
    Every step can be run again: nothing here assumes it is the first attempt.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

# The target gets its own environment, configuration and caches.
$script:SetupCopyExcludeDirs = @('.git', '.venv', 'node_modules', 'runtime', 'logs', 'scratch', 'dist', 'backups', '.pytest_cache', '.ruff_cache', '__pycache__', 'build.next', 'build.old', '.claude', '.idea', '.vscode')
$script:SetupCopyExcludeFiles = @('*.local.toml', '*.local.php', '*.local.json', 'installer.pending.json', 'installer.update.json', '*.pyc', '*.log', '*.pid')
# Only at the top of the tree: frontend\ is material for the build, not part of an installation.
$script:SetupCopyExcludeTopDirs = @('frontend')

function Get-SetupPaths {
    param([hashtable] $State)
    $root = $State.TargetRoot
    return @{
        Root        = $root
        Config      = Join-Path $root 'config\config.local.toml'
        # The tests name an environment that lives elsewhere.
        VenvPython  = $(if ($State.VenvPython) { [string] $State.VenvPython } else { Join-Path $root '.venv\Scripts\python.exe' })
        Build       = Join-Path $root 'public\assets\build'
        OriginCert  = Join-Path $root 'config\origin\origin-cert.pem'
        OriginKey   = Join-Path $root 'config\origin\origin-key.pem'
        SelfCert    = Join-Path $root 'config\tls\selfsigned-cert.pem'
        SelfKey     = Join-Path $root 'config\tls\selfsigned-key.pem'
        BundleDir   = Join-Path $root 'runtime\vps-bundle'
        StateFile   = Join-Path $root $script:SetupNames.StateFile
        PendingFile = Join-Path $root $script:SetupNames.PendingFile
        UpdateFile  = Join-Path $root $script:SetupNames.UpdateFile
        Scripts     = Join-Path $root 'scripts'
        # From the tree the wizard runs from: the target may not have them yet.
        Template    = Join-Path $State.SourceRoot 'deploy\apache\media-next-stage-wamp.conf.example'
        VpsTemplates = Join-Path $State.SourceRoot 'installer\templates\vps'
    }
}

function Get-SetupHelperPython {
    param([hashtable] $State)
    $venv = (Get-SetupPaths $State).VenvPython
    if (Test-SetupPythonStarts $venv) { return $venv }
    if ($State.Env.Python -and $State.Env.Python.Exe) { return $State.Env.Python.Exe }
    throw (T 'error.noPython')
}

# Windows PowerShell writes to a pipe in the console's OEM code page.
function Get-SetupPowerShell { return (Join-Path $PSHOME 'powershell.exe') }

function Get-SetupAccessValues {
    <# What an access mode means for the private configuration. #>
    param([hashtable] $Access)
    switch ($Access.Mode) {
        'vps'    { return @{ BaseUrl = "https://$($Access.HostName)/"; Trusted = (@($Access.VpsAddresses) -join ', '); RequireHttps = $true } }
        'direct' { return @{ BaseUrl = "https://$($Access.HostName)/"; Trusted = $null; RequireHttps = $true } }
        'lan'    { return @{ BaseUrl = $null; Trusted = $null; RequireHttps = $false } }
        default  { return @{ BaseUrl = $null; Trusted = $null; RequireHttps = $true } }
    }
}

function Get-SetupPackageFiles {
    <# Every file the copy brings, as paths relative to the package root (the same exclusions as robocopy's). #>
    param([string] $Source)
    $root = [System.IO.Path]::GetFullPath($Source).TrimEnd('\')
    $files = New-Object System.Collections.Generic.List[string]
    $pending = New-Object System.Collections.Generic.Stack[string]
    $pending.Push($root)
    while ($pending.Count -gt 0) {
        $folder = $pending.Pop()
        foreach ($entry in @(Get-ChildItem -LiteralPath $folder -Force -ErrorAction SilentlyContinue)) {
            if ($entry.PSIsContainer) {
                $top = ($folder -eq $root -and $script:SetupCopyExcludeTopDirs -contains $entry.Name)
                if (-not $top -and $script:SetupCopyExcludeDirs -notcontains $entry.Name) { $pending.Push($entry.FullName) }
                continue
            }
            $skip = $false
            foreach ($pattern in $script:SetupCopyExcludeFiles) { if ($entry.Name -like $pattern) { $skip = $true; break } }
            if (-not $skip) { $files.Add($entry.FullName.Substring($root.Length + 1)) }
        }
    }
    $files.Sort([System.StringComparer]::OrdinalIgnoreCase)
    return , $files.ToArray()
}

function Remove-SetupStaleFiles {
    <# An update copies over the old version, so a file the new one dropped would stay. Only what an earlier package brought is removed, never a file somebody added. #>
    param([hashtable] $State, [string] $Target, [string[]] $NewFiles)
    # A git working copy is git's to keep: a file left out of a package may well be tracked there.
    if (Test-Path -LiteralPath (Join-Path $Target '.git')) { Write-SetupLog (T 'log.copy.gitTree' $Target) 'ok'; return }
    $manifest = Join-Path $Target 'runtime\installer-files.txt'
    if (Test-Path -LiteralPath $manifest -PathType Leaf) {
        $keep = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($relative in $NewFiles) { [void] $keep.Add($relative) }
        $rootPrefix = [System.IO.Path]::GetFullPath($Target).TrimEnd('\') + '\'
        foreach ($relative in [System.IO.File]::ReadAllLines($manifest)) {
            $relative = $relative.Trim()
            if (-not $relative -or $keep.Contains($relative) -or $relative -like '*.local.*') { continue }
            $path = [System.IO.Path]::GetFullPath((Join-Path $Target $relative))
            # A list is a file on disk: whatever it says, nothing outside the installation is deleted.
            if (-not $path.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
            Invoke-SetupChange -What (T 'log.copy.stale' $path) -Do { Remove-Item -LiteralPath $path -Force -ErrorAction Stop } | Out-Null
        }
    }
    Invoke-SetupChange -What (T 'log.copy.manifest' $manifest $NewFiles.Count) -Do {
        Write-SetupTextFile $manifest (($NewFiles -join "`r`n") + "`r`n")
    } | Out-Null
}

function Step-BuildFrontend {
    <# Builds the interface of a clone before anything is copied. The folder of its node goes first on PATH: one installed a minute ago is not there yet. #>
    param([hashtable] $State)
    $frontend = $State.Env.Frontend
    $node = $frontend.Node
    if (-not $node -or -not $node.Ok) { throw (T 'error.frontend.node') }
    $packs = @($frontend.Packs)
    if ($packs.Count -gt 0) { Write-SetupLog (T 'plan.frontend.packs' ($packs -join ', ')) 'ok' } else { Write-SetupLog (T 'plan.frontend.public') 'ok' }
    $folder = Join-Path $State.SourceRoot 'frontend'
    $nodeDir = Split-Path -Parent $node.Exe
    # No colour codes in the log window, and a pack of which nothing is left stops the build.
    $environment = @{ npm_config_update_notifier = 'false'; npm_config_fund = 'false'; npm_config_audit = 'false'; NO_COLOR = '1'; MEDIA_BUILD_STRICT = '1' }
    if (@($env:Path.Split(';') | Where-Object { $_.TrimEnd('\') -ieq $nodeDir.TrimEnd('\') }).Count -eq 0) { $environment['PATH'] = $nodeDir + ';' + $env:Path }
    Invoke-SetupCommand -File $node.Exe -Arguments @($node.Npm, 'ci', '--no-audit', '--no-fund') -WorkingDirectory $folder -Environment $environment -TimeoutSeconds 1800 | Out-Null
    Invoke-SetupCommand -File $node.Exe -Arguments @($node.Npm, 'run', 'build') -WorkingDirectory $folder -Environment $environment -TimeoutSeconds 3600 | Out-Null
    $index = Join-Path $State.SourceRoot 'public\assets\build\index.html'
    if (-not $script:SetupContext.DryRun -and -not (Test-Path -LiteralPath $index -PathType Leaf)) { throw (T 'error.frontend.noBuild' $index) }
}

function Save-SetupRecord {
    <# Written down at once, so that a run that stops half way can still be undone. #>
    param([hashtable] $State, [scriptblock] $Change)
    $paths = Get-SetupPaths $State
    $file = if ($State.Flow -eq 'install') { $paths.PendingFile } else { $paths.StateFile }
    $record = Read-SetupJsonFile $file
    if (-not $record) { $record = @{} }
    & $Change $record
    Invoke-SetupChange -What (T 'log.state.write' $file) -Do { Write-SetupTextFile $file (ConvertTo-Json -InputObject $record -Depth 6) } | Out-Null
}

function Start-SetupInstallation {
    <# From here until Step-SaveState the folder is an installation in progress, and the registry says where it is. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    if ($State.Flow -ne 'install' -or (Test-Path -LiteralPath $paths.PendingFile)) { return }
    $marker = @{ started = (Get-Date).ToString('s'); source = [string] $State.SourceRoot; parent_made = [string] $State.Results.ParentMade }
    Invoke-SetupChange -What (T 'log.pending.write' $paths.PendingFile) -Do { Write-SetupTextFile $paths.PendingFile (ConvertTo-Json -InputObject $marker -Depth 2) } | Out-Null
    try { Set-SetupInstallRoot $paths.Root } catch { Write-SetupLog ([string] $_.Exception.Message) 'warn' }
}

function Set-SetupInstallRoot {
    param([string] $Root)
    Invoke-SetupChange -What "New-ItemProperty -Path '$script:SetupRegistryKey' -Name InstallRoot -Value '$Root'" -Do {
        if (-not (Test-Path -Path $script:SetupRegistryKey)) { New-Item -Path $script:SetupRegistryKey -Force -ErrorAction Stop | Out-Null }
        New-ItemProperty -Path $script:SetupRegistryKey -Name 'InstallRoot' -Value $Root -PropertyType String -Force -ErrorAction Stop | Out-Null
    } | Out-Null
}

function Step-RemoveRecord {
    <# The last thing an uninstall does: until then a later start still finds the installation. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    foreach ($file in @($paths.PendingFile, $paths.UpdateFile)) {
        if (Test-Path -LiteralPath $file) { Invoke-SetupChange -What "Remove-Item '$file'" -Do { Remove-Item -LiteralPath $file -Force -ErrorAction Stop } | Out-Null }
    }
    if (Get-SetupInstallRoot) { Remove-SetupInstallRoot }
    # The configuration stays, and with it the record "Repair" brings the server back from.
    $record = Read-SetupJsonFile $paths.StateFile
    if ($record) {
        $record.uninstalled = (Get-Date).ToString('s')
        Invoke-SetupChange -What (T 'log.state.write' $paths.StateFile) -Do { Write-SetupTextFile $paths.StateFile (ConvertTo-Json -InputObject $record -Depth 6) } | Out-Null
    }
}

function Remove-SetupInstallRoot {
    Invoke-SetupChange -What "Remove-Item '$script:SetupRegistryKey'" -Do {
        Remove-Item -Path $script:SetupRegistryKey -Force -ErrorAction Stop
        $parent = Split-Path -Parent $script:SetupRegistryKey
        if (@(Get-ChildItem -Path $parent -ErrorAction SilentlyContinue).Count -eq 0 -and @((Get-Item -Path $parent).Property).Count -eq 0) { Remove-Item -Path $parent -Force -ErrorAction SilentlyContinue }
    } | Out-Null
}

function Remove-SetupFormerLaunchers {
    <# Before 1.7.0 the installers had other names. An installation made by hand has no list of files, so they are known by what is in them. #>
    param([hashtable] $State)
    foreach ($kind in @(@('*.cmd', 'Install.cmd', 'installer\Setup.ps1'), @('*.sh', 'install-debian.sh', 'installer/debian/lib'))) {
        foreach ($file in @(Get-ChildItem -LiteralPath $State.TargetRoot -Filter $kind[0] -File | Where-Object { $_.Name -ne $kind[1] })) {
            $lines = [System.IO.File]::ReadAllLines($file.FullName)
            if ($lines.Count -lt 2 -or $lines[1] -notmatch '^(rem|#) TryHackX Media Server' -or -not ($lines -join "`n").Contains($kind[2])) { continue }
            Invoke-SetupChange -What (T 'log.copy.stale' $file.FullName) -Do { Remove-Item -LiteralPath $file.FullName -Force -ErrorAction Stop } | Out-Null
        }
    }
}

function Set-SetupUpdateMarker {
    <# While it is there the site says that an update is running, and the next start of the wizard offers to finish it. #>
    param([hashtable] $State, [hashtable] $Change)
    $file = (Get-SetupPaths $State).UpdateFile
    $record = Read-SetupJsonFile $file
    if (-not $record) { $record = @{ started = (Get-Date).ToString('s'); from = (Get-SetupVersion $State.TargetRoot); copied = [bool] $State.InPlace } }
    $record.to = [string] $State.Version
    $record.source = [string] $State.SourceRoot
    foreach ($key in $Change.Keys) { $record[$key] = $Change[$key] }
    Invoke-SetupChange -What (T 'log.update.marker' $file) -Do { Write-SetupTextFile $file (ConvertTo-Json -InputObject $record -Depth 2) } | Out-Null
}

function Clear-SetupUpdateMarker {
    param([hashtable] $State)
    $file = (Get-SetupPaths $State).UpdateFile
    if (-not (Test-Path -LiteralPath $file)) { return }
    Invoke-SetupChange -What (T 'log.update.markerGone' $file) -Do { Remove-Item -LiteralPath $file -Force -ErrorAction Stop } | Out-Null
}

function Step-KeepPrevious {
    <# The version this update replaces, for the way back. Private files are not in it: they stay where they are. #>
    param([hashtable] $State)
    $root = $State.TargetRoot.TrimEnd('\')
    # Half replaced already by an update that stopped: what was kept then is the whole version.
    if ($State.Env.Existing.Update -and $State.Env.Existing.Update.copied) { Write-SetupLog (T 'log.previous.kept') 'ok'; return }
    if (-not (Test-Path -LiteralPath (Join-Path $root '.venv\Scripts\python.exe'))) { Write-SetupLog (T 'log.previous.noPython') 'warn'; return }
    $folder = Join-Path $root 'backups\previous'
    $outside = $script:SetupCopyExcludeDirs + @((Join-Path $root 'frontend'), (Join-Path $root 'config\origin'), (Join-Path $root 'config\tls'))
    $robocopy = Join-Path $env:SystemRoot 'System32\robocopy.exe'
    if (-not $script:SetupContext.DryRun) {
        $taken = 0
        foreach ($top in @(Get-ChildItem -LiteralPath $root -Force | Where-Object { $_.Name -eq '.venv' -or ($outside -notcontains $_.Name -and $outside -notcontains $_.FullName) })) {
            $taken += [long] (Get-ChildItem -LiteralPath $top.FullName -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum
        }
        $free = (Get-SetupDisk $root).FreeBytes
        if ($free -lt $taken + 1GB) {
            $message = T 'log.previous.noRoom' ([Math]::Ceiling($taken / 1MB))
            Write-SetupLog $message 'warn'; [void] $State.Results.Warnings.Add($message)
            return
        }
    }
    # The record is written last: without it nobody is offered half a copy.
    Invoke-SetupChange -What (T 'log.previous.folder' $folder) -Do {
        Protect-SetupFolder $folder
        Remove-Item -LiteralPath (Join-Path $folder 'previous.json') -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Path (Join-Path $folder 'scripts') -Force | Out-Null
        foreach ($name in 'start-stage-windows.ps1', 'stop-stage-windows.ps1', 'say-windows.ps1') { Copy-Item -LiteralPath (Join-Path $State.SourceRoot "scripts\$name") -Destination (Join-Path $folder 'scripts') -Force }
    } | Out-Null
    $quiet = @('/MIR', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH')
    Invoke-SetupCommand -File $robocopy -OemOutput -SuccessCodes (0..7) -Arguments (@($root, (Join-Path $folder 'program')) + $quiet + @('/XD') + $outside + @('/XF') + $script:SetupCopyExcludeFiles) | Out-Null
    # On its own: the names left out above are names of folders inside Python's packages too.
    Invoke-SetupCommand -File $robocopy -OemOutput -SuccessCodes (0..7) -Arguments (@((Join-Path $root '.venv'), (Join-Path $folder 'program\.venv')) + $quiet) | Out-Null
    $record = @{ version = (Get-SetupVersion $root); replaced_by = [string] $State.Version; kept = (Get-Date).ToString('s'); database_copy = [string] $State.Results.DatabaseBackup }
    Invoke-SetupChange -What (T 'log.previous.record' $record.version) -Do { Write-SetupTextFile (Join-Path $folder 'previous.json') (ConvertTo-Json -InputObject $record) } | Out-Null
}

function Step-RestorePrevious {
    <# The kept version over the present one. The database and the private configuration stay as they are. #>
    param([hashtable] $State)
    $previous = $State.Env.Existing.Previous
    $root = $State.TargetRoot.TrimEnd('\')
    $robocopy = Join-Path $env:SystemRoot 'System32\robocopy.exe'
    $State.Results.HalfDone = $true
    $quiet = @('/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH')
    Invoke-SetupCommand -File $robocopy -OemOutput -SuccessCodes (0..7) -Arguments (@($previous.Program, $root, '/E') + $quiet + @('/XD', (Join-Path $previous.Program '.venv'))) | Out-Null
    foreach ($whole in 'public\assets\build', '.venv') {
        Invoke-SetupCommand -File $robocopy -OemOutput -SuccessCodes (0..7) -Arguments (@((Join-Path $previous.Program $whole), (Join-Path $root $whole), '/MIR') + $quiet) | Out-Null
    }
    Remove-SetupStaleFiles $State $root (Get-SetupPackageFiles $previous.Program)
    $State.Results.HalfDone = $false
}

function Copy-SetupFfmpeg {
    <# An FFmpeg found inside the package goes along: the package may be deleted afterwards. #>
    param([hashtable] $State)
    $source = $State.SourceRoot.TrimEnd('\') + '\'
    $path = [string] $State.FfmpegPath
    if (-not $path.StartsWith($source, [StringComparison]::OrdinalIgnoreCase)) { return }
    $relative = $path.Substring($source.Length)
    $target = Join-Path $State.TargetRoot $relative
    if (-not (Test-Path -LiteralPath $target)) {
        # runtime\ffmpeg-7.1\bin\ffmpeg.exe: the folder below runtime, with its licences.
        $parts = $relative.Split('\')
        $folder = if ($parts.Count -gt 3) { $parts[0..1] -join '\' } else { Split-Path -Parent $relative }
        Invoke-SetupCommand -File (Join-Path $env:SystemRoot 'System32\robocopy.exe') -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) -Arguments @(
            (Join-Path $source $folder), (Join-Path $State.TargetRoot $folder), '/E', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH') | Out-Null
    }
    $State.FfmpegPath = $target
}

function Step-CopyFiles {
    param([hashtable] $State)
    if ($State.InPlace) { Write-SetupLog (T 'log.copy.inPlace' $State.TargetRoot); return }
    Start-SetupInstallation $State
    # The folder is this window's own now: going back to its page must not refuse it.
    $State.Results.CopiedTo = [string] $State.TargetRoot
    if ($State.Flow -eq 'update') { $State.Results.HalfDone = $true }
    $robocopy = Join-Path $env:SystemRoot 'System32\robocopy.exe'
    $source = $State.SourceRoot.TrimEnd('\')
    $target = $State.TargetRoot.TrimEnd('\')
    # A name in /XD matches at any depth; a full path matches that one folder only.
    $excludeDirs = @($script:SetupCopyExcludeDirs) + @($script:SetupCopyExcludeTopDirs | ForEach-Object { Join-Path $source $_ })
    $excludeFiles = $script:SetupCopyExcludeFiles
    $arguments = @($source, $target, '/E', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH', '/XD') + $excludeDirs + @('/XF') + $excludeFiles
    Invoke-SetupCommand -File $robocopy -Arguments $arguments -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) | Out-Null
    if ($State.Flow -eq 'update') {
        # The files of the interface are named after their content; without mirroring every update would leave the old ones.
        $build = 'public\assets\build'
        Invoke-SetupCommand -File $robocopy -Arguments @((Join-Path $source $build), (Join-Path $target $build), '/MIR', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH') `
            -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) | Out-Null
    }
    if ($State.Flow -eq 'install') { Copy-SetupFfmpeg $State }
    Remove-SetupStaleFiles $State $target (Get-SetupPackageFiles $source)
    if ($State.Flow -eq 'update') { Set-SetupUpdateMarker $State @{ copied = $true } }
}

function Get-SetupServiceAccountSids {
    <#
        The accounts the server's tasks run as: the one running the wizard and the ones the tasks name now.
        They run with limited rights, where the Administrators group does not count, so each needs its own entry.
    #>
    param([hashtable] $State)
    $sids = New-Object System.Collections.ArrayList
    [void] $sids.Add([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    if ($State.Mode -eq 'maintain' -and $State.Env -and $State.Env.Existing) {
        foreach ($task in @($State.Env.Existing.ServiceTask, $State.Env.Existing.MaintenanceTask)) {
            if (-not $task -or -not $task.Exists -or -not $task.UserId) { continue }
            try {
                $sid = [string] (New-Object System.Security.Principal.NTAccount ([string] $task.UserId)).Translate([System.Security.Principal.SecurityIdentifier]).Value
                if (-not $sids.Contains($sid)) { [void] $sids.Add($sid) }
            } catch { }
        }
    }
    return @($sids)
}

function Protect-SetupFolder {
    <# A folder for private keys: no inherited permissions; this account, SYSTEM and the administrators only. #>
    param([string] $Path)
    New-Item -ItemType Directory -Path $Path -Force | Out-Null
    $security = New-Object System.Security.AccessControl.DirectorySecurity
    $security.SetAccessRuleProtection($true, $false)
    $inherit = [System.Security.AccessControl.InheritanceFlags] 'ContainerInherit, ObjectInherit'
    $none = [System.Security.AccessControl.PropagationFlags]::None
    foreach ($sid in @([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')) {
        $who = New-Object System.Security.Principal.SecurityIdentifier $sid
        $security.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($who, 'FullControl', $inherit, $none, 'Allow')))
    }
    [System.IO.Directory]::SetAccessControl($Path, $security)
}

function Step-HardenFolder {
    param([hashtable] $State)
    $target = $State.TargetRoot.TrimEnd('\')
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $grants = @(Get-SetupServiceAccountSids $State | ForEach-Object { "*${_}:(OI)(CI)M" })
    $parent = [string] (@($State.SavedState, $State.Pending) | Where-Object { $_ } | ForEach-Object { $_.parent_made } | Where-Object { $_ } | Select-Object -First 1)
    if ($State.Flow -eq 'install') {
        # Before the copy, so that nothing stands open meanwhile. A folder above that is made for this one is closed too:
        # whoever may rename it could put their own in its place.
        for ($above = Split-Path -Parent $target; $above -and -not (Test-Path -LiteralPath $above); $above = Split-Path -Parent $above) { $parent = $above }
        if (-not (Test-Path -LiteralPath $target)) { Invoke-SetupChange -What (T 'log.folder.create' $target) -Do { New-Item -ItemType Directory -Path $target -Force | Out-Null } | Out-Null }
    }
    if ($parent -and ($State.Flow -eq 'install' -or (Test-Path -LiteralPath $parent -PathType Container))) {
        Invoke-SetupCommand -File $icacls -OemOutput -Arguments @(
            $parent, '/inheritance:r', '/grant:r', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-545:(OI)(CI)RX', '/Q') | Out-Null
        $State.Results.ParentMade = $parent
    }
    # Every account can change a folder made under C:\, and this one holds code that Apache runs as SYSTEM.
    Invoke-SetupCommand -File $icacls -OemOutput -Arguments (@(
            $target, '/inheritance:r', '/grant:r', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F') + $grants + @('/Q')
    ) | Out-Null
    # Remembered, so that a repair puts it back after a move or a restore took it away.
    $State.Results.Hardened = $true
}

function Step-ProtectSecrets {
    <# Closes the private files again: a move with robocopy /MOVE or a restore leaves only inherited rights. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $grants = @(Get-SetupServiceAccountSids $State | ForEach-Object { "*${_}:(F)" })
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    foreach ($folder in @('config\origin', 'config\tls')) {
        $path = Join-Path $paths.Root $folder
        if (Test-Path -LiteralPath $path -PathType Container) {
            Invoke-SetupChange -What (T 'log.cert.folder' $path) -Do { Protect-SetupFolder $path } | Out-Null
        }
    }
    $files = @(Get-SetupSecretFiles $paths.Root)
    foreach ($file in $files) {
        Invoke-SetupCommand -File $icacls -OemOutput -Arguments (@($file, '/inheritance:r', '/grant:r') + $grants + @('*S-1-5-18:(F)', '*S-1-5-32-544:(F)', '/Q')) | Out-Null
    }
    if ($files.Count -eq 0) { Write-SetupLog (T 'log.secrets.none') 'ok' }
}

function Step-DownloadPackages {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $lock = Join-Path $State.SourceRoot 'requirements.lock'
    $python = if (Test-SetupPip $paths.VenvPython) { $paths.VenvPython } else { [string] $State.Env.Python.Exe }
    if ($State.Results.Packages -and (Test-Path -LiteralPath $State.Results.Packages)) { return }
    $pip = @('-m', 'pip', '--disable-pip-version-check')
    $required = @('--require-hashes', '-r', $lock)
    if ($python -eq $paths.VenvPython) {
        $check = Invoke-SetupProcess -File $python -Arguments ($pip + @('install', '--dry-run', '--no-index', '--quiet') + $required) -Quiet -TimeoutSeconds 300
        if ($check.ExitCode -eq 0) { Write-SetupLog (T 'log.packages.current') 'ok'; return }
    }
    $folder = Join-Path ([System.IO.Path]::GetTempPath()) ('thx-packages-' + [Guid]::NewGuid().ToString('N'))
    try {
        Invoke-SetupCommand -File $python -Arguments ($pip + @('download', '--dest', $folder) + $required) -TimeoutSeconds 1800 `
            -Environment @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1' } | Out-Null
    } catch {
        Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-SetupCancelled) { throw }
        throw (T 'error.packages')
    }
    $State.Results.Packages = $folder
}

function Step-CheckSettings {
    <# The settings as the new version reads them, asked while the old one still runs. Reads only, so a dry run asks too. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $result = Invoke-SetupProcess -File (Get-SetupHelperPython $State) -WorkingDirectory $State.SourceRoot -Quiet -TimeoutSeconds 60 `
        -Environment @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1'; PYTHONDONTWRITEBYTECODE = '1' } `
        -Arguments @((Join-Path $State.SourceRoot 'scripts\install.py'), '--check-config', '--config', $paths.Config)
    if ($result.ExitCode -ne 0) { throw (Get-SetupReason $result) }
    Write-SetupLog (T 'log.settings.ok') 'ok'
}

function Step-LongPaths {
    param([hashtable] $State)
    $key = $script:SetupNames.LongPaths
    Invoke-SetupChange -What "Set-ItemProperty '$key' LongPathsEnabled 1" -Do { Set-ItemProperty -LiteralPath $key -Name 'LongPathsEnabled' -Value 1 -Type DWord } | Out-Null
}

function Step-PythonEnvironment {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $python = $State.Env.Python.Exe
    $arguments = @((Join-Path $paths.Scripts 'install.py'), '--non-interactive', '--port', [string] $State.ServicePort)
    $environment = @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1' }
    $venvDir = Join-Path $paths.Root '.venv'
    $packages = [string] $State.Results.Packages
    if ($packages) { $arguments += @('--packages', $packages) }
    if (@('update', 'repair') -contains $State.Flow) { $State.Results.HalfDone = $true }
    if ((Test-Path -LiteralPath $venvDir) -and -not (Test-SetupPip $paths.VenvPython)) {
        Invoke-SetupChange -What (T 'log.venv.broken' $venvDir) -Do { Remove-Item -LiteralPath $venvDir -Recurse -Force } | Out-Null
    }
    Start-SetupInstallation $State
    if ($State.Flow -eq 'install' -and (Test-Path -LiteralPath $paths.Config)) {
        # install.py never rewrites a configuration. One from an earlier start may have been in use, so it is kept.
        if ($State.Results.ConfigCreated) {
            Invoke-SetupChange -What (T 'log.config.redo' $paths.Config) -Do { Remove-Item -LiteralPath $paths.Config -Force } | Out-Null
        } elseif ($State.ResumeRoot) {
            $copy = Join-Path (Split-Path -Parent $paths.Config) ('config.backup-{0}.local.toml' -f (Get-SetupStamp))
            Invoke-SetupChange -What (T 'log.config.kept' $copy) -Do { Move-Item -LiteralPath $paths.Config -Destination $copy } | Out-Null
        }
    }
    $fresh = -not (Test-Path -LiteralPath $paths.Config)
    if ($fresh) {
        $database = $State.Database
        $arguments += @('--db-host', [string] $database.Host, '--db-port', [string] $database.Port, '--db-name', [string] $database.Name, '--db-user', [string] $database.User)
        $ffmpeg = if ($State.FfmpegPath) { $State.FfmpegPath } else { 'ffmpeg' }
        $arguments += @('--ffmpeg-path', $ffmpeg)
        foreach ($root in @($State.Roots)) { $arguments += @('--root', ('{0}={1}' -f $root.Id, $root.Path)) }
        if (-not $State.Options.TitleLookup) { $arguments += '--no-title-lookup' }
        # install.py takes the password only from its own environment.
        $environment['MEDIA_SERVER_DB_PASSWORD'] = [string] $database.AppPassword
    }
    try {
        $result = Invoke-SetupCommand -File $python -Arguments $arguments -WorkingDirectory $paths.Root -Environment $environment -TimeoutSeconds 2400 -SuccessCodes @(0, 1)
        # install.py ends a refusal with one sentence; the pip output above it stays in the log.
        if ($result.ExitCode -ne 0) {
            $reason = Get-SetupReason $result
            throw $(if ($reason) { $reason } else { T 'error.command' 'install.py' $result.ExitCode '' })
        }
    } finally {
        # The configuration is written before the download, so after a failure it is there, and it is this run's.
        if ($fresh -and -not $script:SetupContext.DryRun -and (Test-Path -LiteralPath $paths.Config)) { $State.Results.ConfigCreated = $true }
    }
    if (-not $script:SetupContext.DryRun) {
        if (-not (Test-Path -LiteralPath $paths.Config)) { throw (T 'error.noConfig' $paths.Config) }
        if (-not (Test-Path -LiteralPath $paths.VenvPython)) { throw (T 'error.noVenv' $paths.VenvPython) }
    }
    if ($packages) { Remove-Item -LiteralPath $packages -Recurse -Force -ErrorAction SilentlyContinue; $State.Results.Remove('Packages') }
    if ($State.Flow -eq 'repair') { $State.Results.HalfDone = $false }
}

function Step-ConfigAccess {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $values = Get-SetupAccessValues $State.Access
    $exists = Test-Path -LiteralPath $paths.Config
    if (-not $exists) {
        # Only a dry run of a fresh installation gets here: the file is not there to compare with.
        Write-SetupLog (T 'log.config.access' $paths.Config ($(if ($values.BaseUrl) { $values.BaseUrl } else { '/' })) ($(if ($values.Trusted) { $values.Trusted } else { '-' })) ($(if ($values.RequireHttps) { 'true' } else { 'false' }))) 'dry'
        return
    }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'config-access' -Request @{
        config = $paths.Config; project_root = $State.SourceRoot; base_url = $values.BaseUrl; proxy_trusted = $values.Trusted
        require_https = $values.RequireHttps; dry_run = [bool] $script:SetupContext.DryRun
    }
    Write-SetupConfigAnswer $State $answer
}

function Write-SetupConfigAnswer {
    param([hashtable] $State, $Answer)
    if (-not $Answer.changed) { Write-SetupLog (T 'log.config.unchanged') 'ok'; return }
    $level = if ($script:SetupContext.DryRun) { 'dry' } else { 'ok' }
    foreach ($change in @($Answer.changes)) { Write-SetupLog ("config.local.toml: $change") $level }
    if (-not $Answer.backup) { return }
    Write-SetupLog (T 'log.config.backup' $Answer.backup)
    if ($State.Flow -ne 'install') { $State.ConfigBackup = @{ Path = (Get-SetupPaths $State).Config; Copy = [string] $Answer.backup } }
}

function Step-ConfigRoots {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $roots = @($State.Roots | ForEach-Object { @{ id = [string] $_.Id; path = [string] $_.Path } })
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'config-roots' -Request @{
        config = $paths.Config; project_root = $State.SourceRoot; roots = $roots; dry_run = [bool] $script:SetupContext.DryRun
    }
    Write-SetupConfigAnswer $State $answer
}

function Step-RemoveData {
    <# Only inside the installation folder, and only what the server made for itself. Media folders are never opened. #>
    param([hashtable] $State)
    $root = [System.IO.Path]::GetFullPath($State.TargetRoot).TrimEnd('\')
    # What the server made for itself, by name; anything else in runtime\ is somebody's.
    $takes = Get-SetupUninstall $State
    $targets = @()
    if ($takes.Data) {
        $targets += @('.venv', 'logs', 'runtime\sessions', 'runtime\thumbnails', 'runtime\subtitles', 'runtime\audio', 'runtime\filmweb-cache', 'runtime\stats', 'runtime\vps-bundle',
            'runtime\transfer-stage.json', 'runtime\transfer-stage.pid', 'backups\previous', $script:SetupNames.UpdateFile)
    }
    if ($takes.Config) {
        $targets += @('config\config.local.toml', 'config\origin', 'config\tls', $script:SetupNames.PendingFile, $script:SetupNames.StateFile)
        # The copies the helper keeps hold the same password and key.
        foreach ($copy in @(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Filter 'config.backup-*.local.toml' -File -ErrorAction SilentlyContinue)) {
            $targets += ('config\' + $copy.Name)
        }
        # Earlier runs' copies of server files go; this run's own stay as the record of what it just changed.
        $current = if ($State.BackupDir) { [System.IO.Path]::GetFullPath($State.BackupDir).TrimEnd('\') } else { '' }
        foreach ($run in @(Get-ChildItem -LiteralPath (Join-Path $root 'backups\installer') -Directory -ErrorAction SilentlyContinue)) {
            if ($run.FullName.TrimEnd('\') -ine $current) { $targets += ('backups\installer\' + $run.Name) }
        }
    }
    if ($State.Uninstall.RemoveCopies) { $targets += 'backups\database' }
    foreach ($relative in $targets) {
        $path = Join-Path $root $relative
        if (-not (Test-Path -LiteralPath $path)) { continue }
        Invoke-SetupChange -What "Remove-Item -Recurse -Force '$path'" -Do { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop } | Out-Null
    }
}
