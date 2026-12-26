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
. (Join-Path $InstallerDir 'lib\Load.ps1') -Part 'steps', 'state', 'preview'
. (Join-Path $PSScriptRoot 'Imitation.ps1')
$script:Lines = New-Object System.Collections.ArrayList
$script:Failures = New-Object System.Collections.ArrayList
$script:Checks = 0
$script:Cancel = @{ Requested = $false }

# -- the machine, imagined --------------------------------------------------------------------------
$script:Calls = New-Object System.Collections.ArrayList
$script:Machine = @{ Tasks = @{}; Services = @{}; Rules = @{}; Internal = 403; InstallRoot = '' }
function Get-SetupInstallRoot { return [string] $script:Machine.InstallRoot }
function Set-SetupInstallRoot { param([string] $Root) $script:Machine.InstallRoot = $Root }
function Remove-SetupInstallRoot { $script:Machine.InstallRoot = '' }
function Get-SetupDefaultRoot { return (Join-Path $Work 'default-folder') }
function Add-Call { param([string] $Text) [void] $script:Calls.Add($Text) }
function Get-ScheduledTask {
    [CmdletBinding()] param([string] $TaskName)
    $task = $script:Machine.Tasks[$TaskName]
    if (-not $task) { return }
    $config = Join-Path $task.Root 'config\config.local.toml'
    return [pscustomobject] @{ State = $task.State; Principal = @{ UserId = 'tester' }; Actions = @(@{ Arguments = "-File `"x.ps1`" -ConfigPath `"$config`"" }) }
}
function Get-ScheduledTaskInfo { [CmdletBinding()] param([string] $TaskName) [pscustomobject] @{ LastRunTime = $script:Machine.Tasks[$TaskName].Started } }
function Start-ScheduledTask {
    [CmdletBinding()] param([string] $TaskName)
    $task = $script:Machine.Tasks[$TaskName]
    if ($task.Action) { Start-Process -FilePath $task.Action.Execute -ArgumentList $task.Action.Argument -WindowStyle Hidden -Wait; return }
    if ($script:Machine.Drops) { return }
    Add-Call "start $TaskName"; $task.State = 'Running'; $task.Started = Get-Date
}
function Stop-ScheduledTask { [CmdletBinding()] param([string] $TaskName) Add-Call "stop $TaskName"; $script:Machine.Tasks[$TaskName].State = 'Ready' }
# A task the wizard registers for a moment: it runs its own command at once, here and now.
function New-ScheduledTaskAction { [CmdletBinding()] param([string] $Execute, [string] $Argument) @{ Execute = $Execute; Argument = $Argument } }
function New-ScheduledTaskPrincipal { [CmdletBinding()] param([string] $UserId, [string] $LogonType, [string] $RunLevel) @{ LogonType = $LogonType } }
function Register-ScheduledTask { [CmdletBinding()] param([string] $TaskName, $Action, $Principal) Add-Call "register $($Principal.LogonType)"; $script:Machine.Tasks[$TaskName] = @{ State = 'Ready'; Root = $Work; Started = $null; Action = $Action } }
function Unregister-ScheduledTask { [CmdletBinding()] param([string] $TaskName, [switch] $Confirm) Add-Call 'unregister'; $script:Machine.Tasks.Remove($TaskName) }
function Get-NetFirewallRule {
    [CmdletBinding()] param([string] $Group, [string] $Name, [Parameter(ValueFromPipeline)] $InputObject)
    process {
        if ($InputObject) { $Name = $InputObject.Rule }
        @($script:Machine.Rules.Values | Where-Object { (-not $Group -or $_.Group -eq $Group) -and (-not $Name -or $_.Name -eq $Name) } | ForEach-Object { [pscustomobject] $_ })
    }
}
function Get-NetFirewallApplicationFilter {
    [CmdletBinding()] param([string] $Program, [Parameter(ValueFromPipeline)] $InputObject)
    process { @($script:Machine.Rules.Values | Where-Object { if ($InputObject) { $_.Name -eq $InputObject.Name } else { $_.Program -eq $Program } } | ForEach-Object { [pscustomobject] @{ Rule = $_.Name; Program = $_.Program } }) }
}
function Get-NetFirewallPortFilter { [CmdletBinding()] param([string] $Protocol) @($script:Machine.Rules.Values | Where-Object { $_.Port } | ForEach-Object { [pscustomobject] @{ Rule = $_.Name; LocalPort = $_.Port } }) }
function Get-NetFirewallAddressFilter { [CmdletBinding()] param([Parameter(ValueFromPipeline)] $InputObject) process { [pscustomobject] @{ RemoteAddress = $script:Machine.Rules[[string] $InputObject.Name].Remote } } }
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
        'Get-NetFirewallApplicationFilter', 'Get-NetFirewallPortFilter', 'Get-NetFirewallAddressFilter', 'New-ScheduledTaskAction', 'New-ScheduledTaskPrincipal',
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

# One program under several names: it writes down how it was called and fails when a file named after it says so.
$stub = Join-Path $Work 'stub.exe'
Add-Type -OutputType ConsoleApplication -OutputAssembly $stub -TypeDefinition @'
using System;
using System.IO;
public static class Stub {
    public static int Main(string[] args) {
        string self = System.Reflection.Assembly.GetExecutingAssembly().Location;
        string name = Path.GetFileNameWithoutExtension(self);
        string work = File.ReadAllText(Path.Combine(Path.GetDirectoryName(self), "work.txt")).Trim();
        if (name == "mysql") {
            string sql = Console.In.ReadToEnd();
            File.AppendAllText(Path.Combine(work, "sql.log"), sql + "\n");
            string answers = Path.Combine(work, "mysql-answers.txt");
            if (File.Exists(answers)) foreach (string line in File.ReadAllLines(answers)) {
                int cut = line.IndexOf(" => ");
                if (cut > 0 && sql.Contains(line.Substring(0, cut))) Console.WriteLine(line.Substring(cut + 4));
            }
        }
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
    'import importlib.util, pathlib, sys, time',
    "spec = importlib.util.spec_from_file_location('real', r'$(Join-Path $Repo 'scripts\install.py')')",
    'real = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)',
    '_write_private_config = real._write_private_config',
    "work = pathlib.Path(r'$Work')",
    'if __name__ == "__main__":',
    '    with open(work / "programs.log", "a") as log: log.write("install.py " + " ".join(sys.argv[1:]) + "\n")',
    '    if "--check-config" in sys.argv: sys.exit((work / "settings-fails").read_text() if (work / "settings-fails").exists() else 0)',
    '    config = pathlib.Path(__file__).resolve().parents[1] / "config" / "config.local.toml"',
    '    if not config.exists(): _write_private_config(config, "[server]\nport = 8339\n\n[session]\nrequire_https = false\n\n[roots.muzyka]\npath = \"C:/x\"\n")',
    '    if (work / "install-fails").exists(): print((work / "install-fails").read_text(), file=sys.stderr, flush=True); time.sleep(0.3); print("pip: a long story"); sys.exit(1)')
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
& $write (Join-Path $package 'scripts\say-windows.ps1') '# the words of the scripts'
$env:PYTHONPATH = Split-Path -Parent $module

function New-Installed {
    <# An installation of the old version, as the wizard left it, with its service and its tasks. #>
    param([string] $Name, [string] $Mode = 'lan', [switch] $ByHand)
    foreach ($left in @('service-up', 'apache-does-not-start', 'mysql-answers.txt') + @(Get-ChildItem -LiteralPath $Work -Filter '*-fails' | ForEach-Object { $_.Name })) {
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
    foreach ($log in @('programs.log', 'sql.log')) { [System.IO.File]::WriteAllText((Join-Path $Work $log), '') }
    $plan = @(Get-SetupPlan $State)
    $result = Invoke-SetupPlan -State $State -Plan $plan
    return @{ Result = $result; Programs = [System.IO.File]::ReadAllText((Join-Path $Work 'programs.log')); Sql = [System.IO.File]::ReadAllText((Join-Path $Work 'sql.log')); Text = (@($script:Lines) -join "`n") }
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
# What started the installers of an older version, a file of the owner's that looks alike, and the folder a clone leaves.
& $write (Join-Path $root 'Former.cmd') @('@echo off', 'rem TryHackX Media Server - the wizard', 'set "SETUP=%~dp0installer\Setup.ps1"')
& $write (Join-Path $root 'former-debian.sh') @('#!/usr/bin/env bash', '# TryHackX Media Server: the installer', 'source installer/debian/lib/common.sh')
& $write (Join-Path $root 'mine.cmd') @('@echo off', 'rem my own shortcut', 'call "%~dp0installer\Setup.ps1"')
New-Item -ItemType Directory -Path (Join-Path $root '.git') | Out-Null
$run = Invoke-Action $state 'update'
Check 'update: finishes' ([bool] $run.Result.Ok) ([string] $run.Result.Error)
Check 'update: the installers under their former names are gone, somebody''s own file is not' ((@(Get-ChildItem -LiteralPath $root -File | Where-Object { $_.Extension -in '.cmd', '.sh' } | ForEach-Object { $_.Name }) -join ',') -eq 'mine.cmd')
Remove-Item -LiteralPath (Join-Path $root '.git') -Recurse
$record = Read-Json $stateFile
Check 'update keeps the list of rules that were switched off' ((@($record.firewall.disabled_rules) -join ',') -eq '{RULE-A},{RULE-B}') (ConvertTo-Json $record.firewall -Compress)
Check 'update: no list has an empty entry' (-not ([System.IO.File]::ReadAllText($stateFile) -match '\[\s*null')) ([System.IO.File]::ReadAllText($stateFile))
$state.SavedState.firewall.disable_generic = $false
$state.Options.DisableGenericRules = $false
$script:Calls.Clear()
$run = Invoke-Action $state 'repair'
Check 'repair: a general rule somebody chose to keep stays on' ($run.Result.Ok -and $script:Calls -notcontains 'disable {GENERIC}' -and -not (Read-Json $stateFile).firewall.disable_generic)
Check 'repair: the environment is not touched under a running service' ($run.Programs.IndexOf('stop-stage') -ge 0 -and $run.Programs.IndexOf('stop-stage') -lt $run.Programs.IndexOf('install.py --non-interactive'))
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
$state.Database.Test.DatabaseExists = $false; $state.Database.Test.UserExists = $true
$run = Invoke-Action $state 'install'
Check 'fresh: rights to one database, and not to those whose name differs in the place of "_"' ($run.Sql.Contains('ON `media\_server`.* TO ') -and -not $run.Sql.Contains('ON `media_server`.*') -and $run.Sql.Contains('CREATE DATABASE IF NOT EXISTS `media_server`'))
Check 'fresh: stops at the start of the service' ($run.Result.FailedStep -eq 'start') ([string] $run.Result.Error)
Check 'fresh: the next start will know where it was begun' ($script:Machine.InstallRoot -eq $root)
Check 'fresh: the first account is made' ($run.Programs.Contains('account-create --username jan'))
$run = Invoke-Action $state 'install' -Again
Check 'fresh: trying again gives the account the password typed now' ($run.Programs.Contains('account-password --username jan --password-stdin') -and -not $run.Programs.Contains('account-create'))
$copies = @(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Filter 'config.backup-*.local.toml')
Check 'fresh: the configuration of the earlier start is kept as a copy' ($copies.Count -ge 1 -and [System.IO.File]::ReadAllText($copies[0].FullName).Contains('smtp.example.org'))
Check 'fresh: the marker already says what was switched' (@((Read-Json $pending).firewall.disabled_rules) -contains '{GENERIC}' -and (@((Read-Json $pending).services_autostart) -join ',') -eq 'wampapache64,wampmysqld64') ([System.IO.File]::ReadAllText($pending))
Set-Failing 'start-fails' $false
$later = New-TestState 'lan' $root
foreach ($name in @('SourceRoot', 'ServicePort', 'VenvPython', 'Names', 'Database', 'Roots', 'Env', 'InPlace', 'ResumeRoot', 'Version')) { $later[$name] = $state[$name] }
$later.Options.StartScan = $false
$later.Pending = Read-SetupJsonFile $pending
$later.Env.Firewall.Generic[0].Enabled = $false
# By now the database is there: the first attempt made it.
$later.Database.Test = @{ Ok = $true; Message = ''; Version = '8.4.7'; CanCreate = $true; DatabaseExists = $true; Tables = 48; UserExists = $true }
[System.IO.File]::WriteAllText((Join-Path $Work 'mysql-answers.txt'), "partial_revokes => partial_revokes`tON", $ascii)
$run = Invoke-Action $later 'install'
Check 'fresh: a MySQL that reads names letter by letter gets the plain name' ($run.Sql.Contains('ON `media_server`.* TO ') -and -not $run.Sql.Contains('media\_server'))
$record = if (Test-Path -LiteralPath $stateFile) { Read-Json $stateFile } else { $null }
Check 'fresh: a later start finishes it and still knows the rules and the services' ($run.Result.Ok -and @($record.firewall.disabled_rules) -contains '{GENERIC}' -and (@($record.services_autostart) -join ',') -eq 'wampapache64,wampmysqld64') ([string] $run.Result.Error)
Check 'fresh: the record tells the database it made from the account it found' ($record.database.created_by_wizard -and -not $record.database.account_by_wizard) (ConvertTo-Json $record.database -Compress)
Check 'fresh: so does a later start, for an account of this installation' ($run.Programs.Contains('account-password --username jan --password-stdin'))
Check 'fresh: the marker goes with the last step' (-not (Test-Path -LiteralPath $pending))

# -- 4c. what is said about the server, and what an uninstall gives back --------------------------------------
$state = New-Installed 'quiet' 'lan'
$ini = Join-Path $apacheDir 'bin\php.ini'
[System.IO.File]::WriteAllText($httpd, "ServerTokens Full`r`n" + ([System.IO.File]::ReadAllText($httpd) -replace '(?m)^Server(Tokens|Signature)[^\r\n]*\r?\n', ''), $ascii)
[System.IO.File]::WriteAllText($ini, "; comment`r`nexpose_php = On`r`nmemory_limit = 128M`r`n", $ascii)
$state.Env.Wamp.Php.Ini = $ini
$sums = @(@($httpd, $ini) | ForEach-Object { Get-Sum $_ })
# What an older wizard left at the end of php.ini.
[System.IO.File]::AppendAllText($ini, "x`r`nx`r`n", $ascii)
Set-SetupSampleAccess $state 'direct'
$state.Access.SelfSigned = $true
$run = Invoke-Action $state 'access'
Check 'quiet: a public mode stops naming the server' ($run.Result.Ok -and [System.IO.File]::ReadAllText($httpd).Contains('ServerTokens Prod') -and [System.IO.File]::ReadAllText($httpd).Contains('ServerSignature Off') -and [System.IO.File]::ReadAllText($ini).Contains('expose_php = Off')) ([string] $run.Result.Error)
$state.SavedState = Read-SetupJsonFile (Join-Path $state.TargetRoot 'config\installer.local.json')
$run = Invoke-Action $state 'repair'
$state.SavedState = Read-SetupJsonFile (Join-Path $state.TargetRoot 'config\installer.local.json')
$state.Uninstall = @{ DropDatabase = $false; RemoveData = $false; RemoveConfig = $false; ConfirmText = '' }
$state.Env.Existing.Aliases = @(@{ File = $alias; Root = $state.TargetRoot; Managed = $true })
$run = Invoke-Action $state 'uninstall'
Check 'quiet: an uninstall gives the files back as they were' ($run.Result.Ok -and (@(@($httpd, $ini) | ForEach-Object { Get-Sum $_ }) -join ',') -eq ($sums -join ',')) ([string] $run.Result.Error)
Check 'uninstall: the record stays with the configuration, and says when' ((Read-Json (Join-Path $state.TargetRoot 'config\installer.local.json')).uninstalled -and -not $script:Machine.InstallRoot)
$state.SavedState.quiet = @(@{ path = $httpd; name = 'ServerTokens'; line = 'ServerTokens Prod'; previous = @('ServerTokens Full') })
[System.IO.File]::WriteAllText($httpd, [System.IO.File]::ReadAllText($httpd).Replace('ServerTokens Full', 'ServerTokens Minor'), $ascii)
$sum = Get-Sum $httpd
$run = Invoke-Action $state 'uninstall'
Check 'quiet: a value somebody set since is left alone' ($run.Result.Ok -and (Get-Sum $httpd) -eq $sum)

# -- 4d. stopped after the copy, and a folder deleted by hand ---------------------------------------------------
$state = New-Installed 'elsewhere-2' 'lan'
$state.Mode = 'install'; $state.SavedState = $null; $state.InPlace = $false; $state.Options.StartScan = $false; $state.Options.HardenFolder = $false
$state.TargetRoot = Join-Path $Work 'copied'
$sums = @(@($vhosts) | ForEach-Object { Get-Sum $_ })
Set-Failing 'install-fails'
$run = Invoke-Action $state 'install'
Check 'copied: stopped at Python, the folder is marked and known' ($run.Result.FailedStep -eq 'python' -and (Test-Path -LiteralPath (Join-Path $state.TargetRoot 'config\installer.pending.json')) -and $script:Machine.InstallRoot -eq $state.TargetRoot -and $state.Results.CopiedTo -eq $state.TargetRoot)
Set-Failing 'install-fails' $false
$run = Invoke-Action $state 'install' -Again
Check 'copied: the same window finishes it' ([bool] $run.Result.Ok) ([string] $run.Result.Error)
Check 'copied: Apache serves it now' ((Get-Sum $vhosts) -ne $sums[0] -and (Test-Path -LiteralPath $alias))
Remove-Item -LiteralPath $state.TargetRoot -Recurse -Force
$found = Find-SetupExisting $package @{ Found = $true; AliasDir = (Join-Path $wampRoot 'alias'); Apache = @{ VhostsConf = $vhosts } }
Check 'deleted by hand: the wizard sees what is left' (-not $found.Found -and $found.Leftovers.Root -eq $state.TargetRoot)
$cleaning = New-TestState 'local' $found.Leftovers.Root
$cleaning.SourceRoot = $package; $cleaning.Names = $state.Names; $cleaning.VenvPython = $null
foreach ($name in @('Service', 'Modules')) { $cleaning.Env.Wamp.Apache[$name] = $state.Env.Wamp.Apache[$name] }
$cleaning.Env.Existing = $found
$cleaning.BackupDir = Join-Path $Work 'cleanup-copies'
$script:Lines.Clear(); $cleaning.Flow = 'cleanup'; $cleaning.Results = @{}
$result = Invoke-SetupPlan -State $cleaning -Plan @(Get-SetupPlan $cleaning)
Check 'deleted by hand: cleaned up, byte for byte' ($result.Ok -and (Get-Sum $vhosts) -eq $sums[0] -and -not (Test-Path -LiteralPath $alias) -and -not $script:Machine.InstallRoot -and -not (Test-Path -LiteralPath $state.TargetRoot)) ([string] $result.Error)
Check 'deleted by hand: nothing is left to ask about' (-not (Find-SetupExisting $package @{ Found = $true; AliasDir = (Join-Path $wampRoot 'alias'); Apache = @{ VhostsConf = $vhosts } }).Leftovers)

# -- 4e. HTTPS of somebody else's, in a file of its own, and rules that keep everybody out ------------------------
$state = New-Installed 'https' 'lan'
$ssl = Join-Path $apacheDir 'conf\extra\httpd-ssl.conf'
[System.IO.File]::WriteAllText($ssl, "Listen 443`r`n<VirtualHost _default_:443>`r`n  ServerName home.example.org`r`n</VirtualHost>`r`n", $ascii)
$state.Env.Wamp.Apache.Files = @($httpd, $vhosts, $ssl)
Set-SetupHttpsHosts $state.Env.Wamp.Apache
$script:Machine.Services['MpsSvc'] = @{ Running = $true; StartMode = 'Auto' }
$script:Machine.Rules = @{
    '{BLOCK}' = @{ Name = '{BLOCK}'; DisplayName = 'Apache HTTP Server'; Group = ''; Enabled = 'True'; Direction = 'Inbound'; Action = 'Block'; Program = 'httpd'; Profile = 'Public' }
    '{PORT}' = @{ Name = '{PORT}'; DisplayName = 'Web'; Group = ''; Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow'; Program = 'Any'; Port = @('80', '443'); Remote = @('Any'); Profile = 'Any' }
    '{ONE}' = @{ Name = '{ONE}'; DisplayName = 'Web for one'; Group = ''; Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow'; Program = 'Any'; Port = @('443'); Remote = @('192.0.2.1'); Profile = 'Any' }
    '{IIS}' = @{ Name = '{IIS}'; DisplayName = 'IIS'; Group = ''; Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow'; Program = 'System'; Port = '80'; Remote = @('Any'); Profile = 'Any' }
}
$state.Env.Firewall = Get-SetupFirewall 'httpd'
Check 'firewall: a blocking rule and one for the port alone are seen, somebody''s narrow ones are not' ((@($state.Env.Firewall.Blocking | ForEach-Object { $_.Name }) -join ',') -eq '{BLOCK}' -and (@($state.Env.Firewall.Generic | ForEach-Object { $_.Name }) -join ',') -eq '{PORT}')
$sum = Get-Sum $ssl
Set-SetupSampleAccess $state 'direct'
$state.Access.SelfSigned = $true
$run = Invoke-Action $state 'access'
Check 'https: another host is not switched off without a word' (-not $run.Result.Ok -and $run.Result.Error -match 'home\.example\.org' -and (Get-Sum $ssl) -eq $sum)
$state.Access.DisableExistingHttps = $true
$run = Invoke-Action $state 'access' -Again
Check 'https: with consent its host is off, and its Listen is the only one' ($run.Result.Ok -and [System.IO.File]::ReadAllText($ssl).Contains('#TRYHACKX-OFF# <VirtualHost') -and -not ([System.IO.File]::ReadAllText($alias) -match '(?m)^\s*Listen')) ([string] $run.Result.Error)
Check 'firewall: what blocks Apache is off, what opens a port to everybody may stay in this mode' ($script:Machine.Rules['{BLOCK}'].Enabled -eq 'False' -and $script:Machine.Rules['{PORT}'].Enabled -eq 'True')
$record = Read-SetupJsonFile (Join-Path $state.TargetRoot 'config\installer.local.json')
$state.SavedState = $record
$state.Env.Firewall = Get-SetupFirewall 'httpd'
Set-SetupHttpsHosts $state.Env.Wamp.Apache
Set-SetupSampleAccess $state 'lan'
Check 'https: the summary says which host comes back' ((@(Get-SetupPlan (& { $state.Flow = 'access'; $state }) | ForEach-Object { $_.Details }) -join ' ') -match 'httpd-ssl\.conf: the host home\.example\.org')
$run = Invoke-Action $state 'access'
Check 'https: it comes back when no mode needs the port' ($run.Result.Ok -and (Get-Sum $ssl) -eq $sum) ([string] $run.Result.Error)
Check 'firewall: at home both stay off' ($script:Machine.Rules['{BLOCK}'].Enabled -eq 'False' -and $script:Machine.Rules['{PORT}'].Enabled -eq 'False' -and $script:Machine.Rules['{ONE}'].Enabled -eq 'True')
$state.SavedState = Read-SetupJsonFile (Join-Path $state.TargetRoot 'config\installer.local.json')
$state.Env.Firewall = Get-SetupFirewall 'httpd'
Set-SetupSampleAccess $state 'local'
$run = Invoke-Action $state 'access'
Check 'firewall: for this computer only, all of them are back' ($run.Result.Ok -and @($script:Machine.Rules.Values | Where-Object { $_.Enabled -ne 'True' }).Count -eq 0)
$script:Machine.Services['MpsSvc'].Running = $false
$state.Env.Firewall = Get-SetupFirewall 'httpd'
Set-SetupSampleAccess $state 'lan'
$run = Invoke-Action $state 'access'
Check 'firewall: one that is not running stops nothing, and the last page says so' ($run.Result.Ok -and @($state.Results.Warnings | Where-Object { $_ -match 'MpsSvc' }).Count -eq 1) ([string] $run.Result.Error)
Remove-Item -LiteralPath $ssl

# -- 4f. an FFmpeg inside the package, and a shared folder ----------------------------------------------------------
$tools = Join-Path $package 'runtime\ffmpeg-7.1\bin'
New-Item -ItemType Directory -Path $tools -Force | Out-Null
foreach ($name in @('ffmpeg.exe', 'ffprobe.exe')) { [System.IO.File]::WriteAllText((Join-Path $tools $name), 'x', $ascii) }
$state = New-Installed 'elsewhere-3' 'lan'
$state.Mode = 'install'; $state.SavedState = $null; $state.InPlace = $false; $state.Options.StartScan = $false; $state.Options.HardenFolder = $false
$state.TargetRoot = Join-Path $Work 'with-ffmpeg'; $state.FfmpegPath = Join-Path $tools 'ffmpeg.exe'
$run = Invoke-Action $state 'install'
$kept = Join-Path $state.TargetRoot 'runtime\ffmpeg-7.1\bin\ffmpeg.exe'
Check 'ffmpeg: what came with the package is installed with it' ($run.Result.Ok -and (Test-Path -LiteralPath $kept) -and $run.Programs.Contains("--ffmpeg-path $kept")) ([string] $run.Result.Error)
Remove-Item -LiteralPath (Join-Path $package 'runtime') -Recurse -Force
$script:Calls.Clear()
$closed = Test-SetupSharesFromTask @((Join-Path $Work 'media'), (Join-Path $Work "nobody's folder"))
Check 'share: a task like the service''s says which folders it cannot open' ((@($closed) -join '|') -eq (Join-Path $Work "nobody's folder")) (@($closed) -join '|')
Check 'share: the task is gone afterwards' ((@($script:Calls) -join ',') -eq 'register S4U,unregister,register S4U,unregister') (@($script:Calls) -join ',')

# -- 4a. the rights of an account made by an older wizard -----------------------------------------------------
$state = New-Installed 'rights' 'lan'
$state.SavedState.database = @{ name = 'media_server'; user = 'media_server'; created_by_wizard = $true }
$old = 'GRANT SELECT, INSERT, UPDATE, DELETE ON `media_server`.* TO `media_server`@`localhost`'
$answers = Join-Path $Work 'mysql-answers.txt'
$run = Invoke-Action $state 'update'
Check 'rights: nothing to change where the old grant is not there' ($run.Result.Ok -and -not $run.Sql.Contains('REVOKE'))
[System.IO.File]::WriteAllText($answers, "SHOW GRANTS => $old", $ascii)
$run = Invoke-Action $state 'update'
Check 'rights: the exact name first, then the old grant goes' ($run.Result.Ok -and $run.Sql.IndexOf('GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.*') -ge 0 -and
    $run.Sql.IndexOf('REVOKE SELECT, INSERT, UPDATE, DELETE ON `media_server`.*') -gt $run.Sql.IndexOf('ON `media\_server`.*'))
Check 'rights: the log keeps what to put back' ($run.Text.Contains('REVOKE SELECT, INSERT, UPDATE, DELETE ON media_server.* FROM media_server'))
$rights = ${function:Step-DatabaseMigrate}
function Step-DatabaseMigrate { param([hashtable] $State) $State.Results.HalfDone = $false; Set-Failing 'roots-fails' }
$run = Invoke-Action $state 'update'
Check 'rights: an account that cannot open its database gets the old ones back, and the update goes on' ($run.Result.Ok -and $run.Sql.LastIndexOf('GRANT SELECT, INSERT, UPDATE, DELETE ON `media_server`.*') -gt $run.Sql.IndexOf('REVOKE SELECT, INSERT, UPDATE, DELETE ON `media_server`.*'))
Set-Item -Path function:Step-DatabaseMigrate -Value $rights

# -- 4b. the folder and what is above it ----------------------------------------------------------------------
$open = Join-Path $Work 'open'
New-Item -ItemType Directory -Path $open -Force | Out-Null
$icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
$null = & $icacls $open '/grant' '*S-1-5-11:(OI)(CI)M' '/Q'
$state = @{ Flow = 'install'; Mode = 'install'; TargetRoot = (Join-Path $open 'TryHackX\MediaServer'); Results = @{}; SavedState = $null }
Step-HardenFolder $state
Check 'folder: the one above it is closed too, and nothing that was there before' (-not (Test-SetupOpenFolder (Join-Path $open 'TryHackX')) -and -not (Test-SetupOpenFolder $state.TargetRoot) -and (Test-SetupOpenFolder $open))
Check 'folder: the record will know which one was made' ($state.Results.ParentMade -eq (Join-Path $open 'TryHackX'))
$null = & $icacls (Join-Path $open 'TryHackX') '/reset' '/Q'
Step-HardenFolder @{ Flow = 'repair'; Mode = 'maintain'; TargetRoot = $state.TargetRoot; Results = @{}; SavedState = @{ parent_made = $state.Results.ParentMade } }
Check 'folder: a repair closes it again' (-not (Test-SetupOpenFolder (Join-Path $open 'TryHackX')))

# -- 4g. long paths ------------------------------------------------------------------------------------------
$script:Written = ''
function Set-ItemProperty { [CmdletBinding()] param([string] $LiteralPath, [string] $Name, $Value, [string] $Type) $script:Written = "$LiteralPath $Name $Value $Type" }
Step-LongPaths @{}
Remove-Item -Path function:Set-ItemProperty
Check 'long paths: one value in the registry' ($script:Written -eq 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1 DWord') $script:Written

# -- 5. an update that stops -------------------------------------------------------------------------------
$state = New-Installed 'update' 'lan' -ByHand
$root = $state.TargetRoot; $marker = Join-Path $root 'config\installer.update.json'; $program = Join-Path $root 'src\media_server\cli.py'
$up = Join-Path $Work 'service-up'
Set-Failing 'settings-fails' $true 'Correct config.local.toml: a slip'
$run = Invoke-Action $state 'update'
Check 'update whose settings the new version refuses: the old one never stopped' ($run.Result.FailedStep -eq 'settings' -and $run.Result.Error -eq 'Correct config.local.toml: a slip' -and (Test-Path -LiteralPath $up) -and $run.Programs -notmatch 'stop-stage') ([string] $run.Result.Error)
Set-Failing 'settings-fails' $false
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
$copies = Join-Path $root 'backups\database'
foreach ($day in 1..4) {
    $old = Join-Path $copies "media_server-2026010$day-000000-before-1.0.0.sql"
    [System.IO.File]::WriteAllText($old, '-- dump', $ascii); (Get-Item -LiteralPath $old).LastWriteTime = [DateTime]::Today.AddDays($day - 30)
}
[System.IO.File]::WriteAllText((Join-Path $copies 'my-own.sql'), '-- mine', $ascii); (Get-Item -LiteralPath (Join-Path $copies 'my-own.sql')).LastWriteTime = [DateTime]::Today.AddDays(-60)
Set-Failing 'migrate-fails'
$null = Invoke-Action $state 'update' -Again
$before = @(Get-SetupDatabaseCopies $state).Count
Set-Failing 'migrate-fails' $false
$script:Calls.Clear()
$script:Machine.Tasks[$state.Names.MaintenanceTask].State = 'Running'
$run = Invoke-Action $state 'update' -Again
$left = @(Get-SetupDatabaseCopies $state)
Check 'update finished: the three newest copies of the database stay, and what is not ours' ($before -ge 6 -and $left.Count -eq 4 -and $left[3].Name -eq 'my-own.sql' -and @($left | Where-Object { $_.Name -match '-2026010[12]-' }).Count -eq 0) "$before $($left.Name -join ' ')"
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
Check 'folders: the running scan is replaced by one that knows the new folder' ($run.Result.Ok -and $state.Results.ScanStarted -and (@($script:Calls) -join ',') -eq "stop $($state.Names.MaintenanceTask),start $($state.Names.MaintenanceTask)") (@($script:Calls) -join ',')
Check 'check at the end: nothing to report' (@($state.Results.Warnings).Count -eq 0 -and @($state.Results.Errors).Count -eq 0) (@($state.Results.Warnings) -join ' ')
$script:Machine.Drops = $true
$run = Invoke-Action $state 'folders' -Again
$script:Machine.Drops = $false
Check 'folders: nobody says that a scan runs when Task Scheduler accepted it and did nothing' ($run.Result.Ok -and -not $state.Results.ScanStarted -and @($state.Results.Warnings).Count -eq 1) (@($state.Results.Warnings) -join ' ')
$script:Machine.Internal = 200
$run = Invoke-Action $state 'folders' -Again
Check 'check at the end: open internal routes are an error, not a note' (@($state.Results.Errors).Count -eq 1 -and @($state.Results.Warnings).Count -eq 0)
$script:Machine.Internal = 403
$run = Invoke-Action $state 'folders' -Again
Check 'check at the end: what the last attempt said is not repeated' (@($state.Results.Errors).Count -eq 0)

# -- the way back to the version before an update ----------------------------------------------------------
$state = New-Installed 'back' 'lan'
$root = $state.TargetRoot; $kept = Join-Path $root 'backups\previous'
New-Item -ItemType Directory -Path (Join-Path $root '.venv\Scripts'), (Join-Path $root '.venv\Lib\runtime') -Force | Out-Null
& $write (Join-Path $root '.venv\Scripts\python.exe') 'old python'
& $write (Join-Path $root '.venv\Lib\runtime\module.py') 'a folder of a package, called like one of ours'
& $write (Join-Path $root 'public\assets\build\old.js') 'old'
& $write (Join-Path $root 'notes.txt') 'mine'
$packages = ${function:Step-DownloadPackages}
function Step-DownloadPackages { param([hashtable] $State) }
$run = Invoke-Action $state 'update'
$previous = Get-SetupPrevious $root
Check 'update keeps the version it replaces' ($run.Result.Ok -and $previous -and $previous.Version -eq '1.0.0' -and (Test-Path -LiteralPath (Join-Path $previous.Program '.venv\Lib\runtime\module.py'))) ([string] $run.Result.Error)
Check 'what is kept holds no secret' (@(Get-ChildItem -LiteralPath $kept -Recurse -File -Force | Where-Object { $_.Name -like '*.local.*' -or $_.Extension -eq '.pem' }).Count -eq 0)
& $write (Join-Path $root '.venv\Scripts\python.exe') 'new python'
& $write (Join-Path $root 'later.txt') 'made after the update'
$settings = [System.IO.File]::ReadAllText((Join-Path $root 'config\config.local.toml'))
$state.Env.Existing.Previous = $previous; $state.Env.Existing.Version = '1.1.0'
$script:Machine.Internal = 200
$run = Invoke-Action $state 'back'
Check 'back: a last look that finds something wrong leaves the kept version there' ($run.Result.Ok -and (Get-SetupPrevious $root))
$script:Machine.Internal = 403
$run = Invoke-Action $state 'back'
$file = { param($relative) [System.IO.File]::ReadAllText((Join-Path $root $relative)).Trim() }
Check 'back: the former version serves, whole' ($run.Result.Ok -and (Test-Path -LiteralPath $up) -and (& $file 'src\media_server\cli.py') -eq 'old' -and (& $file 'src\media_server\dropped.py') -eq 'old' -and
    (& $file '.venv\Scripts\python.exe') -eq 'old python' -and (& $file 'public\assets\build\old.js') -eq 'old' -and (Get-SetupVersion $root) -eq '1.0.0') ([string] $run.Result.Error)
Check 'back: the settings and what somebody added stay' ((& $file 'config\config.local.toml') -eq $settings.Trim() -and (& $file 'notes.txt') -eq 'mine' -and (& $file 'later.txt') -eq 'made after the update')
Check 'back: the tasks are written again by the scripts of the former version' ($run.Programs -match 'register-stage-task' -and $run.Programs -match 'register-maintenance-task')
Check 'back: the database is not touched' (-not $run.Sql.Trim() -and $run.Programs -notmatch 'migrate')
Check 'back: the record names the former version, and there is nothing to go back to any more' ((Read-Json (Join-Path $root 'config\installer.local.json')).product_version -eq '1.0.0' -and -not (Test-Path -LiteralPath $kept) -and -not (Test-Path -LiteralPath (Join-Path $root 'config\installer.update.json')))
$state = New-Installed 'packs' 'lan' -ByHand
$template = Join-Path $package 'deploy\apache\media-next-stage-wamp.conf.example'; $before = [System.IO.File]::ReadAllText($template)
$alias = Join-Path $Work 'packs.conf'
[System.IO.File]::WriteAllText($template, $before + "`nDefine TRYHACKX_PACKS_KEY `"x`"`n"); [System.IO.File]::WriteAllText($alias, '# by hand')
$state.Env.Existing.Alias = @{ File = $alias; Root = $state.TargetRoot }
$run = Invoke-Action $state 'update'
Check 'packs: a site without any of its own says nothing' ($run.Result.Ok -and -not ($run.Text -match 'TRYHACKX_PACKS_KEY')) ([string] $run.Result.Error)
New-Item -ItemType Directory -Path (Join-Path $package 'public\assets\build\assets\avs\mscopes'), (Join-Path $package 'public\assets\build\assets\avs\my-pack') -Force | Out-Null
& $write (Join-Path $package 'public\assets\build\assets\avs\my-pack\a.json') '{}'
$run = Invoke-Action $state 'update'
Check 'packs: an Apache file made by hand that hands them to anybody is named' ($run.Result.Ok -and @($state.Results.Warnings | Where-Object { $_.Contains($alias) }).Count -eq 1)
[System.IO.File]::WriteAllText($alias, 'Define TRYHACKX_PACKS_KEY "x"')
$run = Invoke-Action $state 'update'
Check 'packs: nothing more is said once the block is there' ($run.Result.Ok -and @($state.Results.Warnings | Where-Object { $_.Contains($alias) }).Count -eq 0)
Remove-Item -LiteralPath (Join-Path $package 'public\assets\build\assets') -Recurse -Force
[System.IO.File]::WriteAllText($template, $before)
$state = New-Installed 'no-way-back' 'lan'
$state.Options.KeepPrevious = $false
$run = Invoke-Action $state 'update'
Check 'update: unticked, nothing is kept' ($run.Result.Ok -and -not (Test-Path -LiteralPath (Join-Path $state.TargetRoot 'backups\previous')))
$state = New-Installed 'no-room' 'lan'
New-Item -ItemType Directory -Path (Join-Path $state.TargetRoot '.venv\Scripts') -Force | Out-Null
& $write (Join-Path $state.TargetRoot '.venv\Scripts\python.exe') 'old python'
$disk = ${function:Get-SetupDisk}
function Get-SetupDisk { param([string] $Path) @{ Drive = 'C:\'; FreeBytes = [long] 5MB; Ready = $true; Type = 'Fixed' } }
$run = Invoke-Action $state 'update'
Check 'update without room for the former version: it says so and goes on' ($run.Result.Ok -and @($state.Results.Warnings).Count -ge 1 -and -not (Test-Path -LiteralPath (Join-Path $state.TargetRoot 'backups\previous\previous.json')))
Set-Item -Path function:Get-SetupDisk -Value $disk
Set-Item -Path function:Step-DownloadPackages -Value $packages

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

# One of the checks closes a folder to everybody but administrators.
& (Join-Path $env:SystemRoot 'System32\icacls.exe') $Work /reset /T /C /Q 2>&1 | Out-Null
Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
Check 'the test leaves nothing behind' (-not (Test-Path -LiteralPath $Work))
Write-Output ("checks: {0}, failed: {1}" -f $script:Checks, $script:Failures.Count)
exit $script:Failures.Count
