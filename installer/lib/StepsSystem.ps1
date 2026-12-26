<#
    Steps on Windows itself: the firewall, the tasks, the services, the record of the installation and the last look.
    Every step can be run again: nothing here assumes it is the first attempt.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Get-SetupFirewallRules {
    <# The rules an access mode needs: data, so the summary page can list exactly what the step creates. #>
    param([hashtable] $Access)
    $rules = @()
    # Private networks only: on a hotel's network "local subnet" would let everyone in.
    switch ($Access.Mode) {
        'lan'    { $rules += @{ Name = 'TryHackX-Media-HTTP-LAN'; DisplayName = 'TryHackX Media Server - HTTP from the home network'; Port = 80; Remote = @('LocalSubnet'); Profile = 'Private' } }
        'direct' {
            $rules += @{ Name = 'TryHackX-Media-HTTP'; DisplayName = 'TryHackX Media Server - HTTP (redirect to HTTPS)'; Port = 80; Remote = @('Any'); Profile = 'Any' }
            $rules += @{ Name = 'TryHackX-Media-HTTPS'; DisplayName = 'TryHackX Media Server - HTTPS'; Port = 443; Remote = @('Any'); Profile = 'Any' }
        }
        'vps'    {
            $rules += @{ Name = 'TryHackX-Media-HTTPS-VPS'; DisplayName = 'TryHackX Media Server - HTTPS from the VPS only'; Port = 443; Remote = @($Access.VpsAddresses); Profile = 'Any' }
            if ($Access.AllowLan) { $rules += @{ Name = 'TryHackX-Media-HTTPS-LAN'; DisplayName = 'TryHackX Media Server - HTTPS from the home network'; Port = 443; Remote = @('LocalSubnet'); Profile = 'Private' } }
        }
    }
    return @($rules)
}

function Test-SetupLanRulePublic {
    <# Whether a home-network rule is planned while Windows calls the current network public: it would not apply. #>
    param([hashtable] $State)
    $lanRule = @(Get-SetupFirewallRules $State.Access | Where-Object { $_.Profile -eq 'Private' }).Count -gt 0
    return ($lanRule -and $State.Env.Lan -and [string] $State.Env.Lan.Category -eq 'Public')
}

