<#
    The plan: the steps built from the answers. The summary shows it, the progress page runs it and a dry run describes it.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function New-SetupStep {
    param([string] $Id, [string] $Run, [string[]] $Details = @())
    return @{ Id = $Id; Title = (T ('step.' + $Id)); Run = $Run; Details = @($Details) }
}

function Get-SetupUninstall {
    <# What an uninstall takes: the database and its account only when this installation made them, and never the database without the configuration that opens it. #>
    param([hashtable] $State)
    $asked = $State.Uninstall
    # Without WampServer there is no client to ask for anything.
    $reachable = [bool] $State.Database.Client
    $saved = if ($State.SavedState) { $State.SavedState.database } else { $null }
    $user = [string] $State.Database.User
    $ours = [bool] ($saved -and $saved.created_by_wizard -and (-not $saved.name -or [string] $saved.name -ieq [string] $State.Database.Name))
    # A record from before the account had an entry of its own.
    $account = if ($saved -and $null -ne $saved.account_by_wizard) { [bool] $saved.account_by_wizard } else { $ours }
    if ($user -ieq 'root' -or $user -ieq [string] $State.Database.AdminUser -or ($saved -and $saved.user -and [string] $saved.user -ine $user)) { $account = $false }
    $drop = [bool] ($asked.DropDatabase -and $ours -and $reachable)
    return @{ DatabaseIsOurs = $ours; DatabaseReachable = $reachable; Database = $drop; Account = ($drop -and $account); Data = [bool] $asked.RemoveData; Config = [bool] ($asked.RemoveConfig -or $drop) }
}

function Get-SetupApacheSteps {
    <# The four Apache steps, with what each will touch. Shared by install, access change, repair and uninstall. #>
    param([hashtable] $State)
    $wamp = $State.Env.Wamp
    $apache = $wamp.Apache
    $access = $State.Access
    $steps = @()
    $missing = @(Get-SetupMissingModules $access.Mode $apache)
    if ($missing.Count -gt 0) {
        $steps += New-SetupStep 'apache-modules' 'Step-ApacheModules' @((T 'plan.apache.modules' $apache.Conf ($missing -join ', ')))
    }
    $details = @(
        (T 'plan.apache.alias' (Get-SetupAliasTarget $State)),
        (T 'plan.apache.vhosts' $apache.VhostsConf)
    )
    foreach ($alias in @($State.Env.Existing.Aliases)) {
        if ($alias -and ($alias.File -ine (Get-SetupAliasTarget $State))) { $details += (T 'plan.apache.otherAlias' $alias.File) }
    }
    if (@('vps', 'direct') -contains [string] $access.Mode) { foreach ($entry in @($apache.HttpsEntries | Where-Object { $_ })) { $details += (T 'plan.apache.httpsOff' $entry.File $entry.Host) } }
    else { foreach ($entry in @($apache.HttpsOff | Where-Object { $_ })) { $details += (T 'plan.apache.httpsBack' $entry.File $entry.Host) } }
    if (@('vps', 'direct') -contains [string] $access.Mode) { $details += (T 'plan.apache.quiet' $apache.Conf $wamp.Php.Ini) }
    $steps += New-SetupStep 'apache-config' 'Step-ApacheConfig' $details
    $steps += New-SetupStep 'apache-test' 'Step-ApacheTest' @((T 'plan.apache.test'))
    $steps += New-SetupStep 'apache-restart' 'Step-ApacheRestart' @((T 'plan.apache.restart' $apache.Service.Name))
    return $steps
}

function Get-SetupApacheRemoval {
    <# The Apache steps of an uninstall; none when WampServer itself is gone. #>
    param([hashtable] $State)
    $apache = $State.Env.Wamp.Apache
    if (-not $State.Env.Wamp.Found -or -not $apache -or -not $apache.Found) { return @() }
    $details = @((T 'plan.remove.alias' (Get-SetupAliasTarget $State)), (T 'plan.remove.vhosts' $apache.VhostsConf))
    foreach ($file in @(Get-SetupQuietRecord $State | ForEach-Object { $_.path } | Select-Object -Unique)) { $details += (T 'plan.remove.quiet' $file) }
    return @(
        (New-SetupStep 'remove-apache' 'Step-RemoveApache' $details),
        (New-SetupStep 'apache-test' 'Step-ApacheTest' @((T 'plan.apache.test'))),
        (New-SetupStep 'apache-restart' 'Step-ApacheRestart' @((T 'plan.apache.restart' $apache.Service.Name))))
}

