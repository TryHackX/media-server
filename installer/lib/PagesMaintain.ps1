<#
    The pages for an installation that is already there.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function New-UiTile {
    <# A large clickable card: an icon, a title, one line of explanation. Tag carries the flow it starts. #>
    param([int] $Glyph, [string] $Title, [string] $Text, [int] $Width, [int] $Height, [string] $Flow, [bool] $Enabled = $true)
    if ($Enabled) {
        # A tile is a button: Tab reaches it, Enter or Space starts it, a screen reader names it.
        $tile = New-Object TryHackX.Setup.TileSurface
        $tile.Fill = Get-UiColor 'Window'
        $tile.RestStroke = Get-UiColor 'Border'
        $tile.Stroke = $tile.RestStroke
        $tile.FocusStroke = Get-UiColor 'Accent'
        $tile.Radius = S 8
        $tile.BackColor = Get-UiColor 'Window'
        $tile.Size = New-UiSize $Width $Height
        $tile.AccessibleName = $Title
        $tile.AccessibleDescription = $Text
    } else {
        $tile = New-UiCard -Width $Width -Height $Height -Fill 'Surface'
    }
    $fill = $tile.Fill
    $icon = New-Object System.Windows.Forms.Label
    $icon.Font = $script:Ui.Fonts.IconLarge
    $icon.ForeColor = if ($Enabled) { Get-UiColor 'Accent' } else { Get-UiColor 'Disabled' }
    $icon.BackColor = $fill
    $icon.Text = Get-UiGlyph $Glyph
    $icon.AutoSize = $true
    $icon.Location = New-UiPoint (S 14) (S 14)
    $tile.Controls.Add($icon)
    $titleLabel = New-UiLabel -Text $Title -Width ($Width - (S 62)) -Font 'Strong' -Color $(if ($Enabled) { 'Text' } else { 'Muted' }) -BackColor $fill
    $titleLabel.Location = New-UiPoint (S 50) (S 11)
    $tile.Controls.Add($titleLabel)
    $body = New-UiLabel -Text $Text -Width ($Width - (S 62)) -Font 'Small' -Color 'Muted' -BackColor $fill
    $body.Location = New-UiPoint (S 50) ($titleLabel.Bottom + (S 1))
    $tile.Controls.Add($body)
    if ($Enabled) {
        foreach ($control in @($tile, $icon, $titleLabel, $body)) {
            $control.Tag = $Flow
            $control.Cursor = [System.Windows.Forms.Cursors]::Hand
            $control.Add_Click({ Start-MaintainFlow ([string] $this.Tag) })
        }
        foreach ($control in @($icon, $titleLabel, $body)) {
            $control.Add_MouseLeave({ $this.Parent.ChildMouseLeft() })
        }
    } else {
        $tile.AccessibleName = $Title
        $tile.AccessibleDescription = $Text
    }
    return $tile
}

function Test-SetupRemoved {
    param([hashtable] $State)
    return [bool] ($State.Env.Existing.State -and $State.Env.Existing.State.uninstalled)
}

function Get-MaintainCertificateRow {
    param([string] $Path)
    $title = T 'status.certificate'
    try { $until = (New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $Path).NotAfter }
    catch { return @{ Status = 'error'; Title = $title; Detail = (T 'status.certificate.unreadable' $Path) } }
    $day = $until.ToString('yyyy-MM-dd')
    if ($until -lt (Get-Date)) { return @{ Status = 'error'; Title = $title; Detail = (T 'status.certificate.expired' $day) } }
    if ($until -lt (Get-Date).AddDays(20)) { return @{ Status = 'warn'; Title = $title; Detail = (T 'status.certificate.soon' $day) } }
    return @{ Status = 'ok'; Title = $title; Detail = (T 'status.certificate.ok' $day) }
}

