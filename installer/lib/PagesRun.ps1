<#
    The last pages of every flow: the summary, the progress and the end.
    Each page fills the content panel from the state and nothing else, so -Preview draws it too. What it remembers lives in $Page,
    what it decides goes into $State on Next.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

function Build-PageSummary {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $options = @()
    if ($State.Flow -eq 'install') {
        $options += , @('AutoStartServices', (T 'summary.option.services'))
        $options += , @('StartScan', (T 'summary.option.scan'))
        if (@($State.Roots | Where-Object { $_.Kind -ne 'music' }).Count -gt 0) { $options += , @('TitleLookup', (T 'summary.option.titles')) }
    }
    if ($State.Flow -eq 'update' -and -not $State.InPlace) { $options += , @('KeepPrevious', (T 'summary.option.previous' $State.Env.Existing.Version)) }
    if (@('install', 'folders', 'update', 'repair') -contains $State.Flow -and $State.Env.LongPaths -eq $false) { $options += , @('LongPaths', (T 'summary.option.longPaths')) }
    $generic = @($State.Env.Firewall.Generic | Where-Object { $_.Enabled })
    $rulesChange = (@('install', 'access') -contains $State.Flow -or ($State.Flow -eq 'repair' -and $State.SavedState -and $State.SavedState.access))
    if ($rulesChange -and $generic.Count -gt 0 -and @('vps', 'lan') -contains $State.Access.Mode) {
        $options += , @('DisableGenericRules', (T 'summary.option.generic' $generic.Count))
    }
    $blocking = @($State.Env.Firewall.Blocking | Where-Object { $_ -and $_.Enabled })
    if ($rulesChange -and $blocking.Count -gt 0 -and $State.Access.Mode -ne 'local') {
        $options += , @('UnblockApache', (T 'summary.option.unblock' $blocking.Count))
    }
    $optionsHeight = 0
    $checks = @{}
    foreach ($option in $options) {
        $check = New-UiCheck -Text ([string] $option[1]) -Checked ([bool] $State.Options[$option[0]]) -Width $width
        $check.Tag = [string] $option[0]
        $check.Add_CheckedChanged({ $script:Ui.State.Options[[string] $this.Tag] = [bool] $this.Checked; Update-PageSummary })
        $checks[$option[0]] = $check
        $optionsHeight += $check.Height + (S 4)
    }
    $listHeight = $Content.ClientSize.Height - $optionsHeight - $(if ($options.Count -gt 0) { S 10 } else { 0 })
    $card = New-UiCard -Width $width -Height $listHeight
    $card.Location = New-UiPoint 0 0
    $Content.Controls.Add($card)
    $list = New-Object System.Windows.Forms.Panel
    $list.BackColor = Get-UiColor 'Window'
    $list.Location = New-UiPoint 2 2
    $list.Size = New-UiSize ($width - 4) ($listHeight - 4)
    $list.AutoScroll = $true
    $card.Controls.Add($list)
    $y = $listHeight + (S 10)
    foreach ($option in $options) {
        $check = $checks[$option[0]]
        $check.Location = New-UiPoint 0 $y
        $Content.Controls.Add($check)
        $y += $check.Height + (S 4)
    }
    $Page.Controls = @{ List = $list }
    $Page.NextText = if ($State.Flow -eq 'back') { T 'summary.go.back' $State.Env.Existing.Previous.Version } else { T ('summary.go.' + $State.Flow) }
    if ($State.Flow -eq 'uninstall') { $Page.NextKind = 'Danger' }
    $Page.Leave = 'Leave-PageSummary'
    Update-PageSummary
}

