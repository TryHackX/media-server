<#
    Steps on Apache and PHP, the certificate and the files for a VPS, with what takes them back.
    Every step can be run again: nothing here assumes it is the first attempt.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Find-SetupAdoptableOrigin {
    <# A self-signed certificate an HTTPS host here already serves, pinned by a VPS: taken over, so that VPS keeps working. #>
    param([hashtable] $State)
    foreach ($entry in @($State.Env.Wamp.Apache.HttpsEntries)) {
        if (-not $entry -or -not $entry.Certificate -or -not $entry.Key -or ([string] $entry.Certificate).Contains('${')) { continue }
        if (-not (Test-Path -LiteralPath $entry.Certificate -PathType Leaf) -or -not (Test-Path -LiteralPath $entry.Key -PathType Leaf)) { continue }
        try {
            $certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 (, [System.IO.File]::ReadAllBytes($entry.Certificate))
        } catch { continue }
        if ($certificate.Subject -eq $certificate.Issuer -and $certificate.NotAfter -gt (Get-Date).AddDays(30)) { return $entry }
    }
    return $null
}

function Step-Certificate {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $access = $State.Access
    $apache = $State.Env.Wamp.Apache
    if ($access.Mode -eq 'vps') {
        $certificate = $paths.OriginCert; $key = $paths.OriginKey
        # The name says nothing about the site: this certificate is what a scanner of the home address sees.
        $subject = '/CN=origin'
        $extra = @()
    } elseif ($access.Mode -eq 'direct' -and $access.SelfSigned) {
        $certificate = $paths.SelfCert; $key = $paths.SelfKey
        $subject = "/CN=$($access.HostName)"
        $extra = @('-addext', "subjectAltName=DNS:$($access.HostName)")
    } else {
        foreach ($file in @($access.CertificateFile, $access.KeyFile)) {
            if (-not $script:SetupContext.DryRun -and -not (Test-Path -LiteralPath $file -PathType Leaf)) { throw (T 'error.noCertificate' $file) }
        }
        Write-SetupLog (T 'log.cert.own' $access.CertificateFile) 'ok'
        return
    }
    $access.CertificateFile = $certificate
    $access.KeyFile = $key
    $folder = Split-Path -Parent $certificate
    if ((Test-Path -LiteralPath $certificate) -and (Test-Path -LiteralPath $key) -and -not $access.Regenerate) {
        # Kept, but its folder still private: a restore or a hand copy brings it back with inherited rights.
        Invoke-SetupChange -What (T 'log.cert.folder' $folder) -Do { Protect-SetupFolder $folder } | Out-Null
        Write-SetupLog (T 'log.cert.kept' $certificate) 'ok'
        return
    }
    if ($access.Mode -eq 'vps' -and -not $access.Regenerate) {
        $adopted = Find-SetupAdoptableOrigin $State
        if ($adopted) {
            Save-SetupCertificate $State $certificate $key
            Invoke-SetupChange -What (T 'log.cert.adopt' $adopted.Certificate $certificate) -Do {
                Protect-SetupFolder $folder
                Copy-Item -LiteralPath $adopted.Certificate -Destination $certificate -Force
                Copy-Item -LiteralPath $adopted.Key -Destination $key -Force
            } | Out-Null
            return
        }
    }
    Invoke-SetupChange -What (T 'log.cert.folder' $folder) -Do { Protect-SetupFolder $folder } | Out-Null
    Save-SetupCertificate $State $certificate $key
    # CA:FALSE, because `req -x509` makes an authority and Firefox refuses that from a server. A config of our own:
    # OpenSSL 1.1.1 refuses an extension given twice.
    $config = Join-Path ([System.IO.Path]::GetTempPath()) ('tryhackx-certificate-' + [guid]::NewGuid().ToString('N') + '.cnf')
    # No keyUsage: OpenSSL before 1.1.1h does not trust a self-issued certificate whose keyUsage lacks keyCertSign.
    # authorityKeyIdentifier: without it only one of two certificates of the same name is trusted during a replacement.
    $configText = @('[req]', 'distinguished_name = dn', 'prompt = no', 'x509_extensions = server', '[dn]', 'CN = origin', '[server]',
        'basicConstraints = critical, CA:FALSE', 'extendedKeyUsage = serverAuth', 'subjectKeyIdentifier = hash',
        'authorityKeyIdentifier = keyid:always', '') -join "`n"
    # A dry run writes nothing, not even a temporary file: the command is only shown.
    if (-not $script:SetupContext.DryRun) { [System.IO.File]::WriteAllText($config, $configText, (New-Object System.Text.UTF8Encoding($false))) }
    try {
        $arguments = @('req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-sha256', '-days', '3650',
            '-subj', $subject, '-keyout', $key, '-out', $certificate, '-config', $config) + $extra
        Invoke-SetupCommand -File $apache.OpenSsl -Arguments $arguments -TimeoutSeconds 120 | Out-Null
    } finally {
        Remove-Item -LiteralPath $config -Force -ErrorAction SilentlyContinue
    }
}

