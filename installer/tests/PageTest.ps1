<#
.SYNOPSIS
    The pages of the wizard with somebody pressing their buttons - the window is drawn off the screen.

.DESCRIPTION
    Run by tests\test_installer_wizard.py (and by hand:
    powershell -NoProfile -STA -ExecutionPolicy Bypass -File installer\tests\PageTest.ps1).

    The pages, the buttons and the fields are the real ones. Work that would run in the background
    (looking at the machine, asking the database, a plan) answers at once with what a test put into
    $script:Answers, and a message box is answered from $script:Replies.

    The exit code is the number of failed checks. Keep this file pure ASCII.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$InstallerDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent $InstallerDir
. (Join-Path $InstallerDir 'lib\Load.ps1') -Part 'steps', 'state', 'window', 'preview'
. (Join-Path $PSScriptRoot 'Imitation.ps1')
$script:Failures = New-Object System.Collections.ArrayList
$script:Checks = 0
$script:Answers = @{}
$script:Replies = New-Object System.Collections.Queue
$script:Asked = New-Object System.Collections.ArrayList

function Start-SetupJob { param([string] $Kind, [hashtable] $Arguments, [string] $OnDone) $null = & $OnDone $script:Answers[$Kind] }
function Show-UiMessage {
    param([string] $Text, [string] $Buttons = 'OK', [string] $Icon = 'Information')
    [void] $script:Asked.Add($Text)
    if ($script:Replies.Count -gt 0) { return $script:Replies.Dequeue() }
    return $(if ($Buttons -eq 'OK') { 'OK' } else { 'No' })
}
function Set-SetupRootIds { param([hashtable] $State) foreach ($root in $State.Roots) { if (-not $root.Id) { $root.Id = [System.IO.Path]::GetFileName($root.Path).ToLowerInvariant() } } }

Initialize-SetupContext -InstallerDir $InstallerDir -Language 'en' -DryRun $true
Initialize-SetupUi -Scale 1
$form = New-SetupWindow
$form.StartPosition = 'Manual'
$form.Location = New-UiPoint -32000 -32000
$form.ShowInTaskbar = $false
$form.Show()

function Open-Page {
    <# A fresh wizard standing on one page. #>
    param([string] $Flow, [string] $Id, [scriptblock] $Arrange = $null)
    $script:Asked.Clear(); $script:Replies.Clear()
    $state = New-SetupSampleState -SourceRoot $Repo
    $state.Flow = $Flow
    if ($Arrange) { & $Arrange $state }
    $state.Flow = $Flow
    $script:Ui.State = $state
    $script:Ui.Flow = @(Get-SetupFlowPages $Flow)
    Show-SetupPage ([array]::IndexOf(@($script:Ui.Flow | ForEach-Object { $_.Id }), $Id))
    return $state
}
function Get-Here { return [string] $script:Ui.Page.Id }
function Get-Fields { return $script:Ui.Page.Controls }

# -- the database page ----------------------------------------------------------------------------------
$found = @{ Ok = $true; Message = ''; Version = '8.4.7'; CanCreate = $true; DatabaseExists = $true; Tables = 48; UserExists = $true }
$empty = @{ Ok = $true; Message = ''; Version = '8.4.7'; CanCreate = $true; DatabaseExists = $false; Tables = 0; UserExists = $false }
$untested = { param($s) $s.Database.Tested = $false; $s.Database.Test = $null }
$null = Open-Page 'install' 'database' $untested
$script:Answers['dbtest'] = @{ Result = $found }
Move-SetupPage 1
Check 'database: a name that is taken is shown before the next page' ((Get-Here) -eq 'database' -and $script:Ui.Message.Text -match 'once more')
Move-SetupPage 1
Check 'database: the second press goes on' ((Get-Here) -eq 'media')
$null = Open-Page 'install' 'database' $untested
$script:Answers['dbtest'] = @{ Result = $empty }
Move-SetupPage 1
Check 'database: nothing taken, one press is enough' ((Get-Here) -eq 'media')
$null = Open-Page 'install' 'database' $untested
(Get-Fields).User.Text = 'root'
Move-SetupPage 1
Check 'database: root is no account for the application' ((Get-Here) -eq 'database' -and $script:Ui.Message.Text -match 'administrator')