function Update-PageSummary {
    $page = $script:Ui.Page
    $state = $script:Ui.State
    $list = $page.Controls.List
    $list.SuspendLayout()
    foreach ($control in @($list.Controls)) { $list.Controls.Remove($control); $control.Dispose() }
    $width = $list.ClientSize.Width - (S 34)
    $plan = @(Get-SetupPlan $state)
    $y = S 10
    $number = 0
    foreach ($step in $plan) {
        $number++
        $mark = New-UiLabel -Text "$number." -Width (S 28) -Font 'Strong' -Color 'Accent'
        $mark.Location = New-UiPoint (S 14) $y
        $list.Controls.Add($mark)
        $title = New-UiLabel -Text ([string] $step.Title) -Width ($width - (S 30)) -Font 'Strong'
        $title.Location = New-UiPoint (S 44) $y
        $list.Controls.Add($title)
        $y += $title.Height + (S 1)
        foreach ($detail in @($step.Details)) {
            if (-not $detail) { continue }
            $line = New-UiLabel -Text ([string] $detail) -Width ($width - (S 30)) -Font 'Small' -Color 'Muted'
            $line.Location = New-UiPoint (S 44) $y
            $list.Controls.Add($line)
            $y += $line.Height
        }
        $y += S 9
    }
    $spacer = New-Object System.Windows.Forms.Panel
    $spacer.Location = New-UiPoint 0 $y
    $spacer.Size = New-UiSize 1 (S 4)
    $list.Controls.Add($spacer)
    $list.ResumeLayout()
}

function Leave-PageSummary {
    param($State, $Page)
    $State.Plan = @(Get-SetupPlan $State)
    if ($State.Flow -eq 'uninstall') {
        if ((Show-UiMessage (T 'uninstall.lastQuestion') 'YesNo' 'Warning') -ne 'Yes') { return $false }
    }
    $State.PlanResult = $null
    return $true
}

