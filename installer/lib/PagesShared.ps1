<#
    The pages an installation shares with the changes of one: the database, the folders, the access and the administrator.
    Each page fills the content panel from the state and nothing else, so -Preview draws it too. What it remembers lives in $Page,
    what it decides goes into $State on Next.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Build-PageDatabase {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $database = $State.Database
    $servers = @($State.Env.Wamp.Databases | Where-Object { $_.Supported -and $_.Client })
    $labels = @($servers | ForEach-Object { '{0}  -  {1} {2}{3}' -f $_.Label, (T 'database.port'), $_.Port, $(if ($_.Service.Running) { '' } else { '  (' + (T 'req.stopped') + ')' }) })
    $selected = 0
    for ($i = 0; $i -lt $servers.Count; $i++) { if ($servers[$i].Engine -eq $database.Engine) { $selected = $i } }
    $half = [int] (($width - (S 16)) / 2)
    $server = New-UiCombo -Items $labels -Selected $selected -Width $width
    [void] (Add-UiField $stack (T 'database.server') $server)
    $server.Add_SelectedIndexChanged({ Reset-PageDatabaseTest })

    # Two columns: the administrator on the left, what will be created on the right.
    $left = New-UiStack $Content 0 $stack.Y $half
    $right = New-UiStack $Content ($half + (S 16)) $stack.Y $half
    $adminUser = Add-UiField $left (T 'database.adminUser') (New-UiTextBox -Text $database.AdminUser -Width $half)
    $adminPassword = Add-UiField $left (T 'database.adminPassword') (New-UiTextBox -Text $database.AdminPassword -Width $half -Password) -Hint (T 'database.adminPassword.hint')
    $name = Add-UiField $right (T 'database.name') (New-UiTextBox -Text $database.Name -Width $half)
    $user = Add-UiField $right (T 'database.user') (New-UiTextBox -Text $database.User -Width $half) -Hint (T 'database.user.hint')
    foreach ($box in @($adminUser, $adminPassword, $name, $user)) { $box.Add_TextChanged({ Reset-PageDatabaseTest }) }
    $stack.Y = [Math]::Max($left.Y, $right.Y) + (S 2)

    $test = New-UiButton -Text (T 'database.test') -Kind 'Secondary' -Glyph 0xE945 -Height 32
    $test.Add_Click({ Start-PageDatabaseTest $false })
    [void] (Add-UiStack $stack $test -Gap 10)
    $result = New-Object System.Windows.Forms.Panel
    $result.BackColor = Get-UiColor 'Window'
    $result.Size = New-UiSize $width (S 10)
    [void] (Add-UiStack $stack $result -Gap 0)
    $Page.Controls = @{ Server = $server; AdminUser = $adminUser; AdminPassword = $adminPassword; Name = $name; User = $user; Test = $test; Result = $result }
    $Page.Servers = $servers
    $Page.Validate = 'Test-PageDatabase'
    $Page.Leave = 'Leave-PageDatabase'
    $Page.Keep = 'Read-PageDatabase'
    Show-PageDatabaseResult
}

function Show-PageDatabaseResult {
    <# The box under the button: what the last test found, or the reminder to run one. #>
    $page = $script:Ui.Page
    $state = $script:Ui.State
    $panel = $page.Controls.Result
    foreach ($control in @($panel.Controls)) { $panel.Controls.Remove($control); $control.Dispose() }
    $width = $panel.Width
    $test = $state.Database.Test
    $notices = @()
    if ($page.Testing) { $notices += , @((T 'database.testing'), 'info') }
    elseif (-not $test) { $notices += , @((T $(if ($state.Flow -eq 'install') { 'database.info' } else { 'database.infoAdmin' })), 'info') }
    elseif (-not $test.Ok) { $notices += , @((T 'database.failed' $test.Message), 'error') }
    elseif ($state.Flow -ne 'install') {
        if ($test.CanCreate) { $notices += , @((T 'database.connected' $test.Version), 'ok') }
        else { $notices += , @((T 'database.noRights' $test.Version), 'error') }
    }
    else {
        $findings = @(Get-SetupDatabaseFindings $state)
        if (-not $test.CanCreate) { $notices += , @((T 'database.noRights' $test.Version), 'error') }
        elseif ($findings.Count -gt 0) { $notices += , @((T 'database.connected' $test.Version), 'ok') }
        else { $notices += , @((T 'database.ok' $test.Version $state.Database.Name), 'ok') }
        foreach ($finding in $findings) { $notices += , @($finding, 'warn') }
    }
    $y = 0
    foreach ($notice in $notices) {
        $box = New-UiNotice -Text ([string] $notice[0]) -Kind ([string] $notice[1]) -Width $width
        $box.Location = New-UiPoint 0 $y
        $panel.Controls.Add($box)
        $y += $box.Height + (S 8)
    }
    $panel.Height = [Math]::Max((S 10), $y)
}