function Save-SetupCertificate {
    <# The pair about to be replaced is kept beside it, for the rollback and for a VPS that still trusts it. #>
    param([hashtable] $State, [string] $Certificate, [string] $Key)
    $stamp = Get-SetupStamp
    $saved = @()
    foreach ($pair in @(@($Certificate, 'cert'), @($Key, 'key'))) {
        $copy = $null
        if (Test-Path -LiteralPath $pair[0] -PathType Leaf) {
            $copy = Join-Path (Split-Path -Parent $pair[0]) ('previous-{0}-{1}.pem' -f $stamp, $pair[1])
            Invoke-SetupChange -What (T 'log.backup' $pair[0] $copy) -Do { Copy-Item -LiteralPath $pair[0] -Destination $copy } | Out-Null
        }
        $saved += @{ Path = $pair[0]; Copy = $copy }
    }
    if (-not $script:SetupContext.DryRun) { $State.CertificateBackup = $saved }
}

function Update-SetupServerFile {
    <# Puts a file the helper prepared in place of one of WampServer's, keeping a copy for the rollback. #>
    param([hashtable] $State, [string] $Path, [string] $NewFile)
    $existed = Test-Path -LiteralPath $Path -PathType Leaf
    $backup = if ($existed) { Backup-SetupFile $State $Path } else { $null }
    Write-SetupLog (T 'log.file.write' $Path) 'cmd'
    Copy-Item -LiteralPath $NewFile -Destination $Path -Force
    [void] $State.ApacheChanges.Add(@{ Path = $Path; Backup = $backup; Existed = $existed })
}

function Clear-SetupUndo {
    <# What has been done so far stays: a later failure no longer takes it back. #>
    param([hashtable] $State)
    $State.Backups = $null
    $State.ApacheChanges = New-Object System.Collections.ArrayList
    $State.ApacheChanged = $false
    $State.ApacheRestarting = $false
    $State.ConfigBackup = $null
    $State.CertificateBackup = $null
}