function Get-MaintainStatusRows {
    <# The status page as data: @{ Status; Title; Detail }. #>
    param([hashtable] $State)
    $existing = $State.Env.Existing
    $rows = @()
    $package = [string] $State.Version
    if (-not $State.Env.Wamp.Found) { $rows += @{ Status = 'error'; Title = (T 'status.wamp'); Detail = (T 'status.wamp.missing') } }
    # Uninstalled with its configuration kept: that nothing runs is no news.
    if (Test-SetupRemoved $State) {
        $rows += @{ Status = 'info'; Title = (T 'status.removed'); Detail = (T 'status.removed.text' ([string] $existing.State.uninstalled).Substring(0, 10)) }
        $rows += @{ Status = 'ok'; Title = (T 'status.access'); Detail = (Get-SetupAccessLabel $State.Access.Mode) }
        return @($rows)
    }
    if ($existing.Update) {
        $from = if ($existing.Update.from) { [string] $existing.Update.from } else { '?' }
        $to = if ($existing.Update.to) { [string] $existing.Update.to } else { $package }
        $rows += @{ Status = 'error'; Title = (T 'status.update'); Detail = (T 'status.update.unfinished' $from $to) }
    }
    $health = $existing.Health
    if ($health.Ready) { $rows += @{ Status = 'ok'; Title = (T 'status.service'); Detail = (T 'status.service.ready' $existing.Port) } }
    elseif ($health.Running) { $rows += @{ Status = 'warn'; Title = (T 'status.service'); Detail = (T 'status.service.notReady' $existing.Port) } }
    else { $rows += @{ Status = 'error'; Title = (T 'status.service'); Detail = (T 'status.service.down' $existing.Port) } }

    $tasks = @($existing.ServiceTask, $existing.MaintenanceTask)
    $missing = @($tasks | Where-Object { -not $_.Exists })
    $elsewhere = @($tasks | Where-Object { $_.Exists -and $_.Root -and ([System.IO.Path]::GetFullPath($_.Root).TrimEnd('\') -ine $existing.Root) })
    $foreign = @($tasks | Where-Object { $_.Exists -and -not $_.UsesScript })
    if ($missing.Count -gt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.tasks'); Detail = (T 'status.tasks.missing' (@($missing | ForEach-Object { $_.Name }) -join ', ')) } }
    elseif ($elsewhere.Count -gt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.tasks'); Detail = (T 'status.tasks.elsewhere' $elsewhere[0].Root) } }
    elseif ($foreign.Count -gt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.tasks'); Detail = (T 'status.tasks.foreign' $foreign[0].Name) } }
    else { $rows += @{ Status = 'ok'; Title = (T 'status.tasks'); Detail = (T 'status.tasks.ok' (T ('task.' + $existing.ServiceTask.State)) (T ('task.' + $existing.MaintenanceTask.State))) } }

    $apache = $State.Env.Wamp.Apache
    if (-not $State.Env.Wamp.Found) { }
    elseif (-not $existing.Alias) { $rows += @{ Status = 'error'; Title = (T 'status.apache'); Detail = (T 'status.apache.noAlias') } }
    elseif (-not $apache.Service.Running) { $rows += @{ Status = 'error'; Title = (T 'status.apache'); Detail = (T 'status.apache.stopped' $apache.Service.Name) } }
    elseif ($existing.Alias.Managed) { $rows += @{ Status = 'ok'; Title = (T 'status.apache'); Detail = (T 'status.apache.managed' ([System.IO.Path]::GetFileName($existing.Alias.File)) $apache.Version) } }
    else { $rows += @{ Status = 'info'; Title = (T 'status.apache'); Detail = (T 'status.apache.manual' ([System.IO.Path]::GetFileName($existing.Alias.File)) $apache.Version) } }

    $access = $State.Access
    $where = Get-SetupAccessLabel $access.Mode
    # The name stays in the record for the day the mode changes back.
    if ($access.HostName -and @('vps', 'direct') -contains [string] $access.Mode) { $where += "  -  https://$($access.HostName)/" }
    if ($access.Inferred) { $where += '  ' + (T 'status.access.inferred') }
    $rows += @{ Status = 'ok'; Title = (T 'status.access'); Detail = $where }

    # A rule for everybody breaks the promise of these modes silently.
    $generic = @($State.Env.Firewall.Generic | Where-Object { $_ -and $_.Enabled })
    if (@('vps', 'lan') -contains [string] $access.Mode -and $generic.Count -gt 0) {
        $names = (@($generic | ForEach-Object { '{0} ({1})' -f $_.DisplayName, $_.Profile } | Select-Object -Unique) -join ', ')
        $rows += @{ Status = 'warn'; Title = (T 'status.firewall'); Detail = (T 'status.firewall.generic' $names) }
    }

    $blocking = @($State.Env.Firewall.Blocking | Where-Object { $_ -and $_.Enabled })
    if ($access.Mode -ne 'local') {
        if (-not $State.Env.Firewall.Available) { $rows += @{ Status = 'warn'; Title = (T 'status.firewall'); Detail = (T 'req.firewall.off') } }
        elseif ($blocking.Count -gt 0) { $rows += @{ Status = 'error'; Title = (T 'status.firewall'); Detail = (T 'status.firewall.blocking' (@($blocking | ForEach-Object { $_.DisplayName } | Select-Object -Unique) -join ', ')) } }
    }
    if ($access.Mode -eq 'direct' -and $access.CertificateFile) { $rows += Get-MaintainCertificateRow ([string] $access.CertificateFile) }

    # The private configuration readable by every account on the machine.
    $open = @($existing.OpenSecrets | Where-Object { $_ })
    if ($open.Count -gt 0) {
        $shown = (@($open | Select-Object -First 2 | ForEach-Object { [System.IO.Path]::GetFileName($_) }) -join ', ') + $(if ($open.Count -gt 2) { ', ...' } else { '' })
        $rows += @{ Status = 'warn'; Title = (T 'status.privacy'); Detail = (T 'status.privacy.open' $shown) }
    }

    # A .venv whose Python is gone: everything but update and repair needs it.
    if ($existing.HasVenv -and -not $existing.VenvWorks) { $rows += @{ Status = 'error'; Title = (T 'status.python'); Detail = (T 'status.python.broken') } }
    elseif (-not $existing.HasVenv) { $rows += @{ Status = 'error'; Title = (T 'status.python'); Detail = (T 'status.python.missing') } }

    $details = $existing.Details
    if ($details -and $details.Schema) {
        $pending = @($details.Schema.pending | Where-Object { $_ }).Count
        if ($pending -gt 0) { $rows += @{ Status = 'error'; Title = (T 'status.schema'); Detail = (T 'status.schema.pending' $pending) } }
        else { $rows += @{ Status = 'ok'; Title = (T 'status.schema'); Detail = (T 'status.schema.ok' $details.Schema.applied) } }
    } elseif ($details -and $details.SchemaError) { $rows += @{ Status = 'warn'; Title = (T 'status.schema'); Detail = (T 'status.schema.unknown' $details.SchemaError) } }

    if ($existing.SameTree) { $rows += @{ Status = 'ok'; Title = (T 'status.version'); Detail = (T 'status.version.same' $existing.Version $existing.Root) } }
    elseif ((Compare-SetupVersion $package $existing.Version) -gt 0) { $rows += @{ Status = 'info'; Title = (T 'status.version'); Detail = (T 'status.version.newer' $existing.Version $package) } }
    elseif ((Compare-SetupVersion $package $existing.Version) -lt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.version'); Detail = (T 'status.version.older' $existing.Version $package) } }
    else { $rows += @{ Status = 'ok'; Title = (T 'status.version'); Detail = (T 'status.version.other' $existing.Version $existing.Root $package) } }

    $roots = @($State.Roots)
    # A preview has no disks to look at: its sample says which folder is "gone".
    $gone = @($roots | Where-Object { if ($State.Preview) { [bool] $_.Gone } else { -not (Test-Path -LiteralPath $_.Path -PathType Container) } })
    $unknown = @($roots | Where-Object { -not $_.Known })
    $listed = (@($roots | Select-Object -First 3 | ForEach-Object { $_.Path }) -join ', ') + $(if ($roots.Count -gt 3) { ', ...' } else { '' })
    if ($State.SummaryError) { $rows += @{ Status = 'error'; Title = (T 'status.folders'); Detail = (T 'status.folders.unreadable' $State.SummaryError) } }
    elseif ($gone.Count -gt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.folders'); Detail = (T 'status.folders.gone' $gone[0].Path) } }
    elseif ($unknown.Count -gt 0) { $rows += @{ Status = 'warn'; Title = (T 'status.folders'); Detail = (T 'status.folders.unknown' $roots.Count $listed) } }
    else { $rows += @{ Status = 'ok'; Title = (T 'status.folders'); Detail = (T 'status.folders.ok' $roots.Count $listed) } }
    return @($rows)
}

function Build-PageStatus {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $Page.HideNext = $true; $Page.HideBack = $true; $Page.ConfirmClose = $false
    $Page.CancelText = T 'button.close'
    $y = 0
    # The reminder goes beside the Close button: the page itself needs all its height.
    if ($script:SetupContext.DryRun) { Set-SetupMessage (T 'status.dryRun') 'info' }
    $removed = Test-SetupRemoved $State
    if ($removed) { $script:Ui.Title.Text = T 'status.removed.title'; $script:Ui.Subtitle.Text = '' }
    $statusRows = @(Get-MaintainStatusRows $State)
    # More status than room: the page scrolls, and everything is laid out narrower by the bar's width from the start.
    $headingProbe = New-UiLabel -Text (T 'status.actions') -Width $width -Font 'Heading'
    $needed = (S 10) + $headingProbe.Height + (S 8) + 2 * (S 76) + (S 10)
    $headingProbe.Dispose()
    foreach ($row in $statusRows) {
        $probe = New-UiLabel -Text ([string] $row.Detail) -Width ($width - (S 168)) -Font 'Small'
        $needed += [Math]::Max((S 30), $probe.Height + (S 10))
        $probe.Dispose()
    }
    if ($needed -gt $Content.ClientSize.Height) {
        $Content.AutoScroll = $true
        $width -= [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth
    }
    foreach ($row in $statusRows) {
        $detailLeft = S 168
        $detail = New-UiLabel -Text ([string] $row.Detail) -Width ($width - $detailLeft) -Font 'Small' -Color $(if ($row.Status -eq 'error') { 'Danger' } else { 'Muted' })
        $height = [Math]::Max((S 30), $detail.Height + (S 10))
        $glyph = New-UiStatus (ConvertTo-UiStatusKind $row.Status) 18
        $glyph.Location = New-UiPoint 0 ($y + [int] (($height - $glyph.Height) / 2))
        $Content.Controls.Add($glyph)
        $title = New-UiLabel -Text ([string] $row.Title) -Width ($detailLeft - (S 32)) -Font 'Strong'
        $title.Location = New-UiPoint (S 28) ($y + [int] (($height - $title.Height) / 2))
        $Content.Controls.Add($title)
        $detail.Location = New-UiPoint $detailLeft ($y + [int] (($height - $detail.Height) / 2))
        $Content.Controls.Add($detail)
        $y += $height
    }
    $y += S 10
    $heading = New-UiLabel -Text (T 'status.actions') -Width $width -Font 'Heading'
    $heading.Location = New-UiPoint 0 $y
    $Content.Controls.Add($heading)
    $previous = $State.Env.Existing.Previous
    if ($previous -and $State.Env.Wamp.Found -and -not $removed -and $previous.Version -ne $State.Env.Existing.Version) {
        $back = New-UiButton -Text (T 'status.back' $previous.Version) -Kind 'Secondary' -Glyph 0xE7A7 -Height 28
        $back.Location = New-UiPoint ($width - $back.Width) ($y - (S 5))
        $back.Add_Click({ Start-MaintainFlow 'back' })
        $Content.Controls.Add($back)
    }
    $y += $heading.Height + (S 8)

    # Folders, access and a new administrator all run the installation's own Python.
    $wamp = [bool] $State.Env.Wamp.Found
    $ready = ($wamp -and -not $removed -and [bool] $State.Env.Existing.VenvWorks)
    $older = ((Compare-SetupVersion ([string] $State.Version) ([string] $State.Env.Existing.Version)) -lt 0)
    $updateText = if ($older) { T 'tile.update.older' $State.Version } elseif ($State.Env.Existing.SameTree) { T 'tile.update.same' } else { T 'tile.update.other' $State.Version }
    $tiles = @(
        @(0xED25, (T 'tile.folders'), (T 'tile.folders.text'), 'folders', $ready),
        @(0xE774, (T 'tile.access'), (T 'tile.access.text'), 'access', $ready),
        @(0xE8FA, (T 'tile.admin'), (T 'tile.admin.text'), 'admin', $ready),
        @(0xE895, (T 'tile.update'), $updateText, 'update', ($wamp -and -not $older -and -not $removed)),
        @(0xE90F, (T 'tile.repair'), $(if ($removed) { T 'tile.repair.back' } else { T 'tile.repair.text' }), 'repair', $wamp),
        @(0xE74D, (T 'tile.uninstall'), (T 'tile.uninstall.text'), 'uninstall', $true)
    )
    $gap = S 10
    # Rounded down: [int] rounds to the nearest, and one pixel too many makes a horizontal bar.
    $tileWidth = [int] [Math]::Floor(($width - 2 * $gap) / 3)
    # Tiles shrink, but never below two lines of text.
    $tileHeight = [int] [Math]::Max((S 76), [Math]::Min((S 92), [Math]::Floor(($Content.ClientSize.Height - $y - $gap) / 2)))
    if ($y + 2 * $tileHeight + $gap -gt $Content.ClientSize.Height) { $Content.AutoScroll = $true }
    for ($i = 0; $i -lt $tiles.Count; $i++) {
        $entry = $tiles[$i]
        $tile = New-UiTile -Glyph $entry[0] -Title $entry[1] -Text $entry[2] -Width $tileWidth -Height $tileHeight -Flow $entry[3] -Enabled $entry[4]
        $tile.Location = New-UiPoint (($i % 3) * ($tileWidth + $gap)) ($y + [int] [Math]::Floor($i / 3) * ($tileHeight + $gap))
        $Content.Controls.Add($tile)
    }
}

function Start-MaintainFlow {
    param([string] $Flow)
    if ($script:Ui.Preview -or $script:Ui.Job) { return }
    $state = $script:Ui.State
    if (-not $state.Env.Python.Ok -and -not $state.Env.Existing.VenvWorks) { Set-SetupMessage (T 'error.noPython'); return }
    $state.BeforeAction = @{ InPlace = $state.InPlace; Roots = @($state.Roots); Access = $state.Access.Clone(); Options = $state.Options.Clone(); Uninstall = $state.Uninstall.Clone() }
    $state.PlanStarted = $false
    $state.Flow = $Flow
    $state.Results = @{}
    $state.PlanResult = $null
    $state.BackupDir = $null
    Clear-SetupUndo $state
    if ($Flow -eq 'admin') { $state.Admin = @{ Username = ''; Email = ''; Password = '' } }
    if ($Flow -eq 'update') { $state.InPlace = [bool] $state.Env.Existing.SameTree }
    if (@('repair', 'uninstall', 'back') -contains $Flow) { $state.InPlace = $true }
    Set-SetupFlow (Get-SetupFlowPages $Flow)
}

function Exit-MaintainFlow {
    <# Back to the status page from an action that was not carried out: what its pages wrote into the state goes back. #>
    $state = $script:Ui.State
    # Something was run and stopped: the page needs a new look at the machine.
    if ($state.PlanStarted) { Complete-MaintainFlow $state $null; return }
    foreach ($key in @($state.BeforeAction.Keys)) { $state[$key] = $state.BeforeAction[$key] }
    $state.Flow = 'status'
    Set-SetupFlow (Get-SetupFlowPages 'status')
}

function Complete-MaintainFlow {
    <# Back to the status page, with a fresh look at the machine. #>
    param($State, $Page)
    if ($State.Flow -eq 'cleanup') { $State.TargetRoot = Get-SetupDefaultRoot; $State.BackupDir = $null; $State.Results = @{} }
    $State.Flow = 'status'
    $State.Database.Tested = $false
    $State.Database.Test = $null
    Set-SetupFlow (Get-SetupFlowPages 'boot')
}

# -- update / migrations -----------------------------------------------------------------------

function Add-PageAdminCredentials {
    <# The administrator's name and password with a "Test connection" button: shared by update and uninstall. #>
    param($State, $Page, [hashtable] $Stack)
    $half = [int] (($Stack.Width - (S 16)) / 2)
    $database = $State.Database
    [void] (Add-UiStack $Stack (New-UiLabel -Text (T 'update.server' $database.Label $database.Port $database.Name) -Width $Stack.Width -Font 'Small' -Color 'Muted') -Gap 8)
    $left = New-UiStack $Stack.Parent $Stack.X $Stack.Y $half
    $right = New-UiStack $Stack.Parent ($Stack.X + $half + (S 16)) $Stack.Y $half
    $adminUser = Add-UiField $left (T 'database.adminUser') (New-UiTextBox -Text $database.AdminUser -Width $half) -Gap 8
    $adminPassword = Add-UiField $right (T 'database.adminPassword') (New-UiTextBox -Text $database.AdminPassword -Width $half -Password) -Gap 8
    foreach ($box in @($adminUser, $adminPassword)) { $box.Add_TextChanged({ Reset-PageDatabaseTest }) }
    $Stack.Y = $left.Y
    $test = New-UiButton -Text (T 'database.test') -Kind 'Secondary' -Glyph 0xE945 -Height 32
    $test.Add_Click({ Start-PageDatabaseTest $false })
    [void] (Add-UiStack $Stack $test -Gap 10)
    $result = New-Object System.Windows.Forms.Panel
    $result.BackColor = Get-UiColor 'Window'
    $result.Size = New-UiSize $Stack.Width (S 10)
    [void] (Add-UiStack $Stack $result -Gap 0)
    $Page.Controls.AdminUser = $adminUser
    $Page.Controls.AdminPassword = $adminPassword
    $Page.Controls.Result = $result
    $Page.Servers = @()
}

function Build-PageUpdate {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $existing = $State.Env.Existing
    $package = [string] $State.Version
    $text = if ($existing.SameTree) { T 'update.same' $existing.Version } else { T 'update.other' $existing.Version $existing.Root $package $State.SourceRoot }
    [void] (Add-UiStack $stack (New-UiNotice -Text $text -Kind 'info' -Width $width) -Gap 10)
    if ($State.SavedState -and $State.SavedState.access) {
        [void] (Add-UiStack $stack (New-UiLabel -Text (T 'update.refresh') -Width $width -Font 'Small' -Color 'Muted') -Gap 10)
    }
    # Above the sign-in fields: the box under the test button grows with its result.
    $Page.Controls.Backup = Add-UiStack $stack (New-UiCheck -Text (T 'update.backup') -Checked ([bool] $State.Options.BackupDatabase) -Width $width) -Gap 10
    [void] (Add-UiStack $stack (New-UiLabel -Text (T 'update.why') -Width $width) -Gap 10)
    Add-PageAdminCredentials $State $Page $stack
    $Page.Validate = 'Test-PageDatabase'
    $Page.Leave = 'Leave-PageUpdate'
    Show-PageDatabaseResult
}

function Leave-PageUpdate {
    param($State, $Page)
    if ($Page.Controls.Backup) { $State.Options.BackupDatabase = [bool] $Page.Controls.Backup.Checked }
    return (Leave-PageDatabase $State $Page)
}

# -- uninstall ---------------------------------------------------------------------------------

function Build-PageUninstall {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $uninstall = $State.Uninstall
    [void] (Add-UiStack $stack (New-UiNotice -Text (T 'uninstall.always') -Kind 'info' -Width $width) -Gap 12)
    $data = Add-UiStack $stack (New-UiCheck -Text (T 'uninstall.data' $State.TargetRoot) -Checked ([bool] $uninstall.RemoveData) -Width $width) -Gap 4
    $config = Add-UiStack $stack (New-UiCheck -Text (T 'uninstall.config') -Checked ([bool] $uninstall.RemoveConfig) -Width ($width - (S 24))) -Gap 8 -Indent (S 24)
    $copies = @(Get-SetupDatabaseCopies $State)
    $removeCopies = $null
    if ($copies.Count -gt 0) {
        $megabytes = [Math]::Ceiling(($copies | Measure-Object -Property Length -Sum).Sum / 1MB)
        $removeCopies = Add-UiStack $stack (New-UiCheck -Text (T 'uninstall.copies' $copies.Count $megabytes) -Checked ([bool] $uninstall.RemoveCopies) -Width $width) -Gap 8
    }
    # A database this wizard did not create may serve something else too: it stays.
    $takes = Get-SetupUninstall $State
    $possible = ($takes.DatabaseIsOurs -and $takes.DatabaseReachable)
    $drop = Add-UiStack $stack (New-UiCheck -Text (T 'uninstall.database' $State.Database.Name) -Checked ([bool] $uninstall.DropDatabase -and $possible) -Width $width) -Gap 4
    $drop.Enabled = $possible
    $about = if ($possible) { T 'uninstall.database.config' } elseif ($takes.DatabaseIsOurs) { T 'uninstall.database.noServer' } else { T 'uninstall.database.notOurs' $State.Database.Name }
    [void] (Add-UiStack $stack (New-UiLabel -Text $about -Width ($width - (S 24)) -Font 'Small' -Color 'Muted') -Gap 10 -Indent (S 24))
    $panel = New-Object System.Windows.Forms.Panel
    $panel.BackColor = Get-UiColor 'Window'
    $panel.Location = New-UiPoint (S 24) $stack.Y
    $panel.Size = New-UiSize ($width - (S 24)) ($Content.ClientSize.Height - $stack.Y)
    # What the database answers may take a few lines.
    $panel.AutoScroll = $true
    $Content.Controls.Add($panel)
    $Page.Controls = @{ Data = $data; Config = $config; Copies = $removeCopies; Drop = $drop; Panel = $panel }
    $Page.RemoveConfig = [bool] $uninstall.RemoveConfig
    $inner = New-UiStack $panel 0 0 $panel.Width
    $confirm = Add-UiField $inner (T 'uninstall.confirm' $State.Database.Name) (New-UiTextBox -Text ([string] $uninstall.ConfirmText) -Width ([int] ($panel.Width / 2))) -Gap 10
    $Page.Controls.Confirm = $confirm
    Add-PageAdminCredentials $State $Page $inner
    $data.Add_CheckedChanged({ Update-PageUninstall })
    $drop.Add_CheckedChanged({ Update-PageUninstall })
    $Page.Validate = 'Test-PageUninstall'
    $Page.Leave = 'Leave-PageUninstall'
    Update-PageUninstall
    Show-PageDatabaseResult
}

function Update-PageUninstall {
    $page = $script:Ui.Page
    $controls = $page.Controls
    # What was chosen by hand comes back when the database is left alone after all.
    if ($controls.Config.Enabled) { $page.RemoveConfig = [bool] $controls.Config.Checked }
    $controls.Config.Enabled = ([bool] $controls.Data.Checked -and -not $controls.Drop.Checked)
    $controls.Config.Checked = ([bool] $controls.Drop.Checked -or ([bool] $controls.Data.Checked -and [bool] $page.RemoveConfig))
    $controls.Panel.Visible = [bool] $controls.Drop.Checked
}

function Test-PageUninstall {
    param($State, $Page)
    $controls = $Page.Controls
    if (-not $controls.Drop.Checked) { return @() }
    if ($controls.Confirm.Text -cne [string] $State.Database.Name) { return @((T 'uninstall.error.confirm')) }
    if (-not $controls.AdminUser.Text.Trim()) { return @((T 'database.error.admin')) }
    return @()
}

function Leave-PageUninstall {
    param($State, $Page)
    $controls = $Page.Controls
    $State.Uninstall = @{
        RemoveData = [bool] $controls.Data.Checked; RemoveConfig = [bool] $controls.Config.Checked
        RemoveCopies = [bool] ($controls.Copies -and $controls.Copies.Checked)
        DropDatabase = [bool] $controls.Drop.Checked; ConfirmText = [string] $controls.Confirm.Text
    }
    if (-not $State.Uninstall.DropDatabase) { return $true }
    Read-PageDatabase
    if (-not $State.Database.Tested) {
        Start-PageDatabaseTest $true
        return $false
    }
    return $true
}