function Build-PageProgress {
    param($State, $Content, $Page)
    $Page.CloseText = T 'close.afterRun'
    $width = $Content.ClientSize.Width
    $height = $Content.ClientSize.Height
    $plan = @($State.Plan)
    $status = New-UiLabel -Text (T 'progress.starting') -Width $width -Font 'Strong'
    $status.AutoEllipsis = $true
    $status.Location = New-UiPoint 0 0
    $Content.Controls.Add($status)
    $bar = New-Object TryHackX.Setup.ThinProgress
    $bar.Location = New-UiPoint 0 (S 26)
    $bar.Size = New-UiSize $width (S 7)
    $bar.BackColor = Get-UiColor 'Window'
    $Content.Controls.Add($bar)

    $top = S 46
    $buttonsHeight = S 40
    $paneHeight = $height - $top - $buttonsHeight
    $stepsWidth = S 290
    $steps = New-UiCard -Width $stepsWidth -Height $paneHeight -Fill 'Surface'
    $steps.Location = New-UiPoint 0 $top
    $Content.Controls.Add($steps)
    $stepsInner = New-Object System.Windows.Forms.Panel
    $stepsInner.BackColor = Get-UiColor 'Surface'
    $stepsInner.Location = New-UiPoint 2 (S 6)
    $stepsInner.Size = New-UiSize ($stepsWidth - 4) ($paneHeight - (S 12))
    $stepsInner.AutoScroll = $true
    $steps.Controls.Add($stepsInner)
    $glyphs = @{}
    $labels = @{}
    $rowHeight = S 25
    $y = 0
    foreach ($step in $plan) {
        $glyph = New-UiStatus 'Pending' 16
        $glyph.BackColor = Get-UiColor 'Surface'
        $glyph.Location = New-UiPoint (S 10) ($y + [int] (($rowHeight - $glyph.Height) / 2))
        $stepsInner.Controls.Add($glyph)
        $label = New-Object System.Windows.Forms.Label
        $label.UseMnemonic = $false
        $label.Font = $script:Ui.Fonts.Small
        $label.ForeColor = Get-UiColor 'Muted'
        $label.BackColor = Get-UiColor 'Surface'
        $label.AutoEllipsis = $true
        $label.Text = [string] $step.Title
        $label.TextAlign = 'MiddleLeft'
        $label.Location = New-UiPoint (S 34) $y
        $label.Size = New-UiSize ($stepsWidth - (S 62)) $rowHeight
        $stepsInner.Controls.Add($label)
        $glyphs[[string] $step.Id] = $glyph
        $labels[[string] $step.Id] = $label
        $y += $rowHeight
    }

    $log = New-Object System.Windows.Forms.TextBox
    $log.Multiline = $true
    $log.ReadOnly = $true
    $log.ScrollBars = 'Vertical'
    $log.WordWrap = $true
    $log.BorderStyle = 'FixedSingle'
    $log.BackColor = Get-UiColor 'Window'
    $log.ForeColor = Get-UiColor 'Text'
    $log.Font = $script:Ui.Fonts.Mono
    $log.Location = New-UiPoint ($stepsWidth + (S 12)) $top
    $log.Size = New-UiSize ($width - $stepsWidth - (S 12)) $paneHeight
    $log.TabStop = $false
    $Content.Controls.Add($log)

    $save = New-UiButton -Text (T 'progress.save') -Kind 'Ghost' -Glyph 0xE74E -Height 30
    $save.Font = $script:Ui.Fonts.Small
    $save.Location = New-UiPoint ($width - $save.Width) ($height - (S 32))
    $save.Add_Click({ Save-SetupLog })
    $Content.Controls.Add($save)
    $retry = New-UiButton -Text (T 'progress.retry') -Kind 'Secondary' -Glyph 0xE72C -Height 30
    $retry.Location = New-UiPoint 0 ($height - (S 32))
    $retry.Visible = $false
    $retry.Add_Click({ Start-PagePlan })
    $Content.Controls.Add($retry)
    $box = New-Object TryHackX.Setup.Surface
    $box.Fill = Get-UiColor 'DangerSoft'
    $box.AccentBar = Get-UiColor 'Danger'
    $box.Radius = S 6
    $box.BackColor = Get-UiColor 'Window'
    $box.Visible = $false
    $problem = New-Object System.Windows.Forms.TextBox
    $problem.Multiline = $true
    $problem.ReadOnly = $true
    $problem.BorderStyle = 'None'
    $problem.BackColor = Get-UiColor 'DangerSoft'
    $problem.ForeColor = Get-UiColor 'Text'
    $problem.Font = $script:Ui.Fonts.Small
    $problem.AccessibleName = T 'progress.failed'
    $problem.Location = New-UiPoint (S 16) (S 9)
    $box.Controls.Add($problem)
    $Content.Controls.Add($box)

    $Page.Controls = @{ Status = $status; Bar = $bar; Glyphs = $glyphs; Labels = $labels; Log = $log; Retry = $retry; Steps = $stepsInner
        StepsCard = $steps; Box = $box; Problem = $problem }
    $Page.PaneHeight = $paneHeight
    $Page.OnStep = 'Update-PageProgressStep'
    $Page.Enter = 'Enter-PageProgress'
    $Page.NextDisabled = $true
    $Page.BackDisabled = $true
    $Page.Leave = 'Leave-PageProgress'
    if ($State.PreviewProgress) { Show-PageProgressSample $State.PreviewProgress }
}

function Show-PageProgressProblem {
    <# The whole reason, readable and selectable, between the panes and the buttons. Empty takes it away. #>
    param([string] $Text)
    $page = $script:Ui.Page
    $controls = $page.Controls
    $used = 0
    $controls.Problem.Text = $Text -replace '\r?\n', [Environment]::NewLine
    $controls.Box.Visible = [bool] $Text
    if ($Text) {
        $width = $script:Ui.Content.ClientSize.Width
        $textWidth = $width - (S 30)
        $flags = [System.Windows.Forms.TextFormatFlags] 'WordBreak, NoPrefix, TextBoxControl'
        $wanted = [System.Windows.Forms.TextRenderer]::MeasureText($controls.Problem.Text, $controls.Problem.Font, (New-UiSize ($textWidth - (S 4)) 100000), $flags).Height
        $shown = [Math]::Min($wanted, (S 112))
        $controls.Problem.ScrollBars = if ($wanted -gt $shown) { 'Vertical' } else { 'None' }
        $controls.Problem.Size = New-UiSize $textWidth $shown
        $controls.Box.Size = New-UiSize $width ($shown + (S 18))
        $used = $controls.Box.Height + (S 8)
        $controls.Box.Location = New-UiPoint 0 ($controls.StepsCard.Top + $page.PaneHeight - $controls.Box.Height)
    }
    $controls.Log.Height = $page.PaneHeight - $used
    $controls.StepsCard.Height = $page.PaneHeight - $used
    $controls.Steps.Height = $page.PaneHeight - $used - (S 12)
}