function Undo-SetupChanges {
    <# Every file this attempt changed and did not finish goes back: WampServer's, the private configuration, the certificate. #>
    param([hashtable] $State)
    $changes = @($State.ApacheChanges | Where-Object { $_ })
    [array]::Reverse($changes)
    foreach ($change in $changes) {
        try {
            if ($change.Existed -and $change.Backup) { Copy-Item -LiteralPath $change.Backup -Destination $change.Path -Force }
            elseif (-not $change.Existed) { Remove-Item -LiteralPath $change.Path -Force -ErrorAction SilentlyContinue }
            Write-SetupLog (T 'log.file.restored' $change.Path) 'warn'
        } catch {
            Write-SetupLog (T 'log.file.restoreFailed' $change.Path $_.Exception.Message) 'error'
        }
    }
    $config = $State.ConfigBackup
    if ($config) {
        try {
            # Written into the file that is there: it keeps its own permissions.
            [System.IO.File]::WriteAllBytes($config.Path, [System.IO.File]::ReadAllBytes($config.Copy))
            Remove-Item -LiteralPath $config.Copy -Force
            Write-SetupLog (T 'log.file.restored' $config.Path) 'warn'
        } catch { Write-SetupLog (T 'log.file.restoreFailed' $config.Path $_.Exception.Message) 'error' }
    }
    foreach ($file in @($State.CertificateBackup | Where-Object { $_ })) {
        try {
            if ($file.Copy) { Move-Item -LiteralPath $file.Copy -Destination $file.Path -Force }
            else { Remove-Item -LiteralPath $file.Path -Force -ErrorAction SilentlyContinue }
            Write-SetupLog (T 'log.file.restored' $file.Path) 'warn'
        } catch { Write-SetupLog (T 'log.file.restoreFailed' $file.Path $_.Exception.Message) 'error' }
    }
    $restart = ([bool] $State.ApacheRestarting -and $changes.Count -gt 0)
    Clear-SetupUndo $State
    if ($restart) {
        try { Restart-SetupService ([string] $State.Env.Wamp.Apache.Service.Name); [void] (Wait-SetupPort 80 40) }
        catch { Write-SetupLog ([string] $_.Exception.Message) 'error' }
    }
}