function Reset-PageDatabaseTest {
    $state = $script:Ui.State
    if ($script:Ui.Preview -or -not $state.Database.Test) { return }
    $state.Database.Tested = $false
    $state.Database.Test = $null
    Show-PageDatabaseResult
}

function Read-PageDatabase {
    <# Copies the fields into the state (so the test and the plan see the same values). #>
    $page = $script:Ui.Page
    $state = $script:Ui.State
    $controls = $page.Controls
    if ($controls.Server -and $page.Servers.Count -gt 0) { Set-SetupDatabaseServer $state $page.Servers[[Math]::Max(0, $controls.Server.SelectedIndex)] }
    $database = $state.Database
    $database.AdminUser = $controls.AdminUser.Text.Trim()
    $database.AdminPassword = $controls.AdminPassword.Text
    if ($controls.Name) { $database.Name = $controls.Name.Text.Trim(); $database.User = $controls.User.Text.Trim() }
    Add-SetupSecret $database.AdminPassword
}

function Start-PageDatabaseTest {
    param([bool] $ThenContinue)
    if ($script:Ui.Job -or $script:Ui.Preview) { return }
    Read-PageDatabase
    $page = $script:Ui.Page
    $page.Testing = $true
    $page.ContinueAfterTest = $ThenContinue
    Show-PageDatabaseResult
    Start-SetupJob -Kind 'dbtest' -OnDone 'Complete-PageDatabaseTest' -Arguments @{ Database = $script:Ui.State.Database }
}

function Complete-PageDatabaseTest {
    param($Finished)
    $page = $script:Ui.Page
    $database = $script:Ui.State.Database
    $page.Testing = $false
    $database.Test = if ($Finished.Error) { @{ Ok = $false; Message = [string] $Finished.Error } } else { $Finished.Result }
    $database.Tested = ([bool] $database.Test.Ok -and [bool] $database.Test.CanCreate)
    Show-PageDatabaseResult
    if (-not $database.Tested -or -not $page.ContinueAfterTest) { return }
    # What the test found has to be seen first; the next press of the button goes on.
    if (@(Get-SetupDatabaseFindings $script:Ui.State).Count -gt 0) { Set-SetupMessage (T 'database.readFirst') 'info'; return }
    Move-SetupPage 1
}

function Test-PageDatabase {
    param($State, $Page)
    $controls = $Page.Controls
    $admin = $controls.AdminUser.Text.Trim()
    if (-not $admin) { return @((T 'database.error.admin')) }
    if ($controls.Name) { return @(Test-SetupDatabaseNames @{ Name = $controls.Name.Text.Trim(); User = $controls.User.Text.Trim(); AdminUser = $admin }) }
    return @()
}

function Leave-PageDatabase {
    param($State, $Page)
    Read-PageDatabase
    if (-not $State.Database.Tested) {
        # Next runs the test itself; the page moves on when it passes.
        Start-PageDatabaseTest $true
        return $false
    }
    if ($State.Flow -eq 'install' -and -not $State.Database.AppPassword) {
        $State.Database.AppPassword = New-SetupPassword
        Add-SetupSecret $State.Database.AppPassword
    }
    return $true
}

function Build-PageMedia {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $Page.Rows = New-Object System.Collections.ArrayList
    foreach ($root in @($State.Roots)) { [void] $Page.Rows.Add(@{ Id = [string] $root.Id; Path = [string] $root.Path; Kind = [string] $root.Kind; Sample = $root.Sample }) }
    $list = New-UiCard -Width $width -Height (S 236)
    $list.Location = New-UiPoint 0 0
    $Content.Controls.Add($list)
    $inner = New-Object System.Windows.Forms.Panel
    $inner.BackColor = Get-UiColor 'Window'
    $inner.Location = New-UiPoint 2 2
    $inner.Size = New-UiSize ($width - 4) ($list.Height - 4)
    $inner.AutoScroll = $true
    $list.Controls.Add($inner)

    $add = New-UiButton -Text (T 'media.add') -Kind 'Secondary' -Glyph 0xE710 -Height 32
    $add.Location = New-UiPoint 0 ($list.Bottom + (S 10))
    $add.Add_Click({ Add-PageMediaFolder })
    $Content.Controls.Add($add)
    $kinds = New-UiLabel -Text (T 'media.kinds') -Width ($width - $add.Width - (S 16)) -Font 'Small' -Color 'Muted'
    $kinds.Location = New-UiPoint ($add.Right + (S 16)) ($add.Top + [int] (($add.Height - $kinds.Height) / 2))
    $Content.Controls.Add($kinds)

    $stack = New-UiStack $Content 0 ($add.Bottom + (S 12)) $width
    $noteKey = if ($State.Mode -eq 'maintain') { 'media.note.maintain' } else { 'media.note' }
    [void] (Add-UiStack $stack (New-UiNotice -Text (T $noteKey) -Kind 'info' -Width $width) -Gap 8)
    $scan = New-UiCheck -Text (T 'media.scanNow') -Checked ([bool] $State.Options.StartScan) -Width $width
    [void] (Add-UiStack $stack $scan)
    $Page.Controls = @{ List = $inner; Scan = $scan }
    $Page.Validate = 'Test-PageMedia'
    $Page.Leave = 'Leave-PageMedia'
    $Page.Keep = 'Keep-PageMedia'
    Update-PageMediaRows
}