function Show-PageProgressSample {
    <# -Preview only: paints a run that is half way, or one that has just failed. #>
    param([hashtable] $Sample)
    $page = $script:Ui.Page
    $plan = @($script:Ui.State.Plan)
    $index = 0
    foreach ($step in $plan) {
        $index++
        $status = if ($index -lt $Sample.At) { 'done' } elseif ($index -eq $Sample.At) { $(if ($Sample.Failed) { 'failed' } else { 'running' }) } else { 'pending' }
        if ($status -ne 'pending') { Update-PageProgressStep @{ Id = $step.Id; Status = $status; Index = $index; Count = $plan.Count } }
    }
    foreach ($line in @($Sample.Log)) { $page.Controls.Log.AppendText($line + [Environment]::NewLine) }
    if ($Sample.Failed) {
        $script:Ui.Title.Text = T 'progress.failedTitle'
        $page.Controls.Status.Text = T 'progress.failed'
        $page.Controls.Bar.BarColor = Get-UiColor 'Danger'
        $page.Controls.Retry.Visible = $true
        Show-PageProgressProblem ([string] $Sample.Error)
        $page.BackDisabled = $false
    }
}

function Enter-PageProgress {
    param($State, $Page)
    if (-not $State.PlanResult) { Start-PagePlan }
}

function Start-PagePlan {
    $state = $script:Ui.State
    $page = $script:Ui.Page
    if ($script:Ui.Job) { return }
    $state.PlanStarted = $true
    $script:Ui.Title.Text = T 'page.progress.title'
    $page.Controls.Retry.Visible = $false
    Show-PageProgressProblem ''
    $page.NextDisabled = $true; $page.BackDisabled = $true
    foreach ($glyph in $page.Controls.Glyphs.Values) { $glyph.Kind = [TryHackX.Setup.StatusKind]::Pending }
    $page.Controls.Bar.Value = 0
    $page.Controls.Bar.BarColor = Get-UiColor 'Accent'
    Start-SetupJob -Kind 'plan' -OnDone 'Complete-PagePlan' -Arguments @{ State = $state; Plan = @($state.Plan) }
}

function Update-PageProgressStep {
    param($Message)
    $controls = $script:Ui.Page.Controls
    $id = [string] $Message.Id
    $glyph = $controls.Glyphs[$id]
    if (-not $glyph) { return }
    $glyph.Kind = [TryHackX.Setup.StatusKind] (ConvertTo-UiStatusKind ([string] $Message.Status))
    $label = $controls.Labels[$id]
    $label.ForeColor = if ($Message.Status -eq 'failed') { Get-UiColor 'Danger' } else { Get-UiColor 'Text' }
    $label.Font = if ($Message.Status -eq 'running') { $script:Ui.Fonts.Strong } else { $script:Ui.Fonts.Small }
    $completed = if ($Message.Status -eq 'done') { [int] $Message.Index } else { [int] $Message.Index - 1 }
    $controls.Bar.Value = [int] (100 * $completed / [Math]::Max(1, [int] $Message.Count))
    if ($Message.Status -eq 'running') {
        $controls.Status.Text = T 'progress.step' $Message.Index $Message.Count $label.Text
        $controls.Steps.ScrollControlIntoView($label)
    }
}