function Step-Firewall {
    param([hashtable] $State)
    $group = $script:SetupNames.FirewallGroup
    if (-not $State.Env.Firewall.Available) {
        # Nothing can be added, and nothing filters: the server works, but it is open to every address that reaches this computer.
        if ($State.Access.Mode -eq 'local') { Write-SetupLog (T 'plan.firewall.none') 'ok'; return }
        $note = if ($State.Access.Mode -eq 'direct') { T 'log.firewall.off' } else { T 'log.firewall.offOpen' }
        Write-SetupLog $note 'warn'
        [void] $State.Results.Warnings.Add($note)
        return
    }
    # Always rebuilt from nothing, from what Windows says now: an earlier attempt may have made them.
    $existing = if ($script:SetupContext.DryRun) { @($State.Env.Firewall.Ours) } else { @(Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue) }
    if ($existing.Count -gt 0) {
        Invoke-SetupChange -What "Remove-NetFirewallRule -Group '$group'  ($($existing.Count))" -Do {
            Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction Stop
        } | Out-Null
    }
    foreach ($rule in @(Get-SetupFirewallRules $State.Access)) {
        $what = "New-NetFirewallRule -DisplayName '$($rule.DisplayName)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $($rule.Port) -RemoteAddress $(@($rule.Remote) -join ',') -Profile $($rule.Profile)"
        Invoke-SetupChange -What $what -Do {
            New-NetFirewallRule -Name $rule.Name -DisplayName $rule.DisplayName -Group $group -Direction Inbound -Action Allow `
                -Protocol TCP -LocalPort $rule.Port -RemoteAddress $rule.Remote -Profile $rule.Profile -ErrorAction Stop | Out-Null
        } | Out-Null
    }
    if (Test-SetupLanRulePublic $State) {
        Write-SetupLog (T 'log.firewall.publicNetwork') 'warn'
        [void] $State.Results.Warnings.Add((T 'log.firewall.publicNetwork'))
    }
    $previously = @(Get-SetupDisabledRules $State)
    $disabled = New-Object System.Collections.ArrayList
    $blocking = @($State.Env.Firewall.Blocking | Where-Object { $_ } | ForEach-Object { [string] $_.Name })
    foreach ($name in $previously) {
        # Rules an earlier, narrower mode switched off come back, but not one that keeps out the devices this mode is for.
        $stays = if ($blocking -contains $name) { $State.Access.Mode -ne 'local' } else { @('vps', 'lan') -contains $State.Access.Mode }
        if ($stays) { [void] $disabled.Add([string] $name); continue }
        Invoke-SetupChange -What "Enable-NetFirewallRule -Name '$name'" -Do { Enable-NetFirewallRule -Name $name -ErrorAction SilentlyContinue } | Out-Null
    }
    foreach ($rule in @(Get-SetupRulesInTheWay $State)) {
        Invoke-SetupChange -What "Disable-NetFirewallRule -Name '$($rule.Name)'   # $($rule.DisplayName), $($rule.Profile)" -Do {
            Disable-NetFirewallRule -Name $rule.Name -ErrorAction Stop
        } | Out-Null
        if (-not $disabled.Contains([string] $rule.Name)) { [void] $disabled.Add([string] $rule.Name) }
    }
    $State.Results.DisabledRules = @($disabled)
    if ($disabled.Count -gt 0 -or $previously.Count -gt 0) {
        Save-SetupRecord $State { param($record) $record.firewall = @{ group = $group; disabled_rules = @($disabled); disable_generic = [bool] $State.Options.DisableGenericRules } }
    }
}

function Get-SetupRulesInTheWay {
    <# Other people's rules a mode switches off, when the summary's boxes say so: those that let in everybody, and those that let in nobody. #>
    param([hashtable] $State)
    $mode = [string] $State.Access.Mode
    $firewall = $State.Env.Firewall
    $rules = @()
    if (@('vps', 'lan') -contains $mode -and $State.Options.DisableGenericRules) { $rules += @($firewall.Generic) }
    if ($mode -ne 'local' -and $State.Options.UnblockApache) { $rules += @($firewall.Blocking) }
    return @($rules | Where-Object { $_ -and $_.Enabled })
}

function Get-SetupDisabledRules {
    <# The rules this wizard switched off: in this window, in an earlier run, or in an installation that stopped half way. #>
    param([hashtable] $State)
    if ($State.Results.ContainsKey('DisabledRules')) { return @($State.Results.DisabledRules | Where-Object { $_ }) }
    $names = @()
    foreach ($record in @($State.SavedState, $State.Pending)) {
        if ($record -and $record.firewall) { $names += @($record.firewall.disabled_rules) }
    }
    return @($names | Where-Object { $_ } | Select-Object -Unique)
}

function Step-RemoveFirewall {
    param([hashtable] $State)
    $group = $script:SetupNames.FirewallGroup
    Invoke-SetupChange -What "Remove-NetFirewallRule -Group '$group'" -Do {
        Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    } | Out-Null
    $saved = $State.SavedState
    if ($saved -and $saved.firewall) {
        foreach ($name in @($saved.firewall.disabled_rules)) {
            if (-not $name) { continue }
            Invoke-SetupChange -What "Enable-NetFirewallRule -Name '$name'" -Do { Enable-NetFirewallRule -Name $name -ErrorAction SilentlyContinue } | Out-Null
        }
    }
    if ($saved) {
        foreach ($name in @($saved.services_autostart)) {
            if (-not $name) { continue }
            Invoke-SetupChange -What "Set-Service -Name $name -StartupType Manual" -Do { Set-Service -Name $name -StartupType Manual -ErrorAction SilentlyContinue } | Out-Null
        }
    }
}

function Test-SetupServiceUp {
    param([hashtable] $State)
    if ([bool] (Get-SetupHealth ([int] $State.ServicePort)).Running) { return $true }
    return ([string] (Get-SetupTaskInfo ([string] $State.Names.ServiceTask)).State -eq 'Running')
}

function Get-SetupScriptRoot {
    <# Where the scripts that stop and start the service come from. On the way back to an older version not from the tree that is being replaced. #>
    param([hashtable] $State)
    if ($State.Flow -eq 'back') { return $State.Env.Existing.Previous.Folder }
    return $State.SourceRoot
}

function Step-StopService {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    # The package's own script, here and at the start: the installed one may be older and take a service between two restarts for a stopped one.
    $script = Join-Path (Get-SetupScriptRoot $State) 'scripts\stop-stage-windows.ps1'
    if (-not (Test-Path -LiteralPath $paths.Config)) {
        Write-SetupLog (T 'log.service.nothingToStop') 'ok'
        return
    }
    if (-not $script:SetupContext.DryRun -and -not $State.Results.ServiceStopped) { $State.Results.ServiceStopped = (Test-SetupServiceUp $State) }
    if (@('update', 'back') -contains $State.Flow) { Set-SetupUpdateMarker $State @{ site_open = $false; service = 'stopped' } }
    Stop-SetupMaintenance $State
    Invoke-SetupCommand -File (Get-SetupPowerShell) -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 120 -Arguments @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-TaskName', [string] $State.Names.ServiceTask, '-ProjectRoot', $paths.Root
    ) | Out-Null
}

function Stop-SetupMaintenance {
    param([hashtable] $State)
    $name = [string] $State.Names.MaintenanceTask
    $root = $State.TargetRoot.TrimEnd('\')
    $task = Get-SetupTaskInfo $name
    if (-not $task.Exists -or $task.State -ne 'Running' -or [string] $task.Root -ine $root) { return }
    Invoke-SetupChange -What "Stop-ScheduledTask -TaskName '$name'" -Do {
        Stop-ScheduledTask -TaskName $name -ErrorAction Stop
        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        while ([DateTime]::UtcNow -lt $deadline -and (Get-SetupTaskInfo $name).State -eq 'Running') { Start-Sleep -Milliseconds 300 }
        $config = (Get-SetupPaths $State).Config
        foreach ($process in @(Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue)) {
            $line = [string] $process.CommandLine
            if ($line.IndexOf($config, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $line -match '\smaintenance\s') {
                Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }
    } | Out-Null
    $State.Results.MaintenanceStopped = $true
}

function Start-SetupMaintenance {
    <# Says whether it runs: Task Scheduler may accept a start and drop it at once, so "Running" has to last. #>
    param([hashtable] $State)
    $name = [string] $State.Names.MaintenanceTask
    $State.Results.MaintenanceStopped = $false
    return (Invoke-SetupChange -What "Start-ScheduledTask -TaskName '$name'" -Do {
        $before = (Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue).LastRunTime
        Start-ScheduledTask -TaskName $name -ErrorAction Stop
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        $running = 0
        while ([DateTime]::UtcNow -lt $deadline) {
            if ((Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue).LastRunTime -ne $before) { return $true }
            $running = if ((Get-SetupTaskInfo $name).State -eq 'Running') { $running + 1 } else { 0 }
            if ($running -ge 10) { return $true }
            Start-Sleep -Milliseconds 300
        }
        Write-SetupLog (T 'log.scan.notStarted' $name) 'warn'
        [void] $State.Results.Warnings.Add((T 'log.scan.notStarted' $name))
        return $false
    })
}

function Step-Tasks {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $powershell = Get-SetupPowerShell
    $common = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File')
    # Re-registering a running task leaves its process behind, holding the port.
    Step-StopService $State
    Invoke-SetupCommand -File $powershell -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 120 -Uninterruptible -Arguments ($common + @(
            (Join-Path $paths.Scripts 'register-stage-task-windows.ps1'), '-TaskName', [string] $State.Names.ServiceTask, '-Replace')) | Out-Null
    # An installation set up by hand keeps its periodic run as it was made.
    $manual = (-not ($State.SavedState -and $State.SavedState.access))
    $existing = $State.Env.Existing.MaintenanceTask
    if (@('repair', 'update', 'back') -contains $State.Flow -and $manual -and $existing -and $existing.Exists) {
        Write-SetupLog (T 'log.tasks.keptMaintenance' $State.Names.MaintenanceTask) 'ok'
        return
    }
    $maintenance = $common + @((Join-Path $paths.Scripts 'register-maintenance-task-windows.ps1'), '-TaskName', [string] $State.Names.MaintenanceTask, '-Replace')
    if ($State.Env.Wamp.Php.Exe) { $maintenance += @('-PhpPath', [string] $State.Env.Wamp.Php.Exe) }
    Invoke-SetupCommand -File $powershell -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 120 -Uninterruptible -Arguments $maintenance | Out-Null
}

function Step-RemoveTasks {
    param([hashtable] $State)
    Step-StopService $State
    $paths = Get-SetupPaths $State
    $powershell = Get-SetupPowerShell
    foreach ($pair in @(@('unregister-stage-task-windows.ps1', $State.Names.ServiceTask), @('unregister-maintenance-task-windows.ps1', $State.Names.MaintenanceTask))) {
        # The package's own scripts: the installation may be half copied, or gone.
        Invoke-SetupCommand -File $powershell -OemOutput -TimeoutSeconds 120 -Arguments @(
            '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $State.SourceRoot ('scripts\' + $pair[0])), '-TaskName', [string] $pair[1]
        ) | Out-Null
    }
}

function Step-Services {
    param([hashtable] $State)
    $names = @([string] $State.Env.Wamp.Apache.Service.Name)
    if ($State.Database -and $State.Database.Service) { $names += [string] $State.Database.Service }
    $changed = @()
    foreach ($name in @($names | Where-Object { $_ } | Select-Object -Unique)) {
        $info = Get-SetupServiceInfo $name
        if (-not $info.Exists) { continue }
        if ($info.StartMode -eq 'Auto') { Write-SetupLog (T 'log.services.already' $name) 'ok'; continue }
        Invoke-SetupChange -What "Set-Service -Name $name -StartupType Automatic" -Do { Set-Service -Name $name -StartupType Automatic -ErrorAction Stop } | Out-Null
        $changed += $name
    }
    $State.Results.ServicesAutoStart = @(@($State.Results.ServicesAutoStart) + $changed | Where-Object { $_ } | Select-Object -Unique)
    if ($changed.Count -gt 0) {
        $all = @(@($State.Results.ServicesAutoStart) + @(Get-SetupAutoStarted $State) | Select-Object -Unique)
        Save-SetupRecord $State { param($record) $record.services_autostart = $all }
    }
}

function Get-SetupAutoStarted {
    param([hashtable] $State)
    $names = @($State.Results.ServicesAutoStart)
    foreach ($record in @($State.SavedState, $State.Pending)) { if ($record) { $names += @($record.services_autostart) } }
    return @($names | Where-Object { $_ } | Select-Object -Unique)
}

function Start-SetupMediaService {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    # The supervisor waits while the marker says that the service is stopped.
    if (@('update', 'back') -contains $State.Flow -and (Test-Path -LiteralPath $paths.UpdateFile)) { Set-SetupUpdateMarker $State @{ service = 'running' } }
    Invoke-SetupCommand -File (Get-SetupPowerShell) -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 180 -Arguments @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path (Get-SetupScriptRoot $State) 'scripts\start-stage-windows.ps1'),
        '-TaskName', [string] $State.Names.ServiceTask, '-WaitSeconds', '60', '-ProjectRoot', $paths.Root
    ) | Out-Null
    $State.Results.ServiceStopped = $false
}

function Step-StartService {
    param([hashtable] $State)
    Start-SetupMediaService $State
    $scanFollows = ($State.Options.StartScan -and @('install', 'folders') -contains $State.Flow)
    if ($State.Results.MaintenanceStopped -and -not $scanFollows) { [void] (Start-SetupMaintenance $State) }
    if ($script:SetupContext.DryRun) { return }
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $health = @{ Ready = $false }
    while ([DateTime]::UtcNow -lt $deadline) {
        $health = Get-SetupHealth ([int] $State.ServicePort)
        if ($health.Ready) { break }
        Start-Sleep -Milliseconds 700
    }
    if ($health.Ready) { Write-SetupLog (T 'log.service.ready' $State.ServicePort) 'ok' }
    else {
        Write-SetupLog (T 'log.service.notReady' $State.ServicePort) 'warn'
        [void] $State.Results.Warnings.Add((T 'log.service.notReady' $State.ServicePort))
    }
}

function Step-FirstScan {
    param([hashtable] $State)
    # A run that is still going does not know the folders just changed, and the task never starts a second one beside it.
    Stop-SetupMaintenance $State
    $State.Results.ScanStarted = [bool] (Start-SetupMaintenance $State)
}

function Step-SaveState {
    <# Everything the wizard wrote or switched, so that a later run - or an uninstall - can find it. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $saved = if ($State.SavedState) { $State.SavedState } else { @{} }
    $access = $State.Access
    $results = $State.Results
    $made = Get-SetupMade $State
    $record = @{
        version = 1
        product_version = $(if ($State.Flow -eq 'back') { [string] $State.Env.Existing.Previous.Version } else { [string] $State.Version })
        installed_at = $(if ($saved.installed_at) { $saved.installed_at } else { (Get-Date).ToString('s') })
        updated_at = (Get-Date).ToString('s')
        root = $paths.Root
        wamp = [string] $State.Env.Wamp.InstallDir
        service_port = [int] $State.ServicePort
        tasks = @{ service = [string] $State.Names.ServiceTask; maintenance = [string] $State.Names.MaintenanceTask }
        alias_file = $(if ($results.AliasFile) { $results.AliasFile } else { $saved.alias_file })
        modules_enabled = @(@($saved.modules_enabled) + @($results.ModulesEnabled) | Where-Object { $_ } | Select-Object -Unique)
        access = @{
            mode = [string] $access.Mode; host_name = $access.HostName; vps_addresses = @($access.VpsAddresses | Where-Object { $_ })
            home_address = $access.HomeAddress; allow_lan = [bool] $access.AllowLan
            certificate_file = $access.CertificateFile; key_file = $access.KeyFile; self_signed = [bool] $access.SelfSigned
        }
        firewall = @{ group = $script:SetupNames.FirewallGroup; disabled_rules = @(Get-SetupDisabledRules $State); disable_generic = [bool] $State.Options.DisableGenericRules }
        services_autostart = @(Get-SetupAutoStarted $State)
        quiet = @(Get-SetupQuietRecord $State)
        hardened = ([bool] $results.Hardened -or [bool] $saved.hardened)
        parent_made = $(if ($results.ParentMade) { [string] $results.ParentMade } else { $saved.parent_made })
        database = $(if ($State.Database) { @{
                    engine = [string] $State.Database.Engine; host = [string] $State.Database.Host; port = [int] $State.Database.Port
                    name = [string] $State.Database.Name; user = [string] $State.Database.User
                    created_by_wizard = ($made.databases -contains $State.Database.Name -or ($saved.database -and [bool] $saved.database.created_by_wizard))
                    account_by_wizard = ($made.accounts -contains $State.Database.User -or ($saved.database -and [bool] $(if ($null -ne $saved.database.account_by_wizard) { $saved.database.account_by_wizard } else { $saved.database.created_by_wizard })))
                } } else { $saved.database })
        bundle_dir = $(if ($results.BundleDir) { $results.BundleDir } else { $saved.bundle_dir })
    }
    $json = ConvertTo-Json -InputObject $record -Depth 6
    Invoke-SetupChange -What (T 'log.state.write' $paths.StateFile) -Do { Write-SetupTextFile $paths.StateFile $json } | Out-Null
    if (Test-Path -LiteralPath $paths.PendingFile) {
        Invoke-SetupChange -What (T 'log.pending.remove' $paths.PendingFile) -Do { Remove-Item -LiteralPath $paths.PendingFile -Force } | Out-Null
    }
}

function Step-Verify {
    <# The last look: does the address answer, does the bridge answer, are the internal routes closed. #>
    param([hashtable] $State)
    if (@('update', 'back') -contains $State.Flow) { Clear-SetupUpdateMarker $State }
    if (@('update', 'repair') -contains $State.Flow) { Remove-SetupFormerLaunchers $State }
    if ($script:SetupContext.DryRun) { Write-SetupLog 'GET http://127.0.0.1/ ; GET http://127.0.0.1/media-next-api?action=auth_state ; GET http://127.0.0.1/media-transfer/health/ready (403)' 'dry'; return }
    $get = {
        param($url)
        try { $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 10; return @{ Status = [int] $response.StatusCode; Body = [string] $response.Content } }
        catch {
            $status = 0
            if ($_.Exception.Response) { $status = [int] $_.Exception.Response.StatusCode }
            return @{ Status = $status; Body = '' }
        }
    }
    $checks = @()
    $page = & $get 'http://127.0.0.1/'
    $checks += @{ Name = 'page'; Ok = ($page.Status -eq 200 -and $page.Body.Contains('media-app-base')); Detail = "http://127.0.0.1/ -> $($page.Status)" }
    $bridge = & $get 'http://127.0.0.1/media-next-api?action=auth_state'
    $checks += @{ Name = 'bridge'; Ok = ($bridge.Status -eq 200); Detail = "media-next-api -> $($bridge.Status)" }
    $internal = & $get 'http://127.0.0.1/media-transfer/health/ready'
    $checks += @{ Name = 'internal'; Ok = ($internal.Status -eq 403); Detail = "media-transfer/health/ready -> $($internal.Status) (403)" }
    foreach ($check in $checks) {
        if ($check.Ok) { Write-SetupLog (T ('log.verify.' + $check.Name)) 'ok' }
        else {
            $message = (T ('log.verify.' + $check.Name + '.failed') $check.Detail)
            # Answering anything but 403 means the internal routes are open to whoever reaches the site.
            $open = ($check.Name -eq 'internal' -and $internal.Status -gt 0)
            if ($open) { Write-SetupLog $message 'error'; [void] $State.Results.Errors.Add($message) }
            else { Write-SetupLog $message 'warn'; [void] $State.Results.Warnings.Add($message) }
        }
    }
    if ($State.Flow -eq 'back' -and @($checks | Where-Object { -not $_.Ok }).Count -eq 0) {
        $kept = $State.Env.Existing.Previous.Folder
        Invoke-SetupChange -What "Remove-Item '$kept'" -Do { Remove-Item -LiteralPath $kept -Recurse -Force } | Out-Null
    }
    if ($State.Flow -eq 'update' -and (Test-SetupPacksOpen $State)) {
        $message = T 'log.packs.open' $State.Env.Existing.Alias.File (Get-SetupPaths $State).Template
        Write-SetupLog $message 'warn'
        [void] $State.Results.Warnings.Add($message)
    }
    # The three newest copies stay, and only once the update works: until then the oldest one may be the only good one.
    if ($State.Flow -eq 'update' -and $State.Results.DatabaseBackup -and @($checks | Where-Object { -not $_.Ok }).Count -eq 0) {
        foreach ($old in @(Get-SetupDatabaseCopies $State | Where-Object { $_.Name -like "$($State.Database.Name)-*-before-*.sql" } | Select-Object -Skip 3)) {
            Invoke-SetupChange -What "Remove-Item '$($old.FullName)'" -Do { Remove-Item -LiteralPath $old.FullName -Force } | Out-Null
        }
    }
}
