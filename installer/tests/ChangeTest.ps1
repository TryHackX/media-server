<#
.SYNOPSIS
    The wizard's changes made for real - in a temporary folder, on an imitation of WampServer.

.DESCRIPTION
    Run by tests\test_installer_wizard.py (and by hand:
    powershell -NoProfile -ExecutionPolicy Bypass -File installer\tests\ChangeTest.ps1).

    SelfTest.ps1 reads what a dry run would do. This one lets the plans change files and then
    makes them fail: a configuration Apache refuses, a window closed between two steps, a lost
    connection in the middle of an update. Every command that would reach the machine itself
    (tasks, services, firewall, ports) is replaced below by a function that only remembers it.

    The exit code is the number of failed checks. Keep this file pure ASCII.
#>
[CmdletBinding()]
param(
    [string] $Python = '',
    [string] $Work = ''
)

$ErrorActionPreference = 'Stop'
$InstallerDir = Split-Path -Parent $PSScriptRoot
$Repo = Split-Path -Parent $InstallerDir
foreach ($library in @('Common.ps1', 'Detect.ps1', 'Steps.ps1', 'State.ps1', 'Preview.ps1')) { . (Join-Path $InstallerDir ('lib\' + $library)) }
. (Join-Path $PSScriptRoot 'Imitation.ps1')
$script:Lines = New-Object System.Collections.ArrayList
$script:Failures = New-Object System.Collections.ArrayList
$script:Checks = 0
$script:Cancel = @{ Requested = $false }

# -- the machine, imagined --------------------------------------------------------------------------
$script:Calls = New-Object System.Collections.ArrayList
$script:Machine = @{ Tasks = @{}; Services = @{}; Rules = @{}; Internal = 403 }
function Add-Call { param([string] $Text) [void] $script:Calls.Add($Text) }
function Get-ScheduledTask {
    [CmdletBinding()] param([string] $TaskName)
    $task = $script:Machine.Tasks[$TaskName]
    if (-not $task) { return }
    $config = Join-Path $task.Root 'config\config.local.toml'
    return [pscustomobject] @{ State = $task.State; Principal = @{ UserId = 'tester' }; Actions = @(@{ Arguments = "-File `"x.ps1`" -ConfigPath `"$config`"" }) }
}
function Get-ScheduledTaskInfo { [CmdletBinding()] param([string] $TaskName) [pscustomobject] @{ LastRunTime = $script:Machine.Tasks[$TaskName].Started } }
function Start-ScheduledTask { [CmdletBinding()] param([string] $TaskName) Add-Call "start $TaskName"; $script:Machine.Tasks[$TaskName].State = 'Running'; $script:Machine.Tasks[$TaskName].Started = Get-Date }
function Stop-ScheduledTask { [CmdletBinding()] param([string] $TaskName) Add-Call "stop $TaskName"; $script:Machine.Tasks[$TaskName].State = 'Ready' }
function Register-ScheduledTask { throw 'not in a test' }
function Unregister-ScheduledTask { throw 'not in a test' }
function Get-NetFirewallRule {
    [CmdletBinding()] param([string] $Group, [string] $Name)
    @($script:Machine.Rules.Values | Where-Object { (-not $Group -or $_.Group -eq $Group) -and (-not $Name -or $_.Name -eq $Name) } | ForEach-Object { [pscustomobject] $_ })
}
function New-NetFirewallRule {
    [CmdletBinding()] param($Name, $DisplayName, $Group, $Direction, $Action, $Protocol, $LocalPort, $RemoteAddress, $Profile)
    $script:Machine.Rules[$Name] = @{ Name = $Name; Group = $Group; Enabled = 'True' }
}
function Remove-NetFirewallRule { [CmdletBinding()] param([Parameter(ValueFromPipeline)] $InputObject) process { $script:Machine.Rules.Remove([string] $InputObject.Name) } }
function Enable-NetFirewallRule { [CmdletBinding()] param([string] $Name) Add-Call "enable $Name"; if ($script:Machine.Rules[$Name]) { $script:Machine.Rules[$Name].Enabled = 'True' } }
function Disable-NetFirewallRule { [CmdletBinding()] param([string] $Name) Add-Call "disable $Name"; if ($script:Machine.Rules[$Name]) { $script:Machine.Rules[$Name].Enabled = 'False' } }
function Get-NetFirewallProfile { }
function Get-NetConnectionProfile { }
function Get-Service { [CmdletBinding()] param([string] $Name) [pscustomobject] @{ Status = $(if ($script:Machine.Services[$Name].Running) { 'Running' } else { 'Stopped' }) } }
function Set-Service { [CmdletBinding()] param([string] $Name, [string] $StartupType) $script:Machine.Services[$Name].StartMode = $(if ($StartupType -eq 'Automatic') { 'Auto' } else { $StartupType }) }
function Start-Service { [CmdletBinding()] param([string] $Name) Restart-Service $Name }
function Restart-Service {
    [CmdletBinding()] param([string] $Name, [switch] $Force)
    $vhosts = [System.IO.File]::ReadAllText((Join-Path $apacheDir 'conf\extra\httpd-vhosts.conf'))
    $script:Machine.Loaded = $vhosts
    $refused = (Test-Path -LiteralPath (Join-Path $Work 'apache-does-not-start')) -and $vhosts.Contains('TRYHACKX-PREVIOUS')
    Add-Call "restart $Name"
    $script:Machine.Services[$Name].Running = -not $refused
    if ($refused) { throw 'The service did not start.' }
}
function Get-NetTCPConnection { [CmdletBinding()] param($State, $LocalPort, $LocalAddress) if ($LocalPort -eq 80 -and $script:Machine.Services['wampapache64'].Running) { @{ OwningProcess = 0 } } }
function Get-CimInstance {
    [CmdletBinding()] param($ClassName, [string] $Filter)
    if ($ClassName -ne 'Win32_Service' -or $Filter -notmatch "Name='([^']+)'") { return }
    $service = $script:Machine.Services[$Matches[1]]
    if ($service) { [pscustomobject] @{ State = $(if ($service.Running) { 'Running' } else { 'Stopped' }); StartMode = $service.StartMode; PathName = 'x' } }
}
function Stop-Process { throw 'not in a test' }
function Invoke-WebRequest {
    [CmdletBinding()] param([string] $Uri, [switch] $UseBasicParsing, [int] $TimeoutSec)
    if ($Uri -match ':8339/') { if (Test-Path -LiteralPath (Join-Path $Work 'service-up')) { return @{ StatusCode = 200; Content = '' } } else { throw 'down' } }
    if ($Uri -match 'media-transfer') {
        if ($script:Machine.Internal -eq 200) { return @{ StatusCode = 200; Content = '' } }
        $failure = New-Object System.Exception 'refused'
        $failure | Add-Member -NotePropertyName Response -NotePropertyValue @{ StatusCode = $script:Machine.Internal }
        throw $failure
    }
    return @{ StatusCode = 200; Content = 'media-app-base' }
}
foreach ($name in @('Get-ScheduledTask', 'Get-ScheduledTaskInfo', 'Start-ScheduledTask', 'Stop-ScheduledTask', 'Register-ScheduledTask', 'Unregister-ScheduledTask',
        'Get-NetFirewallRule', 'New-NetFirewallRule', 'Remove-NetFirewallRule', 'Enable-NetFirewallRule', 'Disable-NetFirewallRule', 'Get-NetFirewallProfile',
        'Get-Service', 'Set-Service', 'Start-Service', 'Restart-Service', 'Get-NetTCPConnection', 'Get-CimInstance', 'Stop-Process', 'Invoke-WebRequest')) {
    if ((Get-Command $name).CommandType -ne 'Function') { throw "$name would reach this machine" }
}

Initialize-SetupContext -InstallerDir $InstallerDir -Language 'en' -DryRun $false -Cancel $script:Cancel -Sink {
    param($message)
    if ($message.Type -eq 'log') { [void] $script:Lines.Add([string] $message.Text) }
    elseif ($message.Status -eq 'done' -and $message.Id -eq $script:CancelAfter) { $script:Cancel.Requested = $true }
}
if (-not $Python) { $Python = (Find-SetupPython).Exe }
if (-not $Python) { Write-Output 'SKIP: no Python 3.11+ on this machine'; exit 0 }
if (-not $Work) { $Work = Join-Path ([System.IO.Path]::GetTempPath()) ('thx-changetest-' + [Guid]::NewGuid().ToString('N')) }
New-Item -ItemType Directory -Path $Work -Force | Out-Null
New-ImitationWamp $Work

# One program under several names: it writes down how it was called, does the one thing the wizard
# expects of it, and fails when a file named after it says so.
$stub = Join-Path $Work 'stub.exe'
Add-Type -OutputType ConsoleApplication -OutputAssembly $stub -TypeDefinition @'
using System;
using System.IO;
public static class Stub {
    public static int Main(string[] args) {
        string self = System.Reflection.Assembly.GetExecutingAssembly().Location;
        string name = Path.GetFileNameWithoutExtension(self);
        string work = File.ReadAllText(Path.Combine(Path.GetDirectoryName(self), "work.txt")).Trim();
        File.AppendAllText(Path.Combine(work, "programs.log"), name + " " + string.Join(" ", args) + "\n");
        for (int i = 0; i < args.Length; i++) {
            if ((args[i] == "-out" || args[i] == "-keyout") && i + 1 < args.Length) File.WriteAllText(args[i + 1], Guid.NewGuid().ToString());
            if (args[i].StartsWith("--result-file=")) File.WriteAllText(args[i].Substring(14), "-- dump");
        }
        string code = Path.Combine(work, name + "-fails");
        if (File.Exists(code)) { Console.Error.WriteLine(name + " refuses"); return 1; }
        return 0;
    }
}
'@
$databaseDir = Join-Path $wampRoot 'bin\mysql\mysql8.4.3\bin'
New-Item -ItemType Directory -Path $databaseDir -Force | Out-Null
foreach ($program in @((Join-Path $apacheDir 'bin\httpd.exe'), (Join-Path $apacheDir 'bin\openssl.exe'), (Join-Path $databaseDir 'mysql.exe'), (Join-Path $databaseDir 'mysqldump.exe'))) {
    Copy-Item -LiteralPath $stub -Destination $program
    [System.IO.File]::WriteAllText((Join-Path (Split-Path -Parent $program) 'work.txt'), $Work, $ascii)
}

# The new version: a package whose scripts only write down that they ran.
$package = Join-Path $Work 'package'
New-Item -ItemType Directory -Path (Join-Path $package 'scripts'), (Join-Path $package 'src\media_server'), (Join-Path $package 'public\assets\build'),
    (Join-Path $package 'deploy\apache'), (Join-Path $package 'integrations\php\stage') -Force | Out-Null
$write = { param($path, $lines) [System.IO.File]::WriteAllText($path, ((@($lines) -join "`r`n") + "`r`n"), $ascii) }
& $write (Join-Path $package 'pyproject.toml') @('[project]', 'version = "1.1.0"')
& $write (Join-Path $package 'src\media_server\cli.py') 'new'
& $write (Join-Path $package 'public\assets\build\index.html') 'new'
Copy-Item -LiteralPath (Join-Path $Repo 'deploy\apache\media-next-stage-wamp.conf.example') -Destination (Join-Path $package 'deploy\apache')
Copy-Item -LiteralPath (Join-Path $Repo 'requirements.lock') -Destination $package
& $write (Join-Path $package 'scripts\install.py') @(
    'import importlib.util, pathlib, sys',
    "spec = importlib.util.spec_from_file_location('real', r'$(Join-Path $Repo 'scripts\install.py')')",
    'real = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)',
    '_write_private_config = real._write_private_config',
    "work = pathlib.Path(r'$Work')",
    'if __name__ == "__main__":',
    '    with open(work / "programs.log", "a") as log: log.write("install.py " + " ".join(sys.argv[1:]) + "\n")',
    '    config = pathlib.Path(__file__).resolve().parents[1] / "config" / "config.local.toml"',
    '    if not config.exists(): _write_private_config(config, "[server]\nport = 8339\n\n[session]\nrequire_https = false\n\n[roots.muzyka]\npath = \"C:/x\"\n")',
    '    if (work / "install-fails").exists(): print("pip: a long story"); sys.exit((work / "install-fails").read_text() or 1)')
foreach ($name in @('stop-stage', 'start-stage', 'register-stage-task', 'register-maintenance-task', 'unregister-stage-task', 'unregister-maintenance-task')) {
    & $write (Join-Path $package "scripts\$name-windows.ps1") @(
        "[System.IO.File]::AppendAllText('$Work\programs.log', '$name ' + (`$args -join ' ') + [char] 10)",
        $(if ($name -eq 'start-stage') { "if (Test-Path '$Work\start-fails') { exit 1 }; [System.IO.File]::WriteAllText('$Work\service-up', '')" }
        elseif ($name -eq 'stop-stage') { "Remove-Item '$Work\service-up' -ErrorAction SilentlyContinue" } else { "if (Test-Path '$Work\$name-fails') { exit 1 }" }))
}
# `python -m media_server ...` of the steps that talk to the database.
$module = Join-Path $Work 'module\media_server'
New-Item -ItemType Directory -Path $module -Force | Out-Null
& $write (Join-Path $module '__init__.py') ''
& $write (Join-Path $module '__main__.py') @(
    'import pathlib, sys',
    "work = pathlib.Path(r'$Work')",
    'with open(work / "programs.log", "a") as log: log.write("media_server " + " ".join(sys.argv[3:]) + "\n")',
    'sys.exit(1 if (work / (sys.argv[3] + "-fails")).exists() else 0)')
$env:PYTHONPATH = Split-Path -Parent $module

function New-Installed {
    <# An installation of the old version, as the wizard left it, with its service and its tasks. #>
    param([string] $Name, [string] $Mode = 'lan', [switch] $ByHand)
    foreach ($left in @('service-up', 'apache-does-not-start') + @(Get-ChildItem -LiteralPath $Work -Filter '*-fails' | ForEach-Object { $_.Name })) {
        Remove-Item -LiteralPath (Join-Path $Work $left) -ErrorAction SilentlyContinue
    }
    $script:Cancel.Requested = $false; $script:CancelAfter = ''
    $script:SetupContext.Cancel = $script:Cancel
    $script:Calls.Clear()
    $root = Join-Path $Work $Name
    New-Item -ItemType Directory -Path (Join-Path $root 'config\tls'), (Join-Path $root 'scripts'), (Join-Path $root 'src\media_server'), (Join-Path $root 'runtime'),
        (Join-Path $root 'public\assets\build'), (Join-Path $Work 'media') -Force | Out-Null
    & $write (Join-Path $root 'pyproject.toml') @('[project]', 'version = "1.0.0"')
    & $write (Join-Path $root 'src\media_server\cli.py') 'old'
    & $write (Join-Path $root 'src\media_server\dropped.py') 'old'
    & $write (Join-Path $root 'runtime\installer-files.txt') @('src\media_server\cli.py', 'src\media_server\dropped.py')
    & $write (Join-Path $root 'config\config.local.toml') @('[server]', 'port = 8339', '', '[security]', 'transfer_key = "x"', '', '[database]', 'password = "y"', '',
        '[mail]', 'host = "smtp.example.org"', '', '[session]', 'require_https = false', '', '[roots.muzyka]', ('path = "' + (Join-Path $Work 'media').Replace('\', '\\') + '"'))
    foreach ($file in @('selfsigned-cert.pem', 'selfsigned-key.pem')) { & $write (Join-Path $root "config\tls\$file") "old $file" }
    foreach ($script in Get-ChildItem -LiteralPath (Join-Path $package 'scripts')) { Copy-Item -LiteralPath $script.FullName -Destination (Join-Path $root 'scripts') }
    [System.IO.File]::WriteAllText((Join-Path $Work 'service-up'), '')

    $service = "Imitation service $Name"; $maintenance = "Imitation maintenance $Name"
    $script:Machine.Tasks = @{ $service = @{ State = 'Running'; Root = $root; Started = $null }; $maintenance = @{ State = 'Ready'; Root = $root; Started = $null } }
    $script:Machine.Services = @{ wampapache64 = @{ Running = $true; StartMode = 'Manual' }; wampmysqld64 = @{ Running = $true; StartMode = 'Manual' } }
    $script:Machine.Rules = @{ '{GENERIC}' = @{ Name = '{GENERIC}'; Group = ''; Enabled = 'True' } }
    $script:Machine.Internal = 403

    $state = New-TestState $Mode $root
    $state.SourceRoot = $package
    $state.Version = '1.1.0'
    $state.Mode = 'maintain'
    $state.ServicePort = 8339
    $state.VenvPython = $Python
    $state.Names = @{ ServiceTask = $service; MaintenanceTask = $maintenance }
    $state.Database.Client = Join-Path $databaseDir 'mysql.exe'
    $state.Database.Service = 'wampmysqld64'
    $state.Roots = @(@{ Id = 'muzyka'; Path = (Join-Path $Work 'media'); Kind = 'music' })
    $state.Env.Firewall.Generic = @(@{ Name = '{GENERIC}'; DisplayName = 'Apache HTTP Server'; Enabled = $true; Profile = 'Any' })
    $state.Env.Wamp.Apache.Service = @{ Name = 'wampapache64'; Exists = $true; Running = $true; StartMode = 'Manual' }
    $state.Env.Wamp.Apache.Modules = @($state.Env.Wamp.Apache.Modules + @('ssl_module', 'socache_shmcb_module'))
    $state.Env.Existing = @{ Found = $true; Root = $root; SameTree = $false; Port = 8339; Aliases = @(); ServiceTask = @{ Exists = $true }; MaintenanceTask = @{ Exists = $true } }
    if (-not $ByHand) { $state.SavedState = @{ access = @{ mode = $Mode }; firewall = @{ disabled_rules = @('{RULE-A}', '{RULE-B}') }; services_autostart = @('wampapache64'); alias_file = 'x' } }
    return $state
}

function Invoke-Action {
    <# What a tile of the status page does: a clean slate, then the plan. -Again is "Try again" in the same window. #>
    param([hashtable] $State, [string] $Flow, [switch] $Again)
    if (-not $Again) { $State.Results = @{}; $State.BackupDir = $null; $State.ApacheChanged = $false }
    $State.Flow = $Flow
    $script:Cancel.Requested = $false
    $script:SetupContext.Cancel = $script:Cancel
    $script:Lines.Clear()
    [System.IO.File]::WriteAllText((Join-Path $Work 'programs.log'), '')
    $plan = @(Get-SetupPlan $State)
    $result = Invoke-SetupPlan -State $State -Plan $plan
    return @{ Result = $result; Programs = [System.IO.File]::ReadAllText((Join-Path $Work 'programs.log')); Text = (@($script:Lines) -join "`n") }
}

function Set-Failing { param([string] $Name, [bool] $Fails = $true, [string] $Reason = '') $file = Join-Path $Work $Name; if ($Fails) { [System.IO.File]::WriteAllText($file, $Reason) } else { Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue } }
function Get-Sum { param([string] $Path) if (Test-Path -LiteralPath $Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash } else { '(absent)' } }
function Read-Json { param([string] $Path) Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json }

$vhosts = Join-Path $apacheDir 'conf\extra\httpd-vhosts.conf'
$httpd = Join-Path $apacheDir 'conf\httpd.conf'
$alias = Join-Path $wampRoot 'alias\tryhackx-media-server.conf'

# -- 1. a change of access that Apache refuses ---------------------------------------------------------
$state = New-Installed 'access'
$root = $state.TargetRoot
$config = Join-Path $root 'config\config.local.toml'; $certificate = Join-Path $root 'config\tls\selfsigned-cert.pem'; $key = Join-Path $root 'config\tls\selfsigned-key.pem'
$stateFile = Join-Path $root 'config\installer.local.json'
$run = Invoke-Action $state 'access'
Check 'access: the first change goes through' ([bool] $run.Result.Ok) ([string] $run.Result.Error)
$vhostsAfterFirst = Get-Sum $vhosts; $aliasAfterFirst = Get-Sum $alias
$before = @(@($config, $certificate, $key, $httpd) | ForEach-Object { Get-Sum $_ })
$listed = @(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Recurse -File | ForEach-Object { $_.FullName })
Set-SetupSampleAccess $state 'direct'
$state.Access.SelfSigned = $true; $state.Access.Regenerate = $true; $state.Access.CertificateFile = $certificate; $state.Access.KeyFile = $key
Set-Failing 'httpd-fails'
$run = Invoke-Action $state 'access'
Check 'refused syntax: the plan stops at the test' (-not $run.Result.Ok -and $run.Result.FailedStep -eq 'apache-test') ([string] $run.Result.FailedStep)
Check 'refused syntax: only the second change of the window is taken back' ((Get-Sum $vhosts) -eq $vhostsAfterFirst -and (Get-Sum $alias) -eq $aliasAfterFirst)
Check 'refused syntax: the configuration and the certificate go back too' ((@(@($config, $certificate, $key, $httpd) | ForEach-Object { Get-Sum $_ }) -join ',') -eq ($before -join ','))
Check 'refused syntax: no copies are left in config' ((@(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Recurse -File | ForEach-Object { $_.FullName }) -join ',') -eq ($listed -join ','))
Set-Failing 'httpd-fails' $false
$run = Invoke-Action $state 'access' -Again
Check 'try again: the same change goes through' ([bool] $run.Result.Ok) ([string] $run.Result.Error)
Check 'a replaced certificate is kept beside the new one' ((Get-Sum $certificate) -ne $before[1] -and @(Get-ChildItem -LiteralPath (Split-Path -Parent $certificate) -Filter 'previous-*-cert.pem' | Where-Object { (Get-Sum $_.FullName) -eq $before[1] }).Count -eq 1)
Check 'access leaves no marker of an installation' (-not (Test-Path -LiteralPath (Join-Path $root 'config\installer.pending.json')))

# -- 2. the window closed between two steps, and an Apache that does not come up -------------------------
$sums = @(@($vhosts, $alias, $config, $httpd) | ForEach-Object { Get-Sum $_ })
Set-SetupSampleAccess $state 'lan'
$script:CancelAfter = 'apache-config'
$run = Invoke-Action $state 'access'
$script:CancelAfter = ''
Check 'closed window: nothing untested stays' ($run.Result.Cancelled -and (@(@($vhosts, $alias, $config, $httpd) | ForEach-Object { Get-Sum $_ }) -join ',') -eq ($sums -join ','))
[System.IO.File]::WriteAllText($vhosts, ([System.IO.File]::ReadAllText($vhosts) -replace '(?m)^.*TRYHACKX-PREVIOUS.*\r?\n', ''), $ascii)
$sums = @(@($vhosts, $alias) | ForEach-Object { Get-Sum $_ })
$state.TargetRoot = Join-Path $Work 'elsewhere'; $state.Env.Existing.Aliases = @(@{ File = $alias; Root = $state.TargetRoot; Managed = $true })
New-Item -ItemType Directory -Path (Join-Path $state.TargetRoot 'config') -Force | Out-Null
Copy-Item -LiteralPath $config -Destination (Join-Path $state.TargetRoot 'config')
Set-Failing 'apache-does-not-start'
$script:Calls.Clear()
$run = Invoke-Action $state 'access'
Check 'Apache that does not start gets its files back and runs again' ($run.Result.FailedStep -eq 'apache-restart' -and (@(@($vhosts, $alias) | ForEach-Object { Get-Sum $_ }) -join ',') -eq ($sums -join ',') -and
    @($script:Calls | Where-Object { $_ -eq 'restart wampapache64' }).Count -eq 2 -and $script:Machine.Services['wampapache64'].Running) (@($script:Calls) -join '; ')
Set-Failing 'apache-does-not-start' $false

# -- 3. what was switched off is remembered ---------------------------------------------------------------
$state = New-Installed 'record' 'lan'
$root = $state.TargetRoot; $stateFile = Join-Path $root 'config\installer.local.json'
$run = Invoke-Action $state 'update'
Check 'update: finishes' ([bool] $run.Result.Ok) ([string] $run.Result.Error)
$record = Read-Json $stateFile
Check 'update keeps the list of rules that were switched off' ((@($record.firewall.disabled_rules) -join ',') -eq '{RULE-A},{RULE-B}') (ConvertTo-Json $record.firewall -Compress)
Check 'update: no list has an empty entry' (-not ([System.IO.File]::ReadAllText($stateFile) -match '\[\s*null')) ([System.IO.File]::ReadAllText($stateFile))
$state.SavedState.firewall.disable_generic = $false
$state.Options.DisableGenericRules = $false
$script:Calls.Clear()
$run = Invoke-Action $state 'repair'
Check 'repair: a general rule somebody chose to keep stays on' ($run.Result.Ok -and $script:Calls -notcontains 'disable {GENERIC}' -and -not (Read-Json $stateFile).firewall.disable_generic)
Check 'repair: the environment is not touched under a running service' ($run.Programs.IndexOf('stop-stage') -ge 0 -and $run.Programs.IndexOf('stop-stage') -lt $run.Programs.IndexOf('install.py'))
$state.Options.DisableGenericRules = $true
$state.Env.Firewall.Generic[0].Enabled = $true
Set-Failing 'register-stage-task-fails'
$run = Invoke-Action $state 'repair'
Check 'a run that stops after the firewall has already written the list down' (-not $run.Result.Ok -and @((Read-Json $stateFile).firewall.disabled_rules) -contains '{GENERIC}' -and (Read-Json $stateFile).access)
Set-Failing 'register-stage-task-fails' $false

# -- 4. a first installation that stops, and is finished by a later start ----------------------------------
$state = New-Installed 'fresh'
$root = $state.TargetRoot; $stateFile = Join-Path $root 'config\installer.local.json'; $pending = Join-Path $root 'config\installer.pending.json'
Remove-Item -LiteralPath (Join-Path $Work 'service-up')
$state.Mode = 'install'; $state.SavedState = $null; $state.InPlace = $true; $state.ResumeRoot = $root; $state.Options.StartScan = $false
Set-Failing 'start-fails'
$run = Invoke-Action $state 'install'
Check 'fresh: stops at the start of the service' ($run.Result.FailedStep -eq 'start') ([string] $run.Result.Error)
$copies = @(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Filter 'config.backup-*.local.toml')
Check 'fresh: the configuration of the earlier start is kept as a copy' ($copies.Count -ge 1 -and [System.IO.File]::ReadAllText($copies[0].FullName).Contains('smtp.example.org'))
Check 'fresh: the marker already says what was switched' (@((Read-Json $pending).firewall.disabled_rules) -contains '{GENERIC}' -and (@((Read-Json $pending).services_autostart) -join ',') -eq 'wampapache64,wampmysqld64') ([System.IO.File]::ReadAllText($pending))
Set-Failing 'start-fails' $false
$later = New-TestState 'lan' $root
foreach ($name in @('SourceRoot', 'ServicePort', 'VenvPython', 'Names', 'Database', 'Roots', 'Env', 'InPlace', 'ResumeRoot', 'Version')) { $later[$name] = $state[$name] }
$later.Options.StartScan = $false
$later.Pending = Read-SetupJsonFile $pending
$later.Env.Firewall.Generic[0].Enabled = $false
$run = Invoke-Action $later 'install'
$record = if (Test-Path -LiteralPath $stateFile) { Read-Json $stateFile } else { $null }
Check 'fresh: a later start finishes it and still knows the rules and the services' ($run.Result.Ok -and @($record.firewall.disabled_rules) -contains '{GENERIC}' -and (@($record.services_autostart) -join ',') -eq 'wampapache64,wampmysqld64') ([string] $run.Result.Error)
Check 'fresh: the marker goes with the last step' (-not (Test-Path -LiteralPath $pending))

# -- 5. an update that stops -------------------------------------------------------------------------------
$state = New-Installed 'update' 'lan' -ByHand
$root = $state.TargetRoot; $marker = Join-Path $root 'config\installer.update.json'; $program = Join-Path $root 'src\media_server\cli.py'
$up = Join-Path $Work 'service-up'
$packages = ${function:Step-DownloadPackages}
function Step-DownloadPackages { throw 'no connection' }
$run = Invoke-Action $state 'update'
Check 'update without a connection: nothing was stopped or changed' ($run.Result.FailedStep -eq 'packages' -and (Test-Path -LiteralPath $up) -and -not (Test-Path -LiteralPath $marker) -and $run.Programs -notmatch 'stop-stage' -and [System.IO.File]::ReadAllText($program).Trim() -eq 'old')
function Step-DownloadPackages { param([hashtable] $State) }
Set-Failing 'mysqldump-fails'
$run = Invoke-Action $state 'update'
Check 'update stopped before the copy: the old version serves again' ($run.Result.FailedStep -eq 'db-backup' -and (Test-Path -LiteralPath $up) -and -not (Test-Path -LiteralPath $marker) -and -not $run.Result.ServiceStopped)
Set-Failing 'mysqldump-fails' $false
Set-Failing 'install-fails' $true 'No connection to the internet.'
$script:Machine.Tasks[$state.Names.MaintenanceTask].State = 'Running'
$script:Calls.Clear()
$run = Invoke-Action $state 'update'
Check 'update stopped half way: the reason is one sentence' ($run.Result.Error -eq 'No connection to the internet.') $run.Result.Error
Check 'update stopped half way: the service stays down and the answer says so' ($run.Result.FailedStep -eq 'python' -and [bool] $run.Result.ServiceStopped -and -not (Test-Path -LiteralPath $up))
Check 'update stopped half way: the marker knows the files are new' ((Test-Path -LiteralPath $marker) -and (Read-Json $marker).copied -and -not (Read-Json $marker).site_open -and (Read-Json $marker).from -eq '1.0.0')
Check 'update: a scan in progress is stopped first' (@($script:Calls) -contains "stop $($state.Names.MaintenanceTask)")
Set-Failing 'install-fails' $false
Set-Failing 'migrate-fails'
$run = Invoke-Action $state 'update' -Again
Check 'update: a failed migration keeps the site closed' ($run.Result.FailedStep -eq 'db-migrate' -and [bool] $run.Result.ServiceStopped -and -not (Read-Json $marker).site_open)
Set-Failing 'migrate-fails' $false
Set-Failing 'register-stage-task-fails'
$run = Invoke-Action $state 'update' -Again
Check 'update stopped after the database: the new version serves, and the rest is still to be finished' ($run.Result.FailedStep -eq 'tasks' -and (Test-Path -LiteralPath $up) -and (Read-Json $marker).site_open -and -not $run.Result.ServiceStopped)
Set-Failing 'register-stage-task-fails' $false
$script:Calls.Clear()
$script:Machine.Tasks[$state.Names.MaintenanceTask].State = 'Running'
$run = Invoke-Action $state 'update' -Again
Check 'update finished: the marker is gone, the service is up' ($run.Result.Ok -and -not (Test-Path -LiteralPath $marker) -and (Test-Path -LiteralPath $up)) ([string] $run.Result.Error)
Check 'update finished: the interrupted scan goes on' (@($script:Calls) -contains "start $($state.Names.MaintenanceTask)")
Check 'update: new files are in, a dropped one is out' ([System.IO.File]::ReadAllText($program).Trim() -eq 'new' -and -not (Test-Path -LiteralPath (Join-Path $root 'src\media_server\dropped.py')))
Check 'update by hand: Apache is left alone and no record is made' ($run.Programs -notmatch 'httpd' -and -not (Test-Path -LiteralPath (Join-Path $root 'config\installer.local.json')))
Check 'update leaves no marker of an installation' (-not (Test-Path -LiteralPath (Join-Path $root 'config\installer.pending.json')))
Set-Item -Path function:Step-DownloadPackages -Value $packages

# -- 6. folders while a scan is running; the check at the end ------------------------------------------------
$state = New-Installed 'folders'
$config = Join-Path $state.TargetRoot 'config\config.local.toml'
$script:Machine.Tasks[$state.Names.MaintenanceTask].State = 'Running'
New-Item -ItemType Directory -Path (Join-Path $Work 'media2') -Force | Out-Null
$state.Roots += @{ Id = 'filmy'; Path = (Join-Path $Work 'media2'); Kind = 'movies' }
$sum = Get-Sum $config
Set-Failing 'roots-fails'
$run = Invoke-Action $state 'folders'
Check 'folders: a refused list leaves the configuration as it was' (-not $run.Result.Ok -and (Get-Sum $config) -eq $sum)
Set-Failing 'roots-fails' $false
$script:Calls.Clear()
$run = Invoke-Action $state 'folders' -Again
Check 'folders: the running scan is replaced by one that knows the new folder' ($run.Result.Ok -and (@($script:Calls) -join ',') -eq "stop $($state.Names.MaintenanceTask),start $($state.Names.MaintenanceTask)") (@($script:Calls) -join ',')
Check 'check at the end: nothing to report' (@($state.Results.Warnings).Count -eq 0 -and @($state.Results.Errors).Count -eq 0) (@($state.Results.Warnings) -join ' ')
$script:Machine.Internal = 200
$run = Invoke-Action $state 'folders' -Again
Check 'check at the end: open internal routes are an error, not a note' (@($state.Results.Errors).Count -eq 1 -and @($state.Results.Warnings).Count -eq 0)
$script:Machine.Internal = 403
$run = Invoke-Action $state 'folders' -Again
Check 'check at the end: what the last attempt said is not repeated' (@($state.Results.Errors).Count -eq 0)

# -- 7. an environment whose creation was interrupted ----------------------------------------------------------
$state = New-Installed 'venv' -ByHand
$state.VenvPython = $null
$venv = Join-Path $state.TargetRoot '.venv'
& $Python -m venv --without-pip $venv
$state.Flow = 'repair'; $state.Results = @{}
$refused = $false
try { Step-PythonEnvironment $state } catch { $refused = $true }
Check 'environment without pip is thrown away before install.py runs' ($refused -and -not (Test-Path -LiteralPath $venv))
New-Item -ItemType Directory -Path $venv -Force | Out-Null
try { Step-PythonEnvironment $state } catch { }
Check 'an empty environment folder too' (-not (Test-Path -LiteralPath $venv))

Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
Write-Output ("checks: {0}, failed: {1}" -f $script:Checks, $script:Failures.Count)
exit $script:Failures.Count