function Complete-PagePlan {
    param($Finished)
    $state = $script:Ui.State
    $page = $script:Ui.Page
    $controls = $page.Controls
    $result = if ($Finished.Error) { @{ Ok = $false; Error = [string] $Finished.Error } } else { $Finished.Result }
    $state.PlanResult = $result
    if ($result.Ok) {
        $controls.Bar.Value = 100
        $controls.Bar.BarColor = Get-UiColor 'Success'
        $script:Ui.Title.Text = T 'progress.doneTitle'
        $controls.Status.Text = if ($script:SetupContext.DryRun) { T 'progress.doneDry' } else { T 'progress.done' }
        $page.NextDisabled = $false
        Set-SetupBusy $false
        return
    }
    $controls.Bar.BarColor = Get-UiColor 'Danger'
    $script:Ui.Title.Text = T 'progress.failedTitle'
    $controls.Status.Text = T 'progress.failed'
    Show-PageProgressProblem ([string] $result.Error + $(if ($result.ServiceStopped) { "`n" + (T 'progress.serviceStopped') } else { '' }))
    $controls.Retry.Visible = $true
    $state.PlanResult = $null
    $page.BackDisabled = $false
    Set-SetupBusy $false
}

function Leave-PageProgress {
    param($State, $Page)
    if (-not $State.PlanResult -or -not $State.PlanResult.Ok) { return $false }
    return $true
}

function Save-SetupLog {
    $dialog = New-Object System.Windows.Forms.SaveFileDialog
    $dialog.Filter = 'Log (*.log)|*.log|Text (*.txt)|*.txt'
    $dialog.FileName = 'tryhackx-media-setup-' + (Get-SetupStamp) + '.log'
    if ($dialog.ShowDialog($script:Ui.Form) -ne 'OK') { return }
    # The lines were redacted when they were written; nothing is added here.
    [System.IO.File]::WriteAllLines($dialog.FileName, [string[]] @($script:Ui.LogLines), (New-Object System.Text.UTF8Encoding $false))
}