function Keep-PageMedia {
    param($State, $Page)
    $State.Roots = @($Page.Rows | ForEach-Object { @{ Id = [string] $_.Id; Path = [string] $_.Path; Kind = [string] $_.Kind } })
    $State.Options.StartScan = [bool] $Page.Controls.Scan.Checked
}

function Get-PageMediaProblems {
    param([int] $Index)
    $page = $script:Ui.Page
    $row = $page.Rows[$Index]
    $others = @()
    for ($i = 0; $i -lt $page.Rows.Count; $i++) { if ($i -ne $Index) { $others += [string] $page.Rows[$i].Path } }
    if ($script:Ui.Preview) {
        # A preview has no disks to look at: a sample row brings its own findings.
        if ($row.Sample) { return $row.Sample }
        return @{ Errors = @(); Warnings = @() }
    }
    $served = @($script:Ui.State.ExistingRoots | ForEach-Object { [string] $_.path })
    $problems = Test-SetupMediaFolder -Path $row.Path -ProjectRoot $script:Ui.State.TargetRoot -Others $others -Known:($served -contains [string] $row.Path)
    # A shared folder that a task has just opened.
    if ($problems.Network -and @($page.Shares) -contains [string] $row.Path) { return @{ Errors = @($problems.Errors); Warnings = @() } }
    return $problems
}

function Complete-PageMediaShares {
    param($Finished)
    $page = $script:Ui.Page
    if ($Finished.Error) { Set-SetupMessage ([string] $Finished.Error); return }
    $closed = @($Finished.Result | Where-Object { $_ })
    $page.Shares = @(@($page.Shares) + @($page.Asked | Where-Object { $closed -notcontains $_ }) | Where-Object { $_ })
    Update-PageMediaRows
    if ($closed.Count -gt 0) { Set-SetupMessage (T 'media.error.network' $closed[0]); return }
    Move-SetupPage 1
}

