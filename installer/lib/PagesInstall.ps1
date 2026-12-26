<#
    The first pages of an installation: the look at the machine, the language, the requirements and the folder.
    Each page fills the content panel from the state and nothing else, so -Preview draws it too. What it remembers lives in $Page,
    what it decides goes into $State on Next.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Get-SetupFlowPages {
    param([string] $Flow)
    $page = { param($id, $build) @{ Id = $id; Build = $build } }
    switch ($Flow) {
        'boot'      { return @((& $page 'boot' 'Build-PageBoot')) }
        'install'   {
            return @(
                (& $page 'welcome' 'Build-PageWelcome'), (& $page 'requirements' 'Build-PageRequirements'),
                (& $page 'location' 'Build-PageLocation'), (& $page 'database' 'Build-PageDatabase'),
                (& $page 'media' 'Build-PageMedia'), (& $page 'access' 'Build-PageAccess'),
                (& $page 'admin' 'Build-PageAdmin'), (& $page 'summary' 'Build-PageSummary'),
                (& $page 'progress' 'Build-PageProgress'), (& $page 'finish' 'Build-PageFinish'))
        }
        'status'    { return @((& $page 'status' 'Build-PageStatus')) }
        'folders'   { return @((& $page 'media' 'Build-PageMedia'), (& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'access'    { return @((& $page 'access' 'Build-PageAccess'), (& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'admin'     { return @((& $page 'admin' 'Build-PageAdmin'), (& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'update'    { return @((& $page 'update' 'Build-PageUpdate'), (& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'back'      { return @((& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'repair'    { return @((& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'uninstall' { return @((& $page 'uninstall' 'Build-PageUninstall'), (& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
        'cleanup'   { return @((& $page 'summary' 'Build-PageSummary'), (& $page 'progress' 'Build-PageProgress'), (& $page 'done' 'Build-PageFinish')) }
    }
    throw "Unknown flow: $Flow"
}

function Add-UiBullets {
    <# A numbered list: accent-coloured numbers, wrapped text. #>
    param([hashtable] $Stack, [string[]] $Items, [double] $Gap = 6)
    $number = 0
    foreach ($item in $Items) {
        $number++
        $mark = New-UiLabel -Text "$number." -Width (S 22) -Font 'Strong' -Color 'Accent'
        $mark.Location = New-UiPoint $Stack.X $Stack.Y
        $Stack.Parent.Controls.Add($mark)
        [void] (Add-UiStack $Stack (New-UiLabel -Text $item -Width ($Stack.Width - (S 26))) -Gap $Gap -Indent (S 26))
    }
}

function Build-PageBoot {
    param($State, $Content, $Page)
    $Page.HideNext = $true; $Page.HideBack = $true; $Page.ConfirmClose = $false
    $stack = New-UiStack $Content 0 (S 6) $Content.ClientSize.Width
    $spinner = New-UiStatus 'Running' 22
    $text = New-UiLabel -Text (T 'boot.text') -Width ($stack.Width - (S 40))
    Add-UiRow $stack @($spinner, $text) -Gap 14 -Spacing 12
    [void] (Add-UiStack $stack (New-UiLabel -Text (T 'boot.detail') -Width $stack.Width -Font 'Small' -Color 'Muted'))
    $Page.Enter = 'Enter-PageBoot'
}

function Enter-PageBoot {
    param($State, $Page)
    Start-SetupJob -Kind 'detect' -OnDone 'Complete-PageBoot' -Arguments @{
        SourceRoot = $State.SourceRoot; TargetRoot = $State.TargetRoot; FfmpegHint = $State.FfmpegPath; AssumeFresh = [bool] $State.AssumeFresh }
}

function Complete-PageBoot {
    param($Finished)
    $state = $script:Ui.State
    if ($Finished.Error) {
        [void] (Show-UiMessage ([string] $Finished.Error) 'OK' 'Error')
        $script:Ui.Closing = $true; $script:Ui.Form.Close(); return
    }
    Set-SetupEnvironment $state $Finished.Result
    if ($state.Env.Existing.Found -and ($state.Env.Existing.Unfinished -or $state.Env.Existing.Leftover)) {
        # An unfinished installation, or what is left of a server that is gone: the status page has nothing to repair there.
        $question = if ($state.Env.Existing.Unfinished) { T 'resume.question' $state.Env.Existing.Root } else { T 'resume.leftover' $state.Env.Existing.Root }
        if ((Show-UiMessage $question 'YesNo' 'Question') -eq 'Yes') {
            $state.ResumeRoot = [string] $state.Env.Existing.Root
            $state.Pending = $state.Env.Existing.Pending
            $state.TargetRoot = $state.ResumeRoot
            $state.InPlace = [bool] $state.Env.Existing.SameTree
            $state.Mode = 'install'; $state.Flow = 'install'
            Set-SetupFlow (Get-SetupFlowPages 'install')
            return
        }
    }
    if ($state.Env.Existing.Found) {
        Initialize-SetupMaintainState $state
        Set-SetupFlow (Get-SetupFlowPages 'status')
        if (Confirm-SetupUpdateResume $state) { Start-MaintainFlow 'update' }
    } elseif ($state.Env.Existing.Leftovers -and -not $state.LeftoversAsked -and (Confirm-SetupCleanup $state)) {
        Set-SetupFlow (Get-SetupFlowPages 'cleanup')
    } else {
        $state.Mode = 'install'; $state.Flow = 'install'
        Set-SetupFlow (Get-SetupFlowPages 'install')
    }
}

function Confirm-SetupCleanup {
    <# The folder of a server was deleted by hand, and WampServer still points at it. Asked once. #>
    param([hashtable] $State)
    $left = $State.Env.Existing.Leftovers
    $State.LeftoversAsked = $true
    if ((Show-UiMessage (T 'resume.cleanup' $left.Root (@($left.Names) -join ', ')) 'YesNo' 'Question') -ne 'Yes') { return $false }
    $State.Mode = 'install'; $State.Flow = 'cleanup'
    $State.TargetRoot = [string] $left.Root
    # The copies of WampServer's files cannot go into a folder that is gone.
    $State.BackupDir = Join-Path ([System.IO.Path]::GetTempPath()) ('tryhackx-media-setup-' + (Get-SetupStamp))
    return $true
}

function Confirm-SetupUpdateResume {
    param([hashtable] $State)
    $existing = $State.Env.Existing
    if (-not $existing.Update -or $State.UpdateAsked) { return $false }
    $State.UpdateAsked = $true
    if ((Compare-SetupVersion ([string] $State.Version) ([string] $existing.Version)) -lt 0) { return $false }
    if ($existing.SameTree -and -not $existing.Update.copied) {
        [void] (Show-UiMessage (T 'resume.update.package' $existing.Update.source))
        return $false
    }
    $question = T 'resume.update.question' $existing.Root $State.Version
    return ((Show-UiMessage $question 'YesNo' 'Question') -eq 'Yes')
}

function Build-PageWelcome {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $Page.ConfirmClose = $false
    if ($script:SetupContext.DryRun) { [void] (Add-UiStack $stack (New-UiNotice -Text (T 'welcome.dryRun') -Kind 'warn' -Width $width) -Gap 14) }

    [void] (Add-UiStack $stack (New-UiLabel -Text (T 'welcome.language') -Width $width -Font 'Small' -Color 'Muted') -Gap 5)
    $buttons = @()
    foreach ($language in @(@('pl', 'Polski'), @('en', 'English'))) {
        $kind = if ($script:SetupContext.Language -eq $language[0]) { 'Primary' } else { 'Secondary' }
        $button = New-UiButton -Text $language[1] -Kind $kind -Width 108 -Height 32
        $button.Tag = $language[0]
        $button.Add_Click({ Switch-SetupLanguage ([string] $this.Tag) })
        $buttons += $button
    }
    Add-UiRow $stack $buttons -Gap 22

    [void] (Add-UiStack $stack (New-UiLabel -Text (T 'welcome.what') -Width $width -Font 'Heading') -Gap 8)
    Add-UiBullets $stack @((T 'welcome.step1'), (T 'welcome.step2'), (T 'welcome.step3'), (T 'welcome.step4'), (T 'welcome.step5'))
    $stack.Y += S 10
    [void] (Add-UiStack $stack (New-UiNotice -Text (T 'welcome.needs') -Kind 'info' -Width $width) -Gap 10)
    [void] (Add-UiStack $stack (New-UiLabel -Text (T 'welcome.later') -Width $width -Font 'Small' -Color 'Muted'))
    $Page.NextText = T 'button.start'
}

function Switch-SetupLanguage {
    param([string] $Language)
    Set-SetupLanguage $Language
    Set-UiStatusNames
    $script:Ui.Form.Text = T 'app.title'
    Show-SetupPage $script:Ui.Index
}

function Add-PageRequirementRows {
    <# Lays the rows out at the given width and returns the height they take. #>
    param($Content, [array] $Rows, [int] $Width)
    $y = 0
    foreach ($row in $Rows) {
        $buttons = @()
        $buttonsWidth = 0
        foreach ($action in @($row.Actions)) {
            $button = New-UiButton -Text ([string] $action.Label) -Kind 'Ghost' -Height 26
            $button.Font = $script:Ui.Fonts.Small
            $button.Width = [System.Windows.Forms.TextRenderer]::MeasureText($button.Text, $button.Font).Width + (S 18)
            $button.Tag = [string] $action.Id
            $button.Add_Click({ Invoke-SetupRequirementAction ([string] $this.Tag) })
            $buttons += $button
            $buttonsWidth += $button.Width + (S 2)
        }
        # One short action sits at the end of the line; several go under the explanation.
        $beside = ($buttons.Count -eq 1 -and $buttonsWidth -le (S 110))
        $detailLeft = S 168
        $detailWidth = $Width - $detailLeft - $(if ($beside) { $buttonsWidth + (S 6) } else { 0 })
        $detail = New-UiLabel -Text ([string] $row.Detail) -Width $detailWidth -Font 'Small' -Color $(if ($row.Status -eq 'error') { 'Danger' } else { 'Muted' })
        $below = if ($buttons.Count -gt 0 -and -not $beside) { (S 28) } else { 0 }
        $height = [Math]::Max((S 36), $detail.Height + $below + (S 14))
        $first = [Math]::Min($height, (S 36))
        $glyph = New-UiStatus (ConvertTo-UiStatusKind $row.Status) 20
        $glyph.Location = New-UiPoint 0 ($y + [int] (($first - $glyph.Height) / 2))
        $Content.Controls.Add($glyph)
        $title = New-UiLabel -Text ([string] $row.Title) -Width ($detailLeft - (S 36)) -Font 'Strong'
        $title.Location = New-UiPoint (S 32) ($y + [int] (($first - $title.Height) / 2))
        $Content.Controls.Add($title)
        $detailTop = if ($below -gt 0 -or $detail.Height -gt (S 22)) { $y + (S 8) } else { $y + [int] (($height - $detail.Height) / 2) }
        $detail.Location = New-UiPoint $detailLeft $detailTop
        $Content.Controls.Add($detail)
        if ($beside) {
            $buttons[0].Location = New-UiPoint ($Width - $buttons[0].Width) ($y + [int] (($height - $buttons[0].Height) / 2))
            $Content.Controls.Add($buttons[0])
        } else {
            $x = $detailLeft - (S 9)
            foreach ($button in $buttons) {
                $button.Location = New-UiPoint $x ($detailTop + $detail.Height + (S 1))
                $Content.Controls.Add($button)
                $x += $button.Width + (S 2)
            }
        }
        $y += $height
        $line = New-Object System.Windows.Forms.Panel
        $line.BackColor = Get-UiColor 'Border'
        $line.Location = New-UiPoint 0 $y
        $line.Size = New-UiSize $Width 1
        $Content.Controls.Add($line)
        $y += 1
    }
    return $y
}

function Build-PageRequirements {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    if ($State.Checking) {
        $spinner = New-UiStatus 'Running' 20
        $spinner.Location = New-UiPoint 0 (S 6)
        $Content.Controls.Add($spinner)
        $label = New-UiLabel -Text (T 'requirements.checking') -Width ($width - (S 40))
        $label.Location = New-UiPoint (S 32) (S 7)
        $Content.Controls.Add($label)
        $Page.NextDisabled = $true
        return
    }
    $rows = @(Get-SetupRequirements -Environment $State.Env -Mode $State.Mode -AccessMode $State.Access.Mode)
    $used = Add-PageRequirementRows $Content $rows $width
    if ($used -gt $Content.ClientSize.Height) {
        # More trouble than fits: lay the rows out again beside a scroll bar.
        foreach ($control in @($Content.Controls)) { $Content.Controls.Remove($control); $control.Dispose() }
        $Content.AutoScroll = $true
        $null = Add-PageRequirementRows $Content $rows ($width - [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth - (S 4))
    }
    $again = New-UiButton -Text (T 'requirements.again') -Kind 'Secondary' -Glyph 0xE72C -Height 32
    $again.Add_Click({ Start-SetupRecheck })
    $Page.HeaderControl = $again
    $errors = @($rows | Where-Object { $_.Status -eq 'error' })
    $fixes = @($rows | Where-Object { $_.Status -eq 'fix' })
    if ($errors.Count -gt 0) { Set-SetupMessage (T 'requirements.blocked') 'error' }
    elseif (@($rows | Where-Object { $_.Status -eq 'warn' }).Count -gt 0) { Set-SetupMessage (T 'requirements.warnings') 'info' }
    elseif ($fixes.Count -gt 0) { Set-SetupMessage (T 'requirements.fixes') 'info' }
    else { Set-SetupMessage (T 'requirements.ready') 'ok' }
    $Page.NextDisabled = ($errors.Count -gt 0)
}

function Start-SetupRecheck {
    $state = $script:Ui.State
    if ($script:Ui.Job -or $script:Ui.Preview) { return }
    $state.Checking = $true
    Show-SetupPage $script:Ui.Index
    Start-SetupJob -Kind 'detect' -OnDone 'Complete-SetupRecheck' -Arguments @{
        SourceRoot = $state.SourceRoot; TargetRoot = $state.TargetRoot; FfmpegHint = $state.FfmpegPath; AssumeFresh = [bool] $state.AssumeFresh }
}

function Complete-SetupRecheck {
    param($Finished)
    $state = $script:Ui.State
    $state.Checking = $false
    if ($Finished.Error) { Show-SetupPage $script:Ui.Index; Set-SetupMessage ([string] $Finished.Error); return }
    Set-SetupEnvironment $state $Finished.Result
    Show-SetupPage $script:Ui.Index
}

function Invoke-SetupRequirementAction {
    param([string] $Action)
    if ($script:Ui.Preview) { return }
    $state = $script:Ui.State
    switch ($Action) {
        'open-wamp'     { Open-SetupTarget $script:SetupNames.UrlWamp }
        'open-vcredist' { Open-SetupTarget $script:SetupNames.UrlVcRedist }
        'open-python'   { Open-SetupTarget $script:SetupNames.UrlPython }
        'open-ffmpeg'   { Open-SetupTarget $script:SetupNames.UrlFfmpeg }
        'winget-python' { Start-SetupWinget $script:SetupNames.WingetPython }
        'winget-ffmpeg' { Start-SetupWinget $script:SetupNames.WingetFfmpeg }
        'open-node'     { Open-SetupTarget $script:SetupNames.UrlNode }
        'winget-node'   { Start-SetupWinget $script:SetupNames.WingetNode }
        'browse-ffmpeg' {
            $dialog = New-Object System.Windows.Forms.OpenFileDialog
            $dialog.Filter = 'ffmpeg.exe|ffmpeg.exe'
            $dialog.Title = T 'requirements.ffmpeg.pick'
            if ($dialog.ShowDialog($script:Ui.Form) -eq 'OK') {
                $tested = Test-SetupFfmpeg $dialog.FileName
                if (-not $tested.Found) { Set-SetupMessage (T 'requirements.ffmpeg.bad' $dialog.FileName); return }
                $state.FfmpegPath = $dialog.FileName
                $state.Env.Ffmpeg = $tested
                Show-SetupPage $script:Ui.Index
            }
        }
        'start-services' {
            if ($script:SetupContext.DryRun) { Set-SetupMessage (T 'requirements.dryRunAction') 'info'; return }
            try {
                foreach ($name in @($state.Env.Database.Service.Name, $state.Env.Wamp.Apache.Service.Name)) {
                    if ($name -and (Get-Service -Name $name -ErrorAction Stop).Status -ne 'Running') { Start-Service -Name $name -ErrorAction Stop }
                }
            } catch { Set-SetupMessage ([string] $_.Exception.Message); return }
            Start-SetupRecheck
        }
    }
}

function Start-SetupWinget {
    <# The user's own choice, in a window of its own: winget shows its licence prompts and progress there. #>
    param([string] $Package)
    if ($script:SetupContext.DryRun) { Set-SetupMessage (T 'requirements.dryRunAction') 'info'; return }
    if ($Package -notmatch '^[A-Za-z0-9.\-]+$') { return }
    # The window waits for a key and closes. Characters cmd would act on are dropped.
    $done = (T 'requirements.winget.done') -replace '[&|<>^()%!"]', ''
    $arguments = "/c winget install --exact --id $Package --source winget & echo. & echo $done & pause"
    Start-Process -FilePath $env:ComSpec -ArgumentList $arguments
    Set-SetupMessage (T 'requirements.winget.started') 'info'
}

function Build-PageLocation {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $fresh = New-UiOption -Title (T 'location.new.title') -Description (T 'location.new.text' $State.SourceRoot) -Width $width -Badge (T 'badge.recommended') -Checked (-not $State.InPlace)
    [void] (Add-UiStack $stack $fresh -Gap 8)
    $path = New-UiTextBox -Text $(if ($State.TypedRoot) { $State.TypedRoot } elseif ($State.InPlace) { Get-SetupDefaultRoot } else { $State.TargetRoot }) -Width ($width - (S 44) - (S 130))
    $browse = New-UiButton -Text (T 'button.browse') -Kind 'Secondary' -Width 116 -Height 30
    $browse.Add_Click({ Select-SetupFolder $script:Ui.Page.Controls.Path })
    Add-UiRow $stack @($path, $browse) -Gap 6 -Spacing 10 -Indent (S 44)
    $harden = New-UiCheck -Text (T 'location.harden') -Checked ([bool] $State.Options.HardenFolder) -Width ($width - (S 44))
    [void] (Add-UiStack $stack $harden -Gap 16 -Indent (S 44))
    $inPlace = New-UiOption -Title (T 'location.inPlace.title') -Description (T 'location.inPlace.text' $State.SourceRoot) -Width $width -Checked ([bool] $State.InPlace)
    [void] (Add-UiStack $stack $inPlace -Gap 16)
    $fresh.Add_CheckedChanged({ if ($this.Checked) { $script:Ui.Page.Controls.InPlace.Checked = $false }; Update-PageLocation })
    $inPlace.Add_CheckedChanged({ if ($this.Checked) { $script:Ui.Page.Controls.Fresh.Checked = $false }; Update-PageLocation })
    $disk = $State.Env.Disk
    $free = New-UiLabel -Text (T 'location.free' $disk.Drive ([Math]::Round($disk.FreeBytes / 1GB, 1))) -Width $width -Font 'Small' -Color 'Muted'
    [void] (Add-UiStack $stack $free -Gap 10)
    [void] (Add-UiStack $stack (New-UiNotice -Text (T 'location.note') -Kind 'info' -Width $width))
    $path.Add_TextChanged({ Update-PageLocationDisk })
    $Page.Controls = @{ Fresh = $fresh; InPlace = $inPlace; Path = $path; Browse = $browse; Harden = $harden; Free = $free }
    $Page.Validate = 'Test-PageLocation'
    $Page.Leave = 'Leave-PageLocation'
    $Page.Keep = 'Keep-PageLocation'
    Update-PageLocation
}

function Update-PageLocation {
    $controls = $script:Ui.Page.Controls
    if (-not $controls.Path) { return }
    $new = [bool] $controls.Fresh.Checked
    $controls.Path.Enabled = $new; $controls.Browse.Enabled = $new; $controls.Harden.Enabled = $new
    Update-PageLocationDisk
}

function Update-PageLocationDisk {
    <# The free space of the drive that is chosen, not of the one the page opened with. #>
    $controls = $script:Ui.Page.Controls
    if (-not $controls.Free -or $script:Ui.Preview) { return }
    $path = if ($controls.InPlace.Checked) { [string] $script:Ui.State.SourceRoot } else { $controls.Path.Text.Trim() }
    $disk = if ($path -match '^[A-Za-z]:\\') { Get-SetupDisk $path } else { $null }
    $controls.Free.Text = if ($disk -and $disk.Ready) { T 'location.free' $disk.Drive ([Math]::Round($disk.FreeBytes / 1GB, 1)) } else { '' }
}

function Select-SetupFolder {
    param($TextBox)
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.ShowNewFolderButton = $true
    if ($TextBox.Text -and (Test-Path -LiteralPath $TextBox.Text)) { $dialog.SelectedPath = $TextBox.Text }
    if ($dialog.ShowDialog($script:Ui.Form) -eq 'OK') { $TextBox.Text = $dialog.SelectedPath }
}

function Test-PageLocation {
    param($State, $Page)
    $controls = $Page.Controls
    # The folder this installation has already begun to fill is not somebody else's.
    $resume = if ($State.ResumeRoot) { [string] $State.ResumeRoot } else { [string] $State.Results.CopiedTo }
    if ($controls.InPlace.Checked) { return @(Test-SetupTargetFolder -Path $State.SourceRoot -SourceRoot $State.SourceRoot -Wamp $State.Env.Wamp -ResumeRoot $resume) }
    if (-not $controls.Fresh.Checked) { return @((T 'location.error.choose')) }
    return @(Test-SetupTargetFolder -Path $controls.Path.Text -SourceRoot $State.SourceRoot -Wamp $State.Env.Wamp -ResumeRoot $resume)
}

function Keep-PageLocation {
    param($State, $Page)
    $controls = $Page.Controls
    $State.InPlace = [bool] $controls.InPlace.Checked
    # As typed, unchecked: the folder itself changes only with Next.
    $State.TypedRoot = [string] $controls.Path.Text
    $State.Options.HardenFolder = [bool] $controls.Harden.Checked
}

function Leave-PageLocation {
    param($State, $Page)
    $controls = $Page.Controls
    $State.InPlace = [bool] $controls.InPlace.Checked
    $State.TypedRoot = $null
    $State.TargetRoot = if ($State.InPlace) { $State.SourceRoot } else { [System.IO.Path]::GetFullPath($controls.Path.Text.Trim()).TrimEnd('\') }
    $State.Options.HardenFolder = ([bool] $controls.Harden.Checked -and -not $State.InPlace)
    $State.Env.Disk = Get-SetupDisk $State.TargetRoot
}