function Build-PageFinish {
    param($State, $Content, $Page)
    $width = $Content.ClientSize.Width
    $stack = New-UiStack $Content 0 (S 2) $width
    $Page.HideBack = $true
    $Page.ConfirmClose = $false
    $dry = [bool] $script:SetupContext.DryRun
    $failures = @($State.Results.Errors | Where-Object { $_ })
    $warnings = @($State.Results.Warnings | Where-Object { $_ })
    $mark = 'Ok'
    $headline = T ('finish.headline.' + $State.Flow)
    if ($dry) {
        $mark = 'Info'
        $headline = T 'finish.dry'
        $script:Ui.Subtitle.Text = T 'finish.subtitle.dry'
    } elseif ($failures.Count + $warnings.Count -gt 0) {
        $mark = if ($failures.Count -gt 0) { 'Error' } else { 'Warning' }
        $headline = T 'finish.attention'
        $script:Ui.Subtitle.Text = T 'finish.subtitle.attention'
    }
    $title = New-UiLabel -Text $headline -Width ($width - (S 44)) -Font 'Heading'
    Add-UiRow $stack @((New-UiStatus $mark 26), $title) -Gap 14 -Spacing 12
    if ($failures.Count -gt 0) { [void] (Add-UiStack $stack (New-UiNotice -Text ($failures -join "`n") -Kind 'error' -Width $width) -Gap 12) }
    if ($warnings.Count -gt 0) { [void] (Add-UiStack $stack (New-UiNotice -Text (($warnings | Select-Object -First 3) -join "`n") -Kind 'warn' -Width $width) -Gap 12) }

    $serves = (@('uninstall', 'cleanup') -notcontains $State.Flow -and -not $dry)
    if ($serves) {
        [void] (Add-UiStack $stack (New-UiLabel -Text (T 'finish.addresses') -Width $width -Font 'Small' -Color 'Muted') -Gap 4)
        foreach ($address in @(Get-SetupAddresses $State)) {
            $label = New-UiLabel -Text ([string] $address.Label) -Width (S 190)
            $link = New-Object System.Windows.Forms.LinkLabel
            $link.Font = $script:Ui.Fonts.Strong
            $link.LinkColor = Get-UiColor 'Accent'
            $link.AutoSize = $true
            $link.Text = [string] $address.Url
            $link.Tag = [string] $address.Url
            $link.Add_LinkClicked({ Open-SetupTarget ([string] $this.Tag) })
            Add-UiRow $stack @($label, $link) -Gap 4 -Spacing 6
        }
        $stack.Y += S 8
    }
    $buttons = @()
    if ($serves) {
        $open = New-UiButton -Text (T 'finish.open') -Kind 'Secondary' -Glyph 0xE774 -Height 32
        $open.Add_Click({ Open-SetupTarget 'http://localhost/' })
        $buttons += $open
    }
    $bundle = if ($State.Results) { [string] $State.Results.BundleDir } else { '' }
    if ($State.Access.Mode -eq 'vps' -and $bundle -and -not $dry -and @('install', 'access') -contains $State.Flow) {
        $folder = New-UiButton -Text (T 'finish.bundle') -Kind 'Secondary' -Glyph 0xED25 -Height 32
        $folder.Tag = $bundle
        $folder.Add_Click({ if (Test-Path -LiteralPath ([string] $this.Tag)) { Open-SetupTarget ([string] $this.Tag) } })
        $buttons += $folder
        $guideFile = [string] $State.Results.GuideFile
        if ($guideFile) {
            $guide = New-UiButton -Text (T 'finish.guide') -Kind 'Secondary' -Glyph 0xE8A5 -Height 32
            $guide.Tag = $guideFile
            $guide.Add_Click({ if (Test-Path -LiteralPath ([string] $this.Tag)) { Open-SetupTarget ([string] $this.Tag) } })
            $buttons += $guide
        }
    }
    if ($buttons.Count -gt 0) { Add-UiRow $stack $buttons -Gap 14 -Spacing 10 }

    $notes = @()
    if ($State.Flow -eq 'install' -or $State.Flow -eq 'access') {
        switch ($State.Access.Mode) {
            'vps'    { $notes += (T 'finish.next.vps' $bundle) }
            'direct' { $notes += (T 'finish.next.direct' $(if ($State.Env.Lan.Address) { $State.Env.Lan.Address } else { T 'address.unknown' })) }
            'lan'    { $notes += (T 'finish.next.lan') }
        }
    }
    if ($State.Flow -eq 'install') {
        if ($State.Results -and $State.Results.ScanStarted) { $notes += (T 'finish.scan') }
        $notes += (T 'finish.signIn' $State.Admin.Username)
        $notes += (T 'finish.later')
    } elseif ($State.Flow -eq 'uninstall') {
        $notes += (T 'finish.uninstalled' $State.TargetRoot)
        $copies = @(Get-SetupDatabaseCopies $State).Count
        if ($copies -gt 0) { $notes += (T 'finish.copiesStay' $copies (Join-Path $State.TargetRoot 'backups\database')) }
    } elseif ($State.Flow -eq 'folders' -and $State.Results -and $State.Results.ScanStarted) {
        $notes += (T 'finish.scan')
    }
    if ($notes.Count -gt 0 -and -not $dry) { Add-UiBullets $stack $notes -Gap 7 }
    if ($State.Mode -eq 'maintain' -and $State.Flow -ne 'uninstall') {
        $Page.NextText = T 'button.backToStatus'
        $Page.Finish = 'Complete-MaintainFlow'
        $Page.CancelText = T 'button.close'
    } elseif ($State.Flow -eq 'cleanup') {
        # What was in the way is gone: the wizard looks at the computer again and offers to install.
        $Page.NextText = T 'button.next'
        $Page.Finish = 'Complete-MaintainFlow'
        $Page.CancelText = T 'button.close'
    } else {
        $Page.NextText = T 'button.finish'
        $Page.HideCancel = $true
    }
}