function Update-PageMediaRows {
    $page = $script:Ui.Page
    $panel = $page.Controls.List
    $panel.SuspendLayout()
    foreach ($control in @($panel.Controls)) { $panel.Controls.Remove($control); $control.Dispose() }
    $width = $panel.ClientSize.Width - (S 20)
    if ($page.Rows.Count -eq 0) {
        $empty = New-UiLabel -Text (T 'media.empty') -Width ($width - (S 20)) -Color 'Muted'
        $empty.Location = New-UiPoint (S 16) (S 18)
        $panel.Controls.Add($empty)
        $panel.ResumeLayout()
        return
    }
    $kindNames = @((T 'media.kind.music'), (T 'media.kind.movies'), (T 'media.kind.mixed'))
    $kindKeys = @('music', 'movies', 'mixed')
    $y = 0
    for ($index = 0; $index -lt $page.Rows.Count; $index++) {
        $row = $page.Rows[$index]
        $problems = Get-PageMediaProblems $index
        $icon = New-Object System.Windows.Forms.Label
        $icon.Font = $script:Ui.Fonts.IconLarge
        $icon.ForeColor = Get-UiColor 'Accent'
        $icon.Text = Get-UiGlyph 0xED25
        $icon.AutoSize = $true
        $icon.Location = New-UiPoint (S 12) ($y + (S 11))
        $panel.Controls.Add($icon)

        $remove = New-UiButton -Text '' -Kind 'Chrome' -Width 32 -Glyph 0xE74D -Height 30
        $remove.Location = New-UiPoint ($width - $remove.Width + (S 12)) ($y + (S 8))
        $remove.Tag = $index
        $remove.AccessibleName = (T 'media.remove') + ': ' + [string] $row.Path
        $remove.Add_Click({ $script:Ui.Page.Rows.RemoveAt([int] $this.Tag); Update-PageMediaRows })
        $panel.Controls.Add($remove)
        $change = New-UiButton -Text (T 'media.change') -Kind 'Ghost' -Height 30
        $change.Font = $script:Ui.Fonts.Small
        $change.Width = [System.Windows.Forms.TextRenderer]::MeasureText($change.Text, $change.Font).Width + (S 18)
        $change.Location = New-UiPoint ($remove.Left - $change.Width - (S 2)) ($y + (S 8))
        $change.Tag = $index
        $change.AccessibleName = $change.Text.TrimEnd([char] 0x2026) + ': ' + [string] $row.Path
        $change.Add_Click({ Edit-PageMediaFolder ([int] $this.Tag) })
        $panel.Controls.Add($change)
        $kind = New-UiCombo -Items $kindNames -Selected ([Math]::Max(0, [array]::IndexOf($kindKeys, [string] $row.Kind))) -Width (S 112)
        $kind.Font = $script:Ui.Fonts.Small
        $kind.AccessibleName = T 'media.kindOf' ([string] $row.Path)
        $kind.Location = New-UiPoint ($change.Left - $kind.Width - (S 8)) ($y + (S 11))
        $kind.Tag = $index
        $kind.Add_SelectedIndexChanged({ $script:Ui.Page.Rows[[int] $this.Tag].Kind = @('music', 'movies', 'mixed')[$this.SelectedIndex] })
        $panel.Controls.Add($kind)

        $textWidth = $kind.Left - (S 50) - (S 10)
        $path = New-Object System.Windows.Forms.Label
        $path.UseMnemonic = $false
        $path.Font = $script:Ui.Fonts.Strong
        $path.ForeColor = Get-UiColor 'Text'
        $path.AutoEllipsis = $true
        $path.Text = [string] $row.Path
        $path.Location = New-UiPoint (S 48) ($y + (S 7))
        $path.Size = New-UiSize $textWidth (S 19)
        $panel.Controls.Add($path)
        $note = ''
        $color = 'Muted'
        if (@($problems.Errors).Count -gt 0) { $note = [string] $problems.Errors[0]; $color = 'Danger' }
        elseif (@($problems.Warnings).Count -gt 0) { $note = [string] $problems.Warnings[0]; $color = 'Warning' }
        elseif ($row.Id) { $note = T 'media.row.known' $row.Id }
        else { $note = T 'media.row.new' }
        $detail = New-UiLabel -Text $note -Width $textWidth -Font 'Small' -Color $color
        $detail.Location = New-UiPoint (S 48) ($y + (S 26))
        $panel.Controls.Add($detail)
        $y += [Math]::Max((S 48), (S 30) + $detail.Height + (S 4))
        $line = New-Object System.Windows.Forms.Panel
        $line.BackColor = Get-UiColor 'Border'
        $line.Location = New-UiPoint (S 12) $y
        $line.Size = New-UiSize $width 1
        $panel.Controls.Add($line)
        $y += 1
    }
    $panel.ResumeLayout()
}

function Add-PageMediaFolder {
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.ShowNewFolderButton = $false
    $dialog.Description = T 'media.pick'
    if ($dialog.ShowDialog($script:Ui.Form) -ne 'OK') { return }
    $page = $script:Ui.Page
    [void] $page.Rows.Add(@{ Id = ''; Path = $dialog.SelectedPath; Kind = (Get-SetupGuessedKind $dialog.SelectedPath) })
    Update-PageMediaRows
}

function Edit-PageMediaFolder {
    param([int] $Index)
    $row = $script:Ui.Page.Rows[$Index]
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.ShowNewFolderButton = $false
    $dialog.Description = T 'media.pickChange'
    if (Test-Path -LiteralPath $row.Path) { $dialog.SelectedPath = $row.Path }
    if ($dialog.ShowDialog($script:Ui.Form) -ne 'OK') { return }
    # The identifier stays: this is the same library in a new place.
    $row.Path = $dialog.SelectedPath
    Update-PageMediaRows
}

function Test-PageMedia {
    param($State, $Page)
    if ($Page.Rows.Count -eq 0) { return @((T 'media.error.none')) }
    for ($index = 0; $index -lt $Page.Rows.Count; $index++) {
        $problems = Get-PageMediaProblems $index
        if (@($problems.Errors).Count -gt 0) { return @([string] $problems.Errors[0]) }
    }
    return @()
}