function Get-SetupAliasTarget {
    <# The file in WampServer's alias folder this installation owns (an existing one keeps its name). #>
    param([hashtable] $State)
    $wamp = $State.Env.Wamp
    $root = [System.IO.Path]::GetFullPath($State.TargetRoot).TrimEnd('\')
    foreach ($alias in @($State.Env.Existing.Aliases)) {
        if ($alias -and ([System.IO.Path]::GetFullPath($alias.Root).TrimEnd('\') -ieq $root)) { return $alias.File }
    }
    return (Join-Path $wamp.AliasDir $script:SetupNames.AliasFile)
}

function Step-ApacheModules {
    param([hashtable] $State)
    $apache = $State.Env.Wamp.Apache
    $missing = @(Get-SetupMissingModules $State.Access.Mode $apache)
    if ($missing.Count -eq 0) { Write-SetupLog (T 'log.apache.modulesOk') 'ok'; return }
    $request = @{ path = $apache.Conf; modules = $missing }
    $newFile = Join-Path (Get-SetupBackupDir $State) 'new\httpd.conf'
    if (-not $script:SetupContext.DryRun) { $request.output = $newFile }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'apache-modules' -Request $request
    if (@($answer.missing).Count -gt 0) { throw (T 'error.apache.noModule' (@($answer.missing) -join ', ')) }
    if (@($answer.enabled).Count -eq 0) { Write-SetupLog (T 'log.apache.modulesOk') 'ok'; return }
    if ($script:SetupContext.DryRun) {
        Write-SetupLog (T 'log.apache.enable' $apache.Conf (@($answer.enabled) -join ', ')) 'dry'
        return
    }
    Update-SetupServerFile $State $apache.Conf $newFile
    Write-SetupLog (T 'log.apache.enable' $apache.Conf (@($answer.enabled) -join ', ')) 'ok'
    $State.Results.ModulesEnabled = @($answer.enabled)
    $State.ApacheChanged = $true
}

function Set-SetupServerQuiet {
    <# Public modes: Apache and PHP stop naming themselves. The bytes around the edited lines stay as they were (a Latin-1 round trip). #>
    param([hashtable] $State)
    $edits = @(
        @{ Path = [string] $State.Env.Wamp.Apache.Conf; Pairs = @(@('ServerTokens', 'ServerTokens Prod'), @('ServerSignature', 'ServerSignature Off')) },
        # The comma keeps one pair a pair. Without it versions up to 1.2.0 wrote a lone "x" into php.ini instead.
        @{ Path = [string] $State.Env.Wamp.Php.Ini; Pairs = @(, @('expose_php', 'expose_php = Off')); Stray = '(?m)^x\r?\n' }
    )
    $latin = [System.Text.Encoding]::GetEncoding(28591)
    $replaced = @(Get-SetupQuietRecord $State)
    foreach ($edit in $edits) {
        if (-not $edit.Path -or -not (Test-Path -LiteralPath $edit.Path -PathType Leaf)) { continue }
        $original = $latin.GetString([System.IO.File]::ReadAllBytes($edit.Path))
        $text = if ($edit.Stray) { [regex]::Replace($original, $edit.Stray, '') } else { $original }
        $newline = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
        foreach ($pair in $edit.Pairs) {
            $pattern = '(?im)^[ \t]*' + [regex]::Escape($pair[0]) + '\b[^\r\n]*'
            $before = @([regex]::Matches($text, $pattern) | ForEach-Object { $_.Value })
            if ($before.Count -gt 0 -and @($before | Where-Object { $_ -cne $pair[1] }).Count -eq 0) { continue }
            # What was there first is what an uninstall puts back.
            if (@($replaced | Where-Object { $_.path -ieq $edit.Path -and $_.name -eq $pair[0] }).Count -eq 0) {
                $replaced += @{ path = $edit.Path; name = $pair[0]; line = $pair[1]; previous = $before }
            }
            if ($before.Count -gt 0) { $text = [regex]::Replace($text, $pattern, $pair[1]) }
            else { $text = $text.TrimEnd("`r", "`n") + $newline + $pair[1] + $newline }
        }
        if ($text -ceq $original) { Write-SetupLog (T 'log.apache.quietOk' $edit.Path) 'ok'; continue }
        if ($script:SetupContext.DryRun) { Write-SetupLog (T 'log.apache.quiet' $edit.Path) 'dry'; continue }
        $newFile = Join-Path (Join-Path (Get-SetupBackupDir $State) 'new') ([System.IO.Path]::GetFileName($edit.Path))
        New-Item -ItemType Directory -Path (Split-Path -Parent $newFile) -Force | Out-Null
        [System.IO.File]::WriteAllBytes($newFile, $latin.GetBytes($text))
        Update-SetupServerFile $State $edit.Path $newFile
        Write-SetupLog (T 'log.apache.quiet' $edit.Path) 'ok'
        $State.ApacheChanged = $true
    }
    if ($replaced.Count -eq 0) { return }
    $State.Results.Quiet = $replaced
    Save-SetupRecord $State { param($record) $record.quiet = $replaced }
}

function Get-SetupQuietRecord {
    param([hashtable] $State)
    foreach ($record in @(@{ quiet = $State.Results.Quiet }, $State.SavedState, $State.Pending)) {
        if ($record -and $record.quiet) { return @($record.quiet) }
    }
    return @()
}

function Restore-SetupServerQuiet {
    <# Gives back what Set-SetupServerQuiet replaced, where the wizard's line is still the one in the file. #>
    param([hashtable] $State)
    $latin = [System.Text.Encoding]::GetEncoding(28591)
    foreach ($file in @(Get-SetupQuietRecord $State | Group-Object { $_.path })) {
        if (-not (Test-Path -LiteralPath $file.Name -PathType Leaf)) { continue }
        $original = $latin.GetString([System.IO.File]::ReadAllBytes($file.Name))
        $text = $original
        foreach ($entry in $file.Group) {
            $pattern = '(?im)^[ \t]*' + [regex]::Escape($entry.name) + '\b[^\r\n]*'
            $found = @([regex]::Matches($text, $pattern))
            $previous = @($entry.previous | Where-Object { $_ })
            if (@($found | Where-Object { $_.Value -cne $entry.line }).Count -gt 0) { continue }
            if ($previous.Count -eq 0) { $text = [regex]::Replace($text, $pattern + '(\r?\n)?', ''); continue }
            for ($i = $found.Count - 1; $i -ge 0; $i--) {
                $text = $text.Remove($found[$i].Index, $found[$i].Length).Insert($found[$i].Index, $previous[[Math]::Min($i, $previous.Count - 1)])
            }
        }
        if ($text -ceq $original) { continue }
        if ($script:SetupContext.DryRun) { Write-SetupLog (T 'log.apache.quietBack' $file.Name) 'dry'; continue }
        $newFile = Join-Path (Join-Path (Get-SetupBackupDir $State) 'new') ([System.IO.Path]::GetFileName($file.Name))
        New-Item -ItemType Directory -Path (Split-Path -Parent $newFile) -Force | Out-Null
        [System.IO.File]::WriteAllBytes($newFile, $latin.GetBytes($text))
        Update-SetupServerFile $State $file.Name $newFile
        Write-SetupLog (T 'log.apache.quietBack' $file.Name) 'ok'
        $State.ApacheChanged = $true
    }
}

function Switch-SetupHttpsHosts {
    <# HTTPS hosts in Apache's other files (httpd-vhosts.conf is changed in one go with its DocumentRoot): off, or back on. #>
    param([hashtable] $State, [string] $Python, $Hosts, [bool] $Restore)
    $dry = [bool] $script:SetupContext.DryRun
    $files = @($Hosts | Where-Object { $_ -and $_.file -ine [string] $State.Env.Wamp.Apache.VhostsConf } | ForEach-Object { [string] $_.file } | Select-Object -Unique)
    foreach ($file in $files) {
        $request = @{ path = $file; restore = $Restore }
        $newFile = Join-Path (Get-SetupBackupDir $State) ('new\{0}-{1}' -f [array]::IndexOf($files, $file), [System.IO.Path]::GetFileName($file))
        if (-not $dry) { $request.output = $newFile }
        $answer = Invoke-SetupHelper -Python $Python -Command 'apache-hosts' -Request $request
        if (-not $answer.changed) { continue }
        foreach ($name in @($answer.hosts)) {
            if ($Restore) { Write-SetupLog (T 'log.apache.hostBack' "$name  ($file)") $(if ($dry) { 'dry' } else { 'ok' }) }
            else { Write-SetupLog (T 'log.apache.hostOff' "$name  ($file)") $(if ($dry) { 'dry' } else { 'warn' }) }
        }
        if ($dry) { continue }
        Update-SetupServerFile $State $file $newFile
        $State.ApacheChanged = $true
    }
}

function Test-SetupPacksOpen {
    <# An owner's own presets on the site, and an Apache file made by hand that hands them to anybody. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $alias = $State.Env.Existing.Alias
    if (-not $alias -or -not (Test-Path -LiteralPath $alias.File -PathType Leaf)) { return $false }
    $key = 'TRYHACKX_PACKS_KEY'
    if (-not [System.IO.File]::ReadAllText($paths.Template).Contains($key) -or [System.IO.File]::ReadAllText($alias.File).Contains($key)) { return $false }
    $assets = Join-Path $paths.Build 'assets'
    $own = @(foreach ($name in 'milkdrop', 'shaders', 'vendor') { Get-Item -LiteralPath (Join-Path $assets $name) -ErrorAction SilentlyContinue })
    # The presets of mscopes come with every release.
    $own += @(Get-ChildItem -LiteralPath (Join-Path $assets 'avs') -Directory -ErrorAction SilentlyContinue | Where-Object { @('mscopes', 'resources') -notcontains $_.Name })
    return $own.Count -gt 0
}

function Step-ApacheConfig {
    param([hashtable] $State)
    if (@('vps', 'direct') -contains [string] $State.Access.Mode) { Set-SetupServerQuiet $State }
    $paths = Get-SetupPaths $State
    $wamp = $State.Env.Wamp
    $apache = $wamp.Apache
    $access = $State.Access
    $python = Get-SetupHelperPython $State
    $aliasFile = Get-SetupAliasTarget $State
    $State.Results.AliasFile = $aliasFile
    $dry = [bool] $script:SetupContext.DryRun
    $newDir = Join-Path (Get-SetupBackupDir $State) 'new'

    $inspect = Invoke-SetupHelper -Python $python -Command 'apache-inspect' -Request @{
        httpd_conf = $apache.Conf; vhosts_conf = $apache.VhostsConf; alias_dir = $wamp.AliasDir; our_alias = $aliasFile; files = @($apache.Files)
    }
    $https = ($access.Mode -eq 'vps' -or $access.Mode -eq 'direct')
    $secureHosts = @($inspect.virtual_hosts | Where-Object { @($_.ports) -contains 443 })
    if ($https -and $secureHosts.Count -gt 0 -and -not $access.DisableExistingHttps) {
        throw (T 'error.apache.existingHttps' (@($secureHosts | ForEach-Object { $_.server_name }) -join ', '))
    }

    # Two alias files with the same routes cannot stay: Apache would serve the one it read last.
    foreach ($alias in @($inspect.aliases)) {
        if ($alias.file -ieq $aliasFile) { continue }
        if ($dry) { Write-SetupLog (T 'log.apache.removeAlias' $alias.file) 'dry'; continue }
        $backup = Backup-SetupFile $State $alias.file
        Write-SetupLog (T 'log.apache.removeAlias' $alias.file) 'cmd'
        Remove-Item -LiteralPath $alias.file -Force
        [void] $State.ApacheChanges.Add(@{ Path = $alias.file; Backup = $backup; Existed = $true })
        $State.ApacheChanged = $true
    }

    $conf = @{
        root = $paths.Root; service_port = [int] $State.ServicePort; mode = [string] $access.Mode
        host_name = $access.HostName; vps_addresses = @($access.VpsAddresses); allow_lan = [bool] $access.AllowLan
        certificate_file = $access.CertificateFile; certificate_key_file = $access.KeyFile
        add_listen_443 = ($https -and -not $inspect.listen_443)
        generated = (Get-Date).ToString('yyyy-MM-dd HH:mm')
    }
    $request = @{ template = $paths.Template; conf = $conf }
    $newAlias = Join-Path $newDir ([System.IO.Path]::GetFileName($aliasFile))
    if (-not $dry) { $request.output = $newAlias }
    $rendered = Invoke-SetupHelper -Python $python -Command 'apache-render' -Request $request
    $summary = (T 'log.apache.alias' $aliasFile $rendered.lines (@($rendered.access) -join '; '))
    if ($dry) { Write-SetupLog $summary 'dry' }
    else {
        Update-SetupServerFile $State $aliasFile $newAlias
        Write-SetupLog $summary 'ok'
        $State.ApacheChanged = $true
    }

    # Port 443 is the wizard's while a mode needs it; afterwards the hosts it switched off come back.
    $vhostRequest = @{ path = $apache.VhostsConf; document_root = $paths.Build; restore_hosts = (-not $https) }
    if ($https -and $secureHosts.Count -gt 0) { $vhostRequest.disable_port = 443 }
    Switch-SetupHttpsHosts $State $python $(if ($https) { $secureHosts } else { $inspect.switched_off }) (-not $https)
    $newVhosts = Join-Path $newDir 'httpd-vhosts.conf'
    if (-not $dry) { $vhostRequest.output = $newVhosts }
    $vhosts = Invoke-SetupHelper -Python $python -Command 'apache-vhosts-set' -Request $vhostRequest
    foreach ($name in @($vhosts.disabled_hosts)) { Write-SetupLog (T 'log.apache.hostOff' $name) $(if ($dry) { 'dry' } else { 'warn' }) }
    foreach ($name in @($vhosts.restored_hosts)) { Write-SetupLog (T 'log.apache.hostBack' $name) $(if ($dry) { 'dry' } else { 'ok' }) }
    if ($vhosts.info.adopted) { Write-SetupLog (T 'log.apache.docrootAdopted' $apache.VhostsConf) 'ok' }
    elseif (-not $vhosts.changed) { Write-SetupLog (T 'log.apache.docrootOk' $apache.VhostsConf) 'ok' }
    elseif ($dry) { Write-SetupLog (T 'log.apache.docroot' $apache.VhostsConf $vhosts.info.previous $paths.Build) 'dry' }
    else {
        Update-SetupServerFile $State $apache.VhostsConf $newVhosts
        Write-SetupLog (T 'log.apache.docroot' $apache.VhostsConf $vhosts.info.previous $paths.Build) 'ok'
        $State.ApacheChanged = $true
    }
}

function Step-ApacheTest {
    param([hashtable] $State)
    $apache = $State.Env.Wamp.Apache
    # The file is named, because the binary may have been built with another ServerRoot.
    $arguments = @('-t', '-f', [string] $apache.Conf)
    $shown = (ConvertTo-NativeArgument $apache.Httpd) + ' ' + (Join-NativeArguments $arguments)
    if ($script:SetupContext.DryRun) { Write-SetupLog $shown 'dry'; return }
    Write-SetupLog $shown 'cmd'
    $result = Invoke-SetupProcess -File $apache.Httpd -Arguments $arguments -OemOutput -Quiet -TimeoutSeconds 60
    $lines = @($result.Output | Where-Object { $_ -and $_ -notmatch '^AH00112' })
    if ($result.ExitCode -ne 0) {
        foreach ($line in $lines) { Write-SetupLog $line 'error' }
        throw (T 'error.apache.syntax' ((@($lines | Select-Object -Last 2) -join ' ').Trim()))
    }
    Write-SetupLog (T 'log.apache.syntaxOk') 'ok'
}

function Wait-SetupPort {
    param([int] $Port, [int] $Seconds = 30)
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        if (@(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue).Count -gt 0) { return $true }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Restart-SetupService {
    param([string] $Name)
    $current = Get-Service -Name $Name -ErrorAction Stop
    if ($current.Status -eq 'Running') { Restart-Service -Name $Name -Force -ErrorAction Stop } else { Start-Service -Name $Name -ErrorAction Stop }
}

function Step-ApacheRestart {
    param([hashtable] $State)
    $service = [string] $State.Env.Wamp.Apache.Service.Name
    if (-not $State.ApacheChanged -and $State.Env.Wamp.Apache.Service.Running -and -not $script:SetupContext.DryRun) {
        Write-SetupLog (T 'log.apache.noRestart') 'ok'
        Clear-SetupUndo $State
        return
    }
    if ($script:SetupContext.DryRun) { Write-SetupLog "Restart-Service -Name $service" 'dry'; return }
    Write-SetupLog "Restart-Service -Name $service" 'cmd'
    $failure = $null
    $State.ApacheRestarting = $true
    try { Restart-SetupService $service } catch { $failure = [string] $_.Exception.Message }
    if (-not $failure -and -not (Wait-SetupPort 80 40)) { $failure = (T 'error.apache.noListen') }
    if ($failure) { throw (T 'error.apache.restart' $failure) }
    Clear-SetupUndo $State
    Write-SetupLog (T 'log.apache.restarted') 'ok'
}

function Step-VpsBundle {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $access = $State.Access
    $request = @{
        template_dir = $paths.VpsTemplates; output_dir = $paths.BundleDir; host_name = [string] $access.HostName
        home_address = [string] $access.HomeAddress; vps_addresses = @($access.VpsAddresses); lan_address = [string] $State.Env.Lan.Address
        certificate = $paths.OriginCert; generated = (Get-Date).ToString('yyyy-MM-dd'); dry_run = [bool] $script:SetupContext.DryRun
    }
    # Only the VPS gets in when no general Apache rule is left on and no firewall profile is off.
    $genericLeft = (-not $State.Options.DisableGenericRules) -and @($State.Env.Firewall.Generic | Where-Object { $_ -and $_.Enabled }).Count -gt 0
    $profilesOn = $true
    try { $profilesOn = @(Get-NetFirewallProfile -ErrorAction Stop | Where-Object { [string] $_.Enabled -eq 'False' }).Count -eq 0 } catch { }
    $request.firewall_managed = ([bool] $State.Env.Firewall.Available -and -not $genericLeft -and $profilesOn)
    $State.Results.BundleDir = $paths.BundleDir
    if (-not (Test-Path -LiteralPath $paths.OriginCert)) {
        # A dry run of a fresh installation: there is no certificate to read yet.
        Write-SetupLog (T 'log.bundle.files' $paths.BundleDir 'tryhackx-media.conf, tryhackx-media-ssl.conf, origin.crt, maintenance.html, INSTRUKCJA-VPS.md, VPS-GUIDE.md, vps-setup.sh') 'dry'
        return
    }
    try {
        $certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $paths.OriginCert
        $request.certificate_not_after = $certificate.NotAfter.ToString('yyyy-MM-dd')
    } catch { }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'vps-bundle' -Request $request
    $level = if ($script:SetupContext.DryRun) { 'dry' } else { 'ok' }
    Write-SetupLog (T 'log.bundle.files' $paths.BundleDir (@($answer.files) -join ', ')) $level
    # Windows opens nothing with .md, so each guide has a .txt twin.
    $guide = if ($script:SetupContext.Language -eq 'en') { 'VPS-GUIDE' } else { 'INSTRUKCJA-VPS' }
    foreach ($name in @('INSTRUKCJA-VPS', 'VPS-GUIDE')) {
        $markdown = Join-Path $paths.BundleDir ($name + '.md')
        if ($script:SetupContext.DryRun -or -not (Test-Path -LiteralPath $markdown)) { continue }
        Copy-Item -LiteralPath $markdown -Destination (Join-Path $paths.BundleDir ($name + '.txt')) -Force
    }
    $State.Results.GuideFile = Join-Path $paths.BundleDir ($guide + '.txt')
}

function Step-RemoveApache {
    param([hashtable] $State)
    $apache = $State.Env.Wamp.Apache
    $aliasFile = Get-SetupAliasTarget $State
    $dry = [bool] $script:SetupContext.DryRun
    if (Test-Path -LiteralPath $aliasFile) {
        if ($dry) { Write-SetupLog (T 'log.apache.removeAlias' $aliasFile) 'dry' }
        else {
            $backup = Backup-SetupFile $State $aliasFile
            Write-SetupLog (T 'log.apache.removeAlias' $aliasFile) 'cmd'
            Remove-Item -LiteralPath $aliasFile -Force
            [void] $State.ApacheChanges.Add(@{ Path = $aliasFile; Backup = $backup; Existed = $true })
            $State.ApacheChanged = $true
        }
    }
    Restore-SetupServerQuiet $State
    Switch-SetupHttpsHosts $State (Get-SetupHelperPython $State) @($apache.HttpsOff | Where-Object { $_ } | ForEach-Object { @{ file = $_.File } }) $true
    $request = @{ path = $apache.VhostsConf }
    $newFile = Join-Path (Get-SetupBackupDir $State) 'new\httpd-vhosts.conf'
    if (-not $dry) { $request.output = $newFile }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'apache-vhosts-restore' -Request $request
    if (-not $answer.changed) { Write-SetupLog (T 'log.apache.docrootNotOurs' $apache.VhostsConf) 'warn' }
    elseif ($dry) { Write-SetupLog (T 'log.apache.docrootRestore' $apache.VhostsConf) 'dry' }
    else {
        Update-SetupServerFile $State $apache.VhostsConf $newFile
        Write-SetupLog (T 'log.apache.docrootRestore' $apache.VhostsConf) 'ok'
        $State.ApacheChanged = $true
    }
}