# -- the uninstall page -----------------------------------------------------------------------------------
$installed = { param($s) Set-SetupSampleMaintain $s 'ok'; $s.Uninstall = @{ DropDatabase = $false; RemoveData = $false; RemoveConfig = $false; RemoveCopies = $false; ConfirmText = '' } }
$state = Open-Page 'uninstall' 'uninstall' $installed
$fields = Get-Fields
$fields.Drop.Checked = $true
Check 'uninstall: the configuration goes with the database' ($fields.Config.Checked -and -not $fields.Config.Enabled)
$fields.Drop.Checked = $false
Check 'uninstall: and is a choice again without it' (-not $fields.Config.Checked -and -not $fields.Config.Enabled)
$fields.Data.Checked = $true
$fields.Config.Checked = $true
$fields.Drop.Checked = $true
$fields.Drop.Checked = $false
Check 'uninstall: what was chosen by hand comes back' ($fields.Config.Checked -and $fields.Config.Enabled)
$null = Open-Page 'uninstall' 'uninstall' { param($s) & $installed $s; $s.SavedState.database.created_by_wizard = $false }
Check 'uninstall: a database the wizard found cannot be chosen' (-not (Get-Fields).Drop.Enabled)

# -- back, and forward again --------------------------------------------------------------------------------
$folders = @('Music', 'Films', 'Series', 'Photos') | ForEach-Object { $path = Join-Path ([System.IO.Path]::GetTempPath()) ("thx-pages-$PID\" + $_); New-Item -ItemType Directory -Path $path -Force | Out-Null; $path }
$state = Open-Page 'install' 'media' { param($s) $s.Roots = @() }
foreach ($folder in $folders) { [void] $script:Ui.Page.Rows.Add(@{ Id = ''; Path = $folder; Kind = 'mixed' }) }
Move-SetupPage -1
Move-SetupPage 1
Check 'back: the folders are still listed' ((Get-Here) -eq 'media' -and (@($script:Ui.Page.Rows | ForEach-Object { $_.Path }) -join '|') -eq ($folders -join '|'))
Move-SetupPage 1
Check 'media: and they are accepted' ((Get-Here) -eq 'access') $script:Ui.Message.Text
$script:Ui.Page.Cards['vps'].Checked = $true
(Get-Fields).Host.Text = 'media.example.org'
(Get-Fields).Vps.Text = '203.0.113.10'
Move-SetupPage -1
Move-SetupPage 1
Check 'back: the way in and its address stay' ($script:Ui.Page.Mode -eq 'vps' -and (Get-Fields).Host.Text -eq 'media.example.org' -and (Get-Fields).Vps.Text -eq '203.0.113.10')
$null = Open-Page 'install' 'admin'
$fields = Get-Fields
$fields.Username.Text = 'anna'; $fields.Password.Text = 'a-first-password'; $fields.Repeat.Text = 'a-second-password'
Move-SetupPage -1
$script:Ui.Index = 6; Show-SetupPage 6
Move-SetupPage 1
Check 'back: two different passwords come back as two' ((Get-Here) -eq 'admin' -and (Get-Fields).Username.Text -eq 'anna' -and $script:Ui.Message.Text -match 'identical|match|same|differ')
$null = Open-Page 'install' 'location'
(Get-Fields).Path.Text = 'D:\Somewhere\Else'
Move-SetupPage -1
Move-SetupPage 1
Check 'back: the typed folder stays' ((Get-Fields).Path.Text -eq 'D:\Somewhere\Else')
$state = Open-Page 'install' 'location' { param($s) $s.TargetRoot = $folders[0]; $s.Results = @{ CopiedTo = $folders[0] } }
[System.IO.File]::WriteAllText((Join-Path $folders[0] 'copied.txt'), 'x')
Move-SetupPage 1
Check 'location: a folder this window has begun to fill is accepted' ((Get-Here) -eq 'database') $script:Ui.Message.Text
Remove-Item -LiteralPath (Split-Path -Parent $folders[0]) -Recurse -Force

# -- the keyboard, and a screen reader --------------------------------------------------------------------------
$null = Open-Page 'install' 'access'
$cards = $script:Ui.Page.Cards
$takesEnter = [TryHackX.Setup.OptionCard].GetMethod('IsInputKey', [System.Reflection.BindingFlags] 'NonPublic, Instance')
$press = [TryHackX.Setup.OptionCard].GetMethod('OnKeyDown', [System.Reflection.BindingFlags] 'NonPublic, Instance')
$enter = [System.Windows.Forms.Keys]::Enter
Check 'keyboard: Enter on a card that is not chosen belongs to the card, on the chosen one to Next' ($takesEnter.Invoke($cards['vps'], @($enter)) -and -not $takesEnter.Invoke($cards['local'], @($enter)))
$null = $press.Invoke($cards['vps'], [object[]] @([System.Windows.Forms.KeyEventArgs]::new($enter)))
Check 'keyboard: and chooses it' ($cards['vps'].Checked -and -not $cards['local'].Checked -and $script:Ui.Page.Mode -eq 'vps')
$null = Open-Page 'install' 'media' { param($s) $s.Roots = @(@{ Id = ''; Path = 'E:\Music'; Kind = 'music' }, @{ Id = ''; Path = 'E:\Films'; Kind = 'movies' }) }
$named = @((Get-Fields).List.Controls | Where-Object { $_.TabStop -and $_ -isnot [System.Windows.Forms.Label] -and $_ -isnot [System.Windows.Forms.Panel] } | ForEach-Object { $_.AccessibilityObject.Name })
Check 'screen reader: every control of a row names its folder' ($named.Count -eq 6 -and @($named | Where-Object { $_ -match 'E:\\Music$' }).Count -eq 3 -and @($named | Where-Object { $_ -match 'E:\\Films$' }).Count -eq 3) ($named -join ' | ')

# -- the folder, its drive, and folders on the network --------------------------------------------------------
$null = Open-Page 'install' 'location'
(Get-Fields).Path.Text = 'C:\TryHackX\MediaServer'
$here = (Get-Fields).Free.Text
(Get-Fields).Path.Text = 'nowhere'
Check 'location: the free space is the one of the drive that is typed' ($here -match 'C:' -and (Get-Fields).Free.Text -eq '')
$share = '\\NAS\Films'
$realFolder = ${function:Test-SetupMediaFolder}
function Test-SetupMediaFolder { param([string] $Path, [string] $ProjectRoot, [string[]] $Others = @(), [switch] $Known) @{ Errors = @(); Warnings = @('a warning'); Network = $true } }
$null = Open-Page 'install' 'media' { param($s) $s.Roots = @(@{ Id = ''; Path = $share; Kind = 'movies' }) }
$script:SetupContext.DryRun = $false
$script:Answers['call'] = @{ Result = @($share) }
Move-SetupPage 1
Check 'network folder: nothing is tried without a question' ((Get-Here) -eq 'media' -and $script:Asked.Count -eq 1 -and $script:Ui.Message.Text -eq '')
$script:Replies.Enqueue('Yes')
Move-SetupPage 1
Check 'network folder: one the service cannot open stops here' ((Get-Here) -eq 'media' -and $script:Ui.Message.Text.Contains($share))
$script:Answers['call'] = @{ Result = $null }
$script:Replies.Enqueue('Yes')
Move-SetupPage 1
Check 'network folder: one it can open goes on, with no more questions' ((Get-Here) -eq 'access' -and $script:Asked.Count -eq 3) (@($script:Asked) -join ' | ')
$script:SetupContext.DryRun = $true
Set-Item -Path function:Test-SetupMediaFolder -Value $realFolder

# -- a certificate of one's own ----------------------------------------------------------------------------------
$state = Open-Page 'access' 'access' { param($s) & $installed $s; Set-SetupSampleAccess $s 'vps' }
$script:Ui.Page.Cards['direct'].Checked = $true
Check 'access: the certificate for the VPS is not offered for a domain' ((Get-Fields).Certificate.Text -eq '' -and (Get-Fields).Key.Text -eq '')
$realAccess = ${function:Test-SetupAccess}
function Test-SetupAccess { param([hashtable] $State, [hashtable] $Access) $Access.CertificateNames = @('other.example.org') }
(Get-Fields).Certificate.Text = 'C:\certs\chain.pem'; (Get-Fields).Key.Text = 'C:\certs\key.pem'
Move-SetupPage 1
Check 'access: a certificate made out to another name is questioned' ((Get-Here) -eq 'access' -and $script:Asked[0].Contains('other.example.org') -and $script:Asked[0].Contains('media.example.org'))
$script:Replies.Enqueue('Yes')
Move-SetupPage 1
Check 'access: and used when that is what is wanted' ((Get-Here) -eq 'summary')
Set-Item -Path function:Test-SetupAccess -Value $realAccess

# -- the status page and its actions --------------------------------------------------------------------------
$ways = @()
foreach ($flow in @('folders', 'access', 'admin', 'update', 'repair', 'uninstall')) {
    $null = Open-Page 'status' 'status' $installed
    Start-MaintainFlow $flow
    $there = Get-Here
    if (-not $script:Ui.Back.Visible -or $there -eq 'status') { $ways += "$flow has no way back"; continue }
    Move-SetupPage -1
    if ((Get-Here) -ne 'status') { $ways += "$flow does not return" }
}
Check 'actions: every one of the six can be left with Back' ($ways.Count -eq 0) ($ways -join '; ')
$state = Open-Page 'status' 'status' $installed
Start-MaintainFlow 'access'
$script:Ui.Page.Cards['lan'].Checked = $true
Move-SetupPage 1
Check 'actions: a change waits on the summary' ((Get-Here) -eq 'summary' -and $state.Access.Mode -eq 'lan') $script:Ui.Message.Text
$script:Ui.Cancel.PerformClick()
Check 'actions: Cancel returns too, and the state is the one of the server' ((Get-Here) -eq 'status' -and $state.Access.Mode -eq 'vps' -and $state.Flow -eq 'status')
$state.Access.Mode = 'local'; $state.Access.HostName = 'media.example.org'
Check 'status: no public address for a server of this computer only' (-not ((@(Get-MaintainStatusRows $state) | ForEach-Object { $_.Detail }) -join ' ').Contains('https://'))

$state = Open-Page 'status' 'status' { param($s) & $installed $s; $s.Env.Existing.MaintenanceTask.UsesScript = $false }
Check 'status: a task that runs somebody else''s script is named' (@(Get-MaintainStatusRows $state | Where-Object { $_.Status -eq 'warn' -and $_.Detail.Contains($state.Env.Existing.MaintenanceTask.Name) }).Count -eq 1)
$null = Open-Page 'status' 'status' { param($s) & $installed $s; $s.Env.Existing.Previous = @{ Version = '1.0.0'; DatabaseCopy = '' } }
$back = @($script:Ui.Content.Controls | Where-Object { $_.Text -and $_.Text.Contains('1.0.0') -and $_ -is [System.Windows.Forms.Control] -and $_.GetType().Name -match 'Button' })
Check 'status: the version before the update is one button away' ($back.Count -eq 1)
Start-MaintainFlow 'back'
Check 'back: a summary first, and Cancel returns' ((Get-Here) -eq 'summary' -and $script:Ui.Next.Text -eq 'Restore 1.0.0')
$state = Open-Page 'status' 'status' { param($s) & $installed $s; $s.Env.Existing.State.uninstalled = '2026-12-20T18:30:00' }
$tiles = @($script:Ui.Content.Controls | Where-Object { $_ -is [TryHackX.Setup.TileSurface] } | ForEach-Object { $_.AccessibleName })
Check 'status: an uninstalled server can be brought back or removed for good, nothing else' (($tiles -join ',') -eq 'Repair,Uninstall' -and $script:Ui.Title.Text -match 'uninstalled') ($tiles -join ',')

# -- the first look at the computer ------------------------------------------------------------------------------
function Start-Boot {
    param([hashtable] $Existing, [string] $Reply)
    $environment = Get-SetupSampleEnvironment 'ok'
    foreach ($key in $Existing.Keys) { $environment.Existing[$key] = $Existing[$key] }
    $script:Answers['detect'] = @{ Result = $environment }
    $state = Open-Page 'install' 'welcome'
    $script:Replies.Enqueue($Reply)
    Set-SetupFlow (Get-SetupFlowPages 'boot')
    return $state
}
$left = @{ Leftovers = @{ Root = 'C:\Gone\MediaServer'; Names = @('tryhackx-media-server.conf'); Tasks = $true } }
$state = Start-Boot $left 'Yes'
Check 'leftovers: cleaning starts with its summary' ((Get-Here) -eq 'summary' -and $state.Flow -eq 'cleanup' -and $script:Asked[0].Contains('C:\Gone\MediaServer') -and $script:Ui.Next.Text -eq 'Clean up')
Check 'leftovers: copies do not go into the folder that is gone' (-not $state.BackupDir.StartsWith('C:\Gone'))
$state = Start-Boot $left 'No'
Check 'leftovers: declined, the installation goes on as usual' ((Get-Here) -eq 'welcome' -and $state.Flow -eq 'install')
$state = Start-Boot @{ Found = $true; Unfinished = $true; Root = 'C:\Begun\MediaServer'; SameTree = $false; Pending = @{ admins = @('jan') } } 'Yes'
Check 'unfinished: finished in the folder where it was begun' ((Get-Here) -eq 'welcome' -and $state.ResumeRoot -eq 'C:\Begun\MediaServer' -and $state.TargetRoot -eq $state.ResumeRoot -and @($state.Pending.admins)[0] -eq 'jan')

$script:Ui.Closing = $true
$form.Close()
$form.Dispose()
Write-Output ("checks: {0}, failed: {1}" -f $script:Checks, $script:Failures.Count)
exit $script:Failures.Count