function Leave-PageMedia {
    param($State, $Page)
    $Page.Asked = @(for ($index = 0; $index -lt $Page.Rows.Count; $index++) { if ((Get-PageMediaProblems $index).Network) { [string] $Page.Rows[$index].Path } })
    if ($Page.Asked.Count -gt 0 -and -not $script:SetupContext.DryRun) {
        if ((Show-UiMessage (T 'media.network.ask' ($Page.Asked -join ', ')) 'YesNo' 'Question') -ne 'Yes') { return $false }
        Set-SetupMessage (T 'media.network.checking') 'info'
        Start-SetupJob -Kind 'call' -OnDone 'Complete-PageMediaShares' -Arguments @{ Function = 'Test-SetupSharesFromTask'; Value = $Page.Asked }
        return $false
    }
    $warnings = @()
    for ($index = 0; $index -lt $Page.Rows.Count; $index++) { $warnings += @((Get-PageMediaProblems $index).Warnings) }
    if ($warnings.Count -gt 0) {
        $text = (@($warnings | Select-Object -Unique) -join "`n`n") + "`n`n" + (T 'media.confirm')
        if ((Show-UiMessage $text 'YesNo' 'Warning') -ne 'Yes') { return $false }
    }
    $State.Roots = @($Page.Rows | ForEach-Object { @{ Id = [string] $_.Id; Path = [System.IO.Path]::GetFullPath([string] $_.Path); Kind = [string] $_.Kind } })
    $State.Options.StartScan = [bool] $Page.Controls.Scan.Checked
    try { Set-SetupRootIds $State } catch { return [string] $_.Exception.Message }
    return $true
}

function Build-PageAccess {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $half = [int] (($width - (S 12)) / 2)
    $cards = @{}
    $order = @('local', 'lan', 'direct', 'vps')
    $heights = @()
    foreach ($mode in $order) {
        $card = New-UiOption -Title (T ('access.mode.' + $mode + '.name')) -Description (T ('access.mode.' + $mode + '.text')) -Width $half -Checked ($State.Access.Mode -eq $mode)
        $card.Tag = $mode
        $cards[$mode] = $card
        $heights += $card.Height
    }
    $rowHeights = @([Math]::Max($heights[0], $heights[1]), [Math]::Max($heights[2], $heights[3]))
    for ($i = 0; $i -lt 4; $i++) {
        $card = $cards[$order[$i]]
        $row = [int] [Math]::Floor($i / 2)
        $card.Height = $rowHeights[$row]
        $card.Location = New-UiPoint (($i % 2) * ($half + (S 12))) ($(if ($row -eq 0) { 0 } else { $rowHeights[0] + (S 10) }))
        $card.Add_CheckedChanged({
                if (-not $this.Checked) { return }
                foreach ($other in $script:Ui.Page.Cards.Values) { if ($other -ne $this) { $other.Checked = $false } }
                Save-PageAccessFields
                $script:Ui.Page.Mode = [string] $this.Tag
                Update-PageAccessFields
            })
        $Content.Controls.Add($card)
    }
    $fields = New-Object System.Windows.Forms.Panel
    $fields.BackColor = Get-UiColor 'Window'
    $fields.Location = New-UiPoint 0 ($rowHeights[0] + $rowHeights[1] + (S 22))
    $fields.Size = New-UiSize $width ($Content.ClientSize.Height - $fields.Top)
    $Content.Controls.Add($fields)
    $Page.Cards = $cards
    $Page.Mode = [string] $State.Access.Mode
    # A working copy: nothing reaches the state until Next.
    $Page.Draft = @{}
    foreach ($key in @($State.Access.Keys)) { $Page.Draft[$key] = $State.Access[$key] }
    $Page.Controls = @{ Fields = $fields }
    $Page.Validate = 'Test-PageAccess'
    $Page.Leave = 'Leave-PageAccess'
    $Page.Keep = 'Keep-PageAccess'
    Update-PageAccessFields
}

function Keep-PageAccess {
    param($State, $Page)
    Save-PageAccessFields
    foreach ($key in @($Page.Draft.Keys)) { $State.Access[$key] = $Page.Draft[$key] }
    $State.Access.Mode = [string] $Page.Mode
}