function Get-SetupFirewallDetails {
    param([hashtable] $State)
    $details = @()
    foreach ($rule in @(Get-SetupFirewallRules $State.Access)) {
        if ($rule.Profile -eq 'Private') { $details += (T 'plan.firewall.rulePrivate' $rule.Port (@($rule.Remote) -join ', ')) }
        else { $details += (T 'plan.firewall.rule' $rule.Port (@($rule.Remote) -join ', ')) }
    }
    if ($details.Count -eq 0) { $details += (T 'plan.firewall.none') }
    if (Test-SetupLanRulePublic $State) { $details += (T 'log.firewall.publicNetwork') }
    if (-not $State.Env.Firewall.Available -and $State.Access.Mode -ne 'local') { $details = @((T 'req.firewall.off')) }
    $blocking = @($State.Env.Firewall.Blocking | Where-Object { $_ } | ForEach-Object { $_.Name })
    foreach ($rule in @(Get-SetupRulesInTheWay $State)) {
        $details += $(if ($blocking -contains $rule.Name) { T 'plan.firewall.unblock' $rule.DisplayName $rule.Profile } else { T 'plan.firewall.disable' $rule.DisplayName $rule.Profile })
    }
    return $details
}

function Get-SetupPlan {
    <# The steps for a flow: install, folders, access, admin, update, back, repair, uninstall or cleanup. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $access = $State.Access
    $steps = @()
    $https = ($access -and ($access.Mode -eq 'vps' -or ($access.Mode -eq 'direct')))
    $certificateDetails = @()
    if ($access -and $access.Mode -eq 'vps') {
        $haveOrigin = (Test-Path -LiteralPath $paths.OriginCert) -and (Test-Path -LiteralPath $paths.OriginKey)
        $adoptable = if (-not $haveOrigin -and -not $access.Regenerate) { Find-SetupAdoptableOrigin $State } else { $null }
        if ($adoptable) { $certificateDetails = @((T 'plan.cert.adopt' $adoptable.Certificate $paths.OriginCert)) }
        elseif ($haveOrigin -and -not $access.Regenerate) { $certificateDetails = @((T 'log.cert.kept' $paths.OriginCert)) }
        else {
            $certificateDetails = @((T 'plan.cert.origin' $paths.OriginCert))
            # A VPS in front pins the old certificate: a new one has to be installed there too.
            if ($State.Summary -and $State.Summary.proxy_trusted) { $certificateDetails += (T 'plan.cert.vpsUpdate') }
        }
    }
    elseif ($access -and $access.Mode -eq 'direct' -and $access.SelfSigned) { $certificateDetails = @((T 'plan.cert.self' $paths.SelfCert)) }
    elseif ($access -and $access.Mode -eq 'direct') { $certificateDetails = @((T 'plan.cert.own' $access.CertificateFile)) }
    # A clone of the repository: the interface is built first - before the service stops, in an update.
    $buildStep = $null
    $frontend = $State.Env.Frontend
    if ($frontend -and $frontend.NeedsBuild) {
        $frontendPacks = @($frontend.Packs)
        $buildStep = New-SetupStep 'frontend' 'Step-BuildFrontend' @(
            (T 'plan.frontend.build' (Join-Path $State.SourceRoot 'frontend') $frontend.Node.Version),
            $(if ($frontendPacks.Count -gt 0) { T 'plan.frontend.packs' ($frontendPacks -join ', ') } else { T 'plan.frontend.public' }))
    }
    $accessValues = if ($access) { Get-SetupAccessValues $access } else { $null }
    $configAccessDetail = if ($accessValues) {
        T 'plan.config.access' ($(if ($accessValues.BaseUrl) { $accessValues.BaseUrl } else { '/' })) ($(if ($accessValues.Trusted) { $accessValues.Trusted } else { '-' })) ($(if ($accessValues.RequireHttps) { 'true' } else { 'false' }))
    } else { '' }

    # Before the service starts: a program learns it when it starts.
    $longPaths = @(if ($State.Env.LongPaths -eq $false -and $State.Options.LongPaths) { New-SetupStep 'long-paths' 'Step-LongPaths' @((T 'plan.longPaths')) })

    switch ($State.Flow) {
        'install' {
            if ($buildStep) { $steps += $buildStep }
            if (-not $State.InPlace) {
                if ($State.Options.HardenFolder) { $steps += New-SetupStep 'harden' 'Step-HardenFolder' @((T 'plan.harden' $State.TargetRoot)) }
                $steps += New-SetupStep 'copy' 'Step-CopyFiles' @((T 'plan.copy' $State.SourceRoot $State.TargetRoot))
            }
            $steps += New-SetupStep 'python' 'Step-PythonEnvironment' @((T 'plan.python.venv' (Join-Path $paths.Root '.venv')), (T 'plan.python.config' $paths.Config))
            $steps += New-SetupStep 'config-access' 'Step-ConfigAccess' @($configAccessDetail)
            $steps += New-SetupStep 'db-create' 'Step-DatabaseCreate' (@((T 'plan.db.create' $State.Database.Name $State.Database.User $State.Database.Label)) + @(Get-SetupDatabaseFindings $State))
            $steps += New-SetupStep 'db-migrate' 'Step-DatabaseMigrate' @((T 'plan.db.migrate' $State.Database.AdminUser))
            $steps += New-SetupStep 'roots' 'Step-RegisterRoots' @(@($State.Roots) | ForEach-Object { T 'plan.roots.entry' $_.Path (T ('media.kind.' + $_.Kind)) $_.Id })
            $steps += New-SetupStep 'admin' 'Step-CreateAdmin' @((T 'plan.admin' $State.Admin.Username))
            if ($https) { $steps += New-SetupStep 'certificate' 'Step-Certificate' $certificateDetails }
            $steps += Get-SetupApacheSteps $State
            $steps += New-SetupStep 'firewall' 'Step-Firewall' (Get-SetupFirewallDetails $State)
            $steps += New-SetupStep 'tasks' 'Step-Tasks' @((T 'plan.tasks.service' $State.Names.ServiceTask), (T 'plan.tasks.maintenance' $State.Names.MaintenanceTask))
            if ($State.Options.AutoStartServices) { $steps += New-SetupStep 'services' 'Step-Services' @((T 'plan.services' $State.Env.Wamp.Apache.Service.Name $State.Database.Service)) }
            $steps += $longPaths
            $steps += New-SetupStep 'start' 'Step-StartService' @((T 'plan.start' $State.ServicePort))
            if ($access.Mode -eq 'vps') { $steps += New-SetupStep 'bundle' 'Step-VpsBundle' @((T 'plan.bundle' $paths.BundleDir)) }
            if ($State.Options.StartScan) { $steps += New-SetupStep 'scan' 'Step-FirstScan' @((T 'plan.scan')) }
            $steps += New-SetupStep 'state' 'Step-SaveState' @((T 'plan.state' $paths.StateFile))
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'folders' {
            $steps += New-SetupStep 'config-roots' 'Step-ConfigRoots' @(@($State.Roots) | ForEach-Object { T 'plan.roots.entry' $_.Path (T ('media.kind.' + $_.Kind)) $_.Id })
            $steps += New-SetupStep 'roots' 'Step-RegisterRoots' @((T 'plan.roots.sync'))
            $steps += New-SetupStep 'stop' 'Step-StopService' @((T 'plan.restartService'))
            $steps += $longPaths
            $steps += New-SetupStep 'start' 'Step-StartService' @((T 'plan.start' $State.ServicePort))
            if ($State.Options.StartScan) { $steps += New-SetupStep 'scan' 'Step-FirstScan' @((T 'plan.scan')) }
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'access' {
            $steps += New-SetupStep 'config-access' 'Step-ConfigAccess' @($configAccessDetail)
            if ($https) { $steps += New-SetupStep 'certificate' 'Step-Certificate' $certificateDetails }
            $steps += Get-SetupApacheSteps $State
            $steps += New-SetupStep 'firewall' 'Step-Firewall' (Get-SetupFirewallDetails $State)
            if ($access.Mode -eq 'vps') { $steps += New-SetupStep 'bundle' 'Step-VpsBundle' @((T 'plan.bundle' $paths.BundleDir)) }
            $steps += New-SetupStep 'state' 'Step-SaveState' @((T 'plan.state' $paths.StateFile))
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'admin' {
            $steps += New-SetupStep 'admin' 'Step-CreateAdmin' @((T 'plan.admin' $State.Admin.Username))
        }
        'update' {
            # A new version may bring new Apache files, tasks and migrations: all of it is laid out again, after a copy of the database.
            $wizardMade = [bool] ($State.SavedState -and $State.SavedState.access)
            $steps += New-SetupStep 'settings' 'Step-CheckSettings' @((T 'plan.settings' $paths.Config))
            if ($buildStep) { $steps += $buildStep }
            $steps += New-SetupStep 'packages' 'Step-DownloadPackages' @((T 'plan.packages'))
            $steps += New-SetupStep 'stop' 'Step-StopService' @((T 'plan.stop'), (T 'plan.stop.site'))
            if ($State.Options.BackupDatabase) {
                $steps += New-SetupStep 'db-backup' 'Step-DatabaseBackup' @((T 'plan.db.backup' $State.Database.Name (Join-Path $paths.Root 'backups\database')))
            }
            if (-not $State.InPlace -and $State.Options.KeepPrevious) { $steps += New-SetupStep 'previous' 'Step-KeepPrevious' @((T 'plan.previous' $State.Env.Existing.Version (Join-Path $paths.Root 'backups\previous'))) }
            if (-not $State.InPlace) { $steps += New-SetupStep 'copy' 'Step-CopyFiles' @((T 'plan.copy.update' $State.SourceRoot $State.TargetRoot), (T 'plan.copy.stale')) }
            $steps += New-SetupStep 'python' 'Step-PythonEnvironment' @((T 'plan.python.update'))
            $steps += New-SetupStep 'db-migrate' 'Step-DatabaseMigrate' @((T 'plan.db.migrate' $State.Database.AdminUser))
            if ($wizardMade -and $State.SavedState.database -and $State.SavedState.database.created_by_wizard -and ([string] $State.Database.Name).Contains('_')) {
                $steps += New-SetupStep 'db-rights' 'Step-DatabaseRights' @((T 'plan.db.rights' $State.Database.User $State.Database.Name))
            }
            if ($wizardMade) {
                # Only an installation the wizard set up: one made by hand keeps its Apache files.
                if ($https) { $steps += New-SetupStep 'certificate' 'Step-Certificate' $certificateDetails }
                $steps += Get-SetupApacheSteps $State
            }
            $steps += New-SetupStep 'tasks' 'Step-Tasks' @((T 'plan.tasks.service' $State.Names.ServiceTask), (T 'plan.tasks.maintenance' $State.Names.MaintenanceTask))
            $steps += $longPaths
            $steps += New-SetupStep 'start' 'Step-StartService' @((T 'plan.start' $State.ServicePort))
            if ($wizardMade) { $steps += New-SetupStep 'state' 'Step-SaveState' @((T 'plan.state' $paths.StateFile)) }
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'back' {
            $previous = $State.Env.Existing.Previous
            $steps += New-SetupStep 'stop' 'Step-StopService' @((T 'plan.stop'), (T 'plan.stop.site'))
            $steps += New-SetupStep 'restore' 'Step-RestorePrevious' @((T 'plan.back' $State.Env.Existing.Version $previous.Version), (T 'plan.back.stays'), $(if ($previous.DatabaseCopy) { T 'plan.back.copy' $previous.DatabaseCopy }))
            $steps += New-SetupStep 'tasks' 'Step-Tasks' @((T 'plan.tasks.service' $State.Names.ServiceTask), (T 'plan.tasks.maintenance' $State.Names.MaintenanceTask))
            $steps += New-SetupStep 'start' 'Step-StartService' @((T 'plan.start' $State.ServicePort))
            if ($State.SavedState -and $State.SavedState.access) { $steps += New-SetupStep 'state' 'Step-SaveState' @((T 'plan.state' $paths.StateFile)) }
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'repair' {
            $wizardMade = [bool] ($State.SavedState -and $State.SavedState.access)
            # What the installation set up and a move, a restore or an accident can take away.
            if ($wizardMade -and $State.SavedState.hardened) { $steps += New-SetupStep 'harden' 'Step-HardenFolder' @((T 'plan.harden' $State.TargetRoot)) }
            $steps += New-SetupStep 'secrets' 'Step-ProtectSecrets' @((T 'plan.secrets' (Join-Path $paths.Root 'config')))
            $steps += New-SetupStep 'settings' 'Step-CheckSettings' @((T 'plan.settings' $paths.Config))
            $steps += New-SetupStep 'packages' 'Step-DownloadPackages' @((T 'plan.packages'))
            $steps += New-SetupStep 'stop' 'Step-StopService' @((T 'plan.stop'))
            $steps += New-SetupStep 'python' 'Step-PythonEnvironment' @((T 'plan.python.update'))
            if ($wizardMade) {
                if ($https) { $steps += New-SetupStep 'certificate' 'Step-Certificate' $certificateDetails }
                $steps += Get-SetupApacheSteps $State
                $steps += New-SetupStep 'firewall' 'Step-Firewall' (Get-SetupFirewallDetails $State)
            }
            $steps += New-SetupStep 'tasks' 'Step-Tasks' @((T 'plan.tasks.service' $State.Names.ServiceTask), (T 'plan.tasks.maintenance' $State.Names.MaintenanceTask))
            if ($wizardMade -and @($State.SavedState.services_autostart | Where-Object { $_ }).Count -gt 0) {
                $steps += New-SetupStep 'services' 'Step-Services' @((T 'plan.services' $State.Env.Wamp.Apache.Service.Name $State.Database.Service))
            }
            $steps += $longPaths
            $steps += New-SetupStep 'start' 'Step-StartService' @((T 'plan.start' $State.ServicePort))
            # Only an installation the wizard made keeps a record; one set up by hand is not claimed.
            if ($State.SavedState -and $State.SavedState.access) { $steps += New-SetupStep 'state' 'Step-SaveState' @((T 'plan.state' $paths.StateFile)) }
            $steps += New-SetupStep 'verify' 'Step-Verify' @((T 'plan.verify'))
        }
        'cleanup' {
            if ($State.Env.Existing.Leftovers.Tasks) { $steps += New-SetupStep 'remove-tasks' 'Step-RemoveTasks' @((T 'plan.remove.tasks' $State.Names.ServiceTask $State.Names.MaintenanceTask)) }
            $steps += Get-SetupApacheRemoval $State
            $steps += New-SetupStep 'remove-firewall' 'Step-RemoveFirewall' @((T 'plan.remove.firewallGroup'), (T 'plan.cleanup.lost'))
            $steps += New-SetupStep 'remove-record' 'Step-RemoveRecord' @((T 'plan.remove.record'))
        }
        'uninstall' {
            $steps += New-SetupStep 'remove-tasks' 'Step-RemoveTasks' @((T 'plan.remove.tasks' $State.Names.ServiceTask $State.Names.MaintenanceTask))
            $steps += Get-SetupApacheRemoval $State
            $steps += New-SetupStep 'remove-firewall' 'Step-RemoveFirewall' @((T 'plan.remove.firewall'))
            $takes = Get-SetupUninstall $State
            if ($takes.Database) {
                $steps += New-SetupStep 'drop-database' 'Step-DropDatabase' @((T 'plan.remove.database' $State.Database.Name),
                    $(if ($takes.Account) { T 'plan.remove.account' $State.Database.User } else { T 'plan.remove.accountStays' $State.Database.User }))
            }
            $copies = @(Get-SetupDatabaseCopies $State).Count
            $takesCopies = ($copies -gt 0 -and $State.Uninstall.RemoveCopies)
            if ($takes.Data -or $takes.Config -or $takesCopies) {
                $steps += New-SetupStep 'remove-data' 'Step-RemoveData' @(
                    $(if ($takes.Data) { T 'plan.remove.data' $State.TargetRoot }),
                    $(if ($takes.Config) { T 'plan.remove.config' $State.TargetRoot }),
                    $(if ($takesCopies) { T 'plan.remove.copies' $copies (Join-Path $paths.Root 'backups\database') }))
            }
            $stays = @(
                if (-not $takes.Config) { T 'plan.remove.stays.config' }
                if (-not $takes.Data) { T 'plan.remove.stays.data' }
                if ($copies -gt 0 -and -not $takesCopies) { T 'plan.remove.stays.copies' $copies }
            )
            $steps += New-SetupStep 'remove-record' 'Step-RemoveRecord' @((T 'plan.remove.record'), $(if ($stays.Count -gt 0) { T 'plan.remove.stays' $State.TargetRoot ($stays -join ', ') }))
        }
    }
    return @($steps)
}

function Invoke-SetupPlan {
    <# Runs the steps in order, stops at the first that fails and returns @{ Ok; FailedStep; Error }. #>
    param([hashtable] $State, [array] $Plan)
    if (-not $State.Results) { $State.Results = @{} }
    $State.Results.Warnings = New-Object System.Collections.ArrayList
    $State.Results.Errors = New-Object System.Collections.ArrayList
    Clear-SetupUndo $State
    $index = 0
    foreach ($step in $Plan) {
        $index++
        if (Test-SetupCancelled) {
            Write-SetupLog (T 'error.cancelled') 'warn'
            return (Complete-SetupFailure $State @{ Ok = $false; FailedStep = $step.Id; Error = (T 'error.cancelled'); Cancelled = $true })
        }
        Send-SetupEvent @{ Type = 'step'; Id = $step.Id; Status = 'running'; Index = $index; Count = $Plan.Count }
        Write-SetupLog ("--- [{0}/{1}] {2}" -f $index, $Plan.Count, $step.Title)
        try {
            & $step.Run $State
            Send-SetupEvent @{ Type = 'step'; Id = $step.Id; Status = 'done'; Index = $index; Count = $Plan.Count }
        } catch {
            $message = Protect-SetupText ([string] $_.Exception.Message)
            Write-SetupLog $message 'error'
            Send-SetupEvent @{ Type = 'step'; Id = $step.Id; Status = 'failed'; Index = $index; Count = $Plan.Count }
            return (Complete-SetupFailure $State @{ Ok = $false; FailedStep = $step.Id; Error = $message })
        }
    }
    return @{ Ok = $true; FailedStep = $null; Error = $null }
}

function Complete-SetupFailure {
    <# After a plan that stopped: unfinished changes go back, and the service returns unless the program is only half replaced. #>
    param([hashtable] $State, [hashtable] $Result)
    # What follows is the way back: the request to stop has already been answered.
    $script:SetupContext.Cancel = $null
    Undo-SetupChanges $State
    if ($script:SetupContext.DryRun -or @('uninstall', 'cleanup') -contains $State.Flow) { return $Result }
    if ($State.Results.HalfDone -or ($State.Results.ServiceStopped -and $Result.FailedStep -eq 'start')) { $Result.ServiceStopped = $true }
    elseif ($State.Results.ServiceStopped) {
        Write-SetupLog (T 'log.service.back')
        try {
            Start-SetupMediaService $State
            if ($State.Results.MaintenanceStopped) { Start-SetupMaintenance $State }
        } catch {
            Write-SetupLog ([string] $_.Exception.Message) 'error'
            $Result.ServiceStopped = [bool] $State.Results.ServiceStopped
        }
    }
    if ($Result.ServiceStopped) { Write-SetupLog (T 'progress.serviceStopped') 'warn'; return $Result }
    if (@('update', 'back') -contains $State.Flow) {
        $marker = Read-SetupJsonFile (Get-SetupPaths $State).UpdateFile
        if ($marker -and $marker.copied) { Set-SetupUpdateMarker $State @{ site_open = $true } } else { Clear-SetupUpdateMarker $State }
    }
    return $Result
}