function Save-PageAccessFields {
    <# Keeps what was typed when the user looks at another mode and comes back. #>
    $page = $script:Ui.Page
    $controls = $page.Controls
    $draft = $page.Draft
    if ($controls.Host) { $draft.HostName = $controls.Host.Text.Trim() }
    if ($controls.Vps) { $draft.VpsAddresses = @($controls.Vps.Text -split '[\s,;]+' | Where-Object { $_ }) }
    if ($controls.Home) { $draft.HomeAddress = $controls.Home.Text.Trim() }
    if ($controls.AllowLan) { $draft.AllowLan = [bool] $controls.AllowLan.Checked }
    if ($controls.Regenerate) { $draft.Regenerate = [bool] $controls.Regenerate.Checked }
    if ($controls.Certificate) { $draft.CertificateFile = $controls.Certificate.Text.Trim(); $draft.KeyFile = $controls.Key.Text.Trim() }
    if ($controls.SelfSigned) { $draft.SelfSigned = [bool] $controls.SelfSigned.Checked }
    if ($controls.DisableHttps) { $draft.DisableExistingHttps = [bool] $controls.DisableHttps.Checked }
}

function Update-PageAccessFields {
    $page = $script:Ui.Page
    $state = $script:Ui.State
    $panel = $page.Controls.Fields
    $panel.SuspendLayout()
    foreach ($control in @($panel.Controls)) { $panel.Controls.Remove($control); $control.Dispose() }
    $page.Controls = @{ Fields = $panel }
    $controls = $page.Controls
    $draft = $page.Draft
    # The panel scrolls when a mode asks for more than fits; the fields leave room for the bar.
    $panel.AutoScroll = $true
    $width = $panel.ClientSize.Width - [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth
    $half = [int] (($width - (S 16)) / 2)
    $stack = New-UiStack $panel 0 0 $width
    $lan = [string] $state.Env.Lan.Address
    $httpsHosts = @($state.Env.Wamp.Apache.HttpsHosts)
    # First, so that the box an error names is in view.
    if (($page.Mode -eq 'vps' -or $page.Mode -eq 'direct') -and $httpsHosts.Count -gt 0) {
        $controls.DisableHttps = Add-UiStack $stack (New-UiCheck -Text (T 'access.disableHttps' ($httpsHosts -join ', ')) -Checked ([bool] $draft.DisableExistingHttps) -Width $width) -Gap 10
    }
    switch ($page.Mode) {
        'local' {
            [void] (Add-UiStack $stack (New-UiNotice -Text (T 'access.local.note') -Kind 'info' -Width $width))
        }
        'lan' {
            [void] (Add-UiStack $stack (New-UiNotice -Text (T 'access.lan.warning') -Kind 'warn' -Width $width) -Gap 10)
            if ([string] $state.Env.Lan.Category -eq 'Public') {
                [void] (Add-UiStack $stack (New-UiNotice -Text (T 'log.firewall.publicNetwork') -Kind 'warn' -Width $width) -Gap 10)
            }
            $address = if ($lan) { "http://$lan/" } else { T 'access.lan.unknown' }
            [void] (Add-UiStack $stack (New-UiLabel -Text (T 'access.lan.address' $address) -Width $width) -Gap 6)
            [void] (Add-UiStack $stack (New-UiLabel -Text (T 'access.lan.changes') -Width $width -Font 'Small' -Color 'Muted'))
        }
        'direct' {
            $controls.Host = Add-UiField $stack (T 'access.host') (New-UiTextBox -Text ([string] $draft.HostName) -Width $half) -Gap 8
            $left = New-UiStack $panel 0 $stack.Y $half
            $right = New-UiStack $panel ($half + (S 16)) $stack.Y $half
            # The certificate for the VPS and the temporary one are the wizard's own: no browser accepts them for a domain.
            $paths = Get-SetupPaths $state
            $own = @($paths.OriginCert, $paths.OriginKey, $paths.SelfCert, $paths.SelfKey)
            $files = @(@($draft.CertificateFile, $draft.KeyFile) | ForEach-Object { if ($own -contains [string] $_) { '' } else { [string] $_ } })
            $controls.Certificate = Add-UiField $left (T 'access.certificate') (New-UiTextBox -Text $files[0] -Width $half) -Gap 4
            $controls.Key = Add-UiField $right (T 'access.key') (New-UiTextBox -Text $files[1] -Width $half) -Gap 4
            $picks = @(
                @($left, 'Certificate', (T 'access.certificate.pick'), (T 'access.certificate.filter')),
                @($right, 'Key', (T 'access.key.pick'), (T 'access.key.filter')))
            foreach ($pick in $picks) {
                $browse = New-UiButton -Text (T 'access.browse') -Kind 'Ghost' -Height 28
                $browse.Font = $script:Ui.Fonts.Small
                $browse.Tag = @{ Field = $pick[1]; Title = $pick[2]; Filter = $pick[3] }
                $browse.Add_Click({
                        $info = $this.Tag
                        $dialog = New-Object System.Windows.Forms.OpenFileDialog
                        $dialog.Title = $info.Title
                        $dialog.Filter = $info.Filter
                        $field = $script:Ui.Page.Controls[$info.Field]
                        $current = $field.Text.Trim()
                        if ($current -and (Test-Path -LiteralPath (Split-Path -Parent $current) -ErrorAction SilentlyContinue)) { $dialog.InitialDirectory = Split-Path -Parent $current }
                        if ($dialog.ShowDialog($script:Ui.Form) -eq 'OK') { $field.Text = $dialog.FileName }
                        $dialog.Dispose()
                    })
                $controls[$pick[1] + 'Browse'] = Add-UiStack $pick[0] $browse -Gap 6
            }
            $stack.Y = [Math]::Max($left.Y, $right.Y)
            $controls.SelfSigned = Add-UiStack $stack (New-UiCheck -Text (T 'access.selfSigned') -Checked ([bool] $draft.SelfSigned) -Width $width) -Gap 8
            $controls.SelfSigned.Add_CheckedChanged({
                    foreach ($name in @('Certificate', 'Key', 'CertificateBrowse', 'KeyBrowse')) { $script:Ui.Page.Controls[$name].Enabled = -not $this.Checked }
                })
            foreach ($name in @('Certificate', 'Key', 'CertificateBrowse', 'KeyBrowse')) { $controls[$name].Enabled = -not $draft.SelfSigned }
            [void] (Add-UiStack $stack (New-UiNotice -Text (T 'access.direct.note' $(if ($lan) { $lan } else { T 'address.unknown' }) $paths.Build $state.Env.Wamp.Apache.Service.Name) -Kind 'info' -Width $width) -Gap 8)
        }
        'vps' {
            # Below the "switch off the existing HTTPS host" box when there is one.
            $left = New-UiStack $panel 0 $stack.Y $half
            $right = New-UiStack $panel ($half + (S 16)) $stack.Y $half
            $controls.Host = Add-UiField $left (T 'access.host') (New-UiTextBox -Text ([string] $draft.HostName) -Width $half) -Hint (T 'access.host.hint') -Gap 8
            $controls.Vps = Add-UiField $right (T 'access.vps') (New-UiTextBox -Text (@($draft.VpsAddresses) -join ', ') -Width $half) -Hint (T 'access.vps.hint') -Gap 8
            $stack.Y = [Math]::Max($left.Y, $right.Y)
            [void] (Add-UiStack $stack (New-UiLabel -Text (T 'access.home') -Width $width -Font 'Small' -Color 'Muted') -Gap 3)
            $controls.Home = New-UiTextBox -Text ([string] $draft.HomeAddress) -Width $half
            $detect = New-UiButton -Text (T 'access.home.detect') -Kind 'Ghost' -Height 28
            $detect.Font = $script:Ui.Fonts.Small
            $detect.Add_Click({ Find-PageAccessHomeAddress })
            Add-UiRow $stack @($controls.Home, $detect) -Gap 3 -Spacing 8
            [void] (Add-UiStack $stack (New-UiLabel -Text (T 'access.home.hint') -Width $width -Font 'Small' -Color 'Muted') -Gap 8)
            $controls.AllowLan = Add-UiStack $stack (New-UiCheck -Text (T 'access.allowLan' $(if ($lan) { $lan } else { '192.168.x.x' })) -Checked ([bool] $draft.AllowLan) -Width $width) -Gap 4
            $originExists = Test-Path -LiteralPath (Get-SetupPaths $state).OriginCert
            if ($originExists -or $draft.ShowRegenerate) {
                $controls.Regenerate = Add-UiStack $stack (New-UiCheck -Text (T 'access.regenerate') -Checked ([bool] $draft.Regenerate) -Width $width) -Gap 4
            }
            [void] (Add-UiStack $stack (New-UiLabel -Text (T 'access.vps.creates') -Width $width -Font 'Small' -Color 'Muted') -Gap 4)
        }
    }
    $panel.ResumeLayout()
}

function Find-PageAccessHomeAddress {
    <# Asks a public service which address this connection has. Only on the user's click. #>
    if ($script:Ui.Preview) { return }
    if ($script:SetupContext.DryRun) { Set-SetupMessage (T 'requirements.dryRunAction') 'info'; return }
    try {
        $address = (Invoke-WebRequest -Uri 'https://api.ipify.org' -UseBasicParsing -TimeoutSec 8).Content.Trim()
        $parsed = $null
        if ([System.Net.IPAddress]::TryParse($address, [ref] $parsed)) { $script:Ui.Page.Controls.Home.Text = $address; Set-SetupMessage '' }
        else { Set-SetupMessage (T 'access.home.failed') }
    } catch { Set-SetupMessage (T 'access.home.failed') }
}

function Test-PageAccess {
    param($State, $Page)
    Save-PageAccessFields
    $draft = $Page.Draft
    $draft.Mode = [string] $Page.Mode
    if ($draft.Mode -eq 'direct' -and -not $draft.SelfSigned -and -not $draft.CertificateFile) { return @((T 'access.error.certificate')) }
    return @(Test-SetupAccess -State $State -Access $draft)
}

function Leave-PageAccess {
    param($State, $Page)
    $draft = $Page.Draft
    if ($Page.Mode -eq 'direct' -and -not $draft.SelfSigned -and -not (Test-SetupCertificateFor $draft.CertificateNames $draft.HostName)) {
        if ((Show-UiMessage (T 'access.certificate.otherName' (@($draft.CertificateNames) -join ', ') $draft.HostName) 'YesNo' 'Warning') -ne 'Yes') { return $false }
    }
    foreach ($key in @($draft.Keys)) { $State.Access[$key] = $draft[$key] }
    $State.Access.Mode = [string] $Page.Mode
    $paths = Get-SetupPaths $State
    if ($State.Access.Mode -eq 'vps') { $State.Access.CertificateFile = $paths.OriginCert; $State.Access.KeyFile = $paths.OriginKey; $State.Access.SelfSigned = $false }
    elseif ($State.Access.Mode -eq 'direct' -and $State.Access.SelfSigned) { $State.Access.CertificateFile = $paths.SelfCert; $State.Access.KeyFile = $paths.SelfKey }
    return $true
}

function Build-PageAdmin {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $half = [int] (($width - (S 16)) / 2)
    $stack = New-UiStack $Content 0 (S 2) $width
    $username = Add-UiField $stack (T 'admin.username') (New-UiTextBox -Text ([string] $State.Admin.Username) -Width $half) -Hint (T 'admin.username.hint')
    $email = Add-UiField $stack (T 'admin.email') (New-UiTextBox -Text ([string] $State.Admin.Email) -Width $half) -Hint (T 'admin.email.hint')
    $left = New-UiStack $Content 0 $stack.Y $half
    $right = New-UiStack $Content ($half + (S 16)) $stack.Y $half
    $password = Add-UiField $left (T 'admin.password') (New-UiTextBox -Text ([string] $State.Admin.Password) -Width $half -Password) -Gap 6
    # Two different passwords come back as two: a page gone back from has checked nothing.
    $again = if ($State.Admin.ContainsKey('Repeat')) { [string] $State.Admin.Repeat } else { [string] $State.Admin.Password }
    $repeat = Add-UiField $right (T 'admin.repeat') (New-UiTextBox -Text $again -Width $half -Password) -Gap 6
    $stack.Y = $left.Y
    $show = Add-UiStack $stack (New-UiCheck -Text (T 'admin.show') -Checked $false -Width $half) -Gap 14
    $show.Add_CheckedChanged({
            $script:Ui.Page.Controls.Password.UseSystemPasswordChar = -not $this.Checked
            $script:Ui.Page.Controls.Repeat.UseSystemPasswordChar = -not $this.Checked
        })
    $noteKey = if ($State.Mode -eq 'maintain') { 'admin.note.maintain' } else { 'admin.note' }
    [void] (Add-UiStack $stack (New-UiNotice -Text (T $noteKey) -Kind 'info' -Width $width))
    $Page.Controls = @{ Username = $username; Email = $email; Password = $password; Repeat = $repeat }
    $Page.Validate = 'Test-PageAdmin'
    $Page.Leave = 'Leave-PageAdmin'
    $Page.Keep = 'Keep-PageAdmin'
}

function Keep-PageAdmin {
    param($State, $Page)
    $controls = $Page.Controls
    $State.Admin = @{ Username = $controls.Username.Text.Trim(); Email = $controls.Email.Text.Trim(); Password = $controls.Password.Text; Repeat = $controls.Repeat.Text }
}

function Test-PageAdmin {
    param($State, $Page)
    $controls = $Page.Controls
    return @(Test-SetupAdminAccount -Username $controls.Username.Text.Trim() -Email $controls.Email.Text.Trim() -Password $controls.Password.Text -Repeat $controls.Repeat.Text)
}

function Leave-PageAdmin {
    param($State, $Page)
    $controls = $Page.Controls
    $State.Admin = @{ Username = $controls.Username.Text.Trim(); Email = $controls.Email.Text.Trim(); Password = $controls.Password.Text }
    Add-SetupSecret $State.Admin.Password
    return $true
}
