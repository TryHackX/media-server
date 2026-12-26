<#
    What the wizard does, one step at a time.

    A plan is a list of steps built from the answers (Get-SetupPlan). The summary
    page shows it, the progress page runs it, and a dry run runs it too - with
    every change replaced by the line that describes it. There is one code path
    for all three, so what the summary promises is what the progress page does.

    Every step can be run again: nothing here assumes it is the first attempt.

    Keep this file pure ASCII; translated text lives in installer\lang\*.psd1.
#>

function Get-SetupPaths {
    param([hashtable] $State)
    $root = $State.TargetRoot
    return @{
        Root        = $root
        Config      = Join-Path $root 'config\config.local.toml'
        # $State.VenvPython names an environment that lives elsewhere (the tests use it
        # to run the database steps without building a second environment).
        VenvPython  = $(if ($State.VenvPython) { [string] $State.VenvPython } else { Join-Path $root '.venv\Scripts\python.exe' })
        Build       = Join-Path $root 'public\assets\build'
        OriginCert  = Join-Path $root 'config\origin\origin-cert.pem'
        OriginKey   = Join-Path $root 'config\origin\origin-key.pem'
        SelfCert    = Join-Path $root 'config\tls\selfsigned-cert.pem'
        SelfKey     = Join-Path $root 'config\tls\selfsigned-key.pem'
        BundleDir   = Join-Path $root 'runtime\vps-bundle'
        StateFile   = Join-Path $root $script:SetupNames.StateFile
        PendingFile = Join-Path $root $script:SetupNames.PendingFile
        UpdateFile  = Join-Path $root $script:SetupNames.UpdateFile
        Scripts     = Join-Path $root 'scripts'
        # Templates are read from the tree the wizard runs from: before the copy
        # step (and in a dry run) the target does not have them yet.
        Template    = Join-Path $State.SourceRoot 'deploy\apache\media-next-stage-wamp.conf.example'
        VpsTemplates = Join-Path $State.SourceRoot 'installer\templates\vps'
    }
}

function Get-SetupHelperPython {
    param([hashtable] $State)
    $venv = (Get-SetupPaths $State).VenvPython
    if (Test-SetupPythonStarts $venv) { return $venv }
    if ($State.Env.Python -and $State.Env.Python.Exe) { return $State.Env.Python.Exe }
    throw (T 'error.noPython')
}

# Windows PowerShell writes to a pipe in the console's OEM code page (852 on Polish Windows), so
# its children are read with -OemOutput: a localised system error must not arrive garbled (audit P3-5).
# The scripts it runs are plain ASCII, so nothing of ours is lost on the way.
function Get-SetupPowerShell { return (Join-Path $PSHOME 'powershell.exe') }

function Get-SetupAccessValues {
    <# What an access mode means for the private configuration. #>
    param([hashtable] $Access)
    switch ($Access.Mode) {
        'vps'    { return @{ BaseUrl = "https://$($Access.HostName)/"; Trusted = (@($Access.VpsAddresses) -join ', '); RequireHttps = $true } }
        'direct' { return @{ BaseUrl = "https://$($Access.HostName)/"; Trusted = $null; RequireHttps = $true } }
        'lan'    { return @{ BaseUrl = $null; Trusted = $null; RequireHttps = $false } }
        default  { return @{ BaseUrl = $null; Trusted = $null; RequireHttps = $true } }
    }
}

# -- MySQL / MariaDB as the administrator ------------------------------------------------------

function New-SetupSecretFile {
    <# A temporary file only this account (and SYSTEM) can read, created empty and filled afterwards. #>
    param([string] $Content)
    # mysql.exe of MySQL does not open an option file whose path has a letter outside ASCII (C:\Users\<name>\...).
    $folder = [System.IO.Path]::GetTempPath()
    if ($folder -match '[^\x20-\x7E]') { $folder = Join-Path $env:SystemRoot 'Temp' }
    $path = Join-Path $folder ('thx-' + [Guid]::NewGuid().ToString('N') + '.cnf')
    [System.IO.File]::WriteAllBytes($path, (New-Object byte[] 0))
    $security = New-Object System.Security.AccessControl.FileSecurity
    $security.SetAccessRuleProtection($true, $false)
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
    $system = New-Object System.Security.Principal.SecurityIdentifier 'S-1-5-18'
    foreach ($who in @($me, $system)) {
        $security.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($who, 'FullControl', 'Allow')))
    }
    [System.IO.File]::SetAccessControl($path, $security)
    [System.IO.File]::WriteAllText($path, $Content, (New-Object System.Text.UTF8Encoding $false))
    return $path
}

function New-SetupMySqlOptions {
    <# The administrator's sign-in as a private option file ([client] is read by mysql and mysqldump alike). Delete it after use. #>
    param([hashtable] $Database)
    $escape = { param($value) ([string] $value).Replace('\', '\\').Replace('"', '\"') }
    $options = "[client]`nuser=`"$(& $escape $Database.AdminUser)`"`npassword=`"$(& $escape $Database.AdminPassword)`"`nhost=$($Database.Host)`nport=$($Database.Port)`nprotocol=tcp`n"
    return (New-SetupSecretFile $options)
}

function Invoke-SetupMySql {
    <#
        Runs SQL through WampServer's own mysql client as the administrator.
        The password goes into a private option file and the statements go in on
        standard input, so neither is ever on a command line or in the log.
        Returns the output lines. -Change marks statements that modify the server:
        a dry run logs -Note instead of running them.
    #>
    param([hashtable] $Database, [string] $Sql, [switch] $Change, [string] $Note = '')
    $shown = "mysql --host=$($Database.Host) --port=$($Database.Port) --user=$($Database.AdminUser)   <<< $Note"
    if ($Change) {
        if ($script:SetupContext.DryRun) { Write-SetupLog $shown 'dry'; return @() }
        Write-SetupLog $shown 'cmd'
    }
    $file = New-SetupMySqlOptions $Database
    try {
        $result = Invoke-SetupProcess -File $Database.Client -Arguments @(
            "--defaults-extra-file=$file", '--batch', '--skip-column-names', '--default-character-set=utf8mb4', '--connect-timeout=8'
        ) -StdinText $Sql -Quiet -TimeoutSeconds 120
    } finally {
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
    $lines = @($result.Output | Where-Object { $_ -and $_ -notmatch 'Using a password on the command line' })
    if ($result.ExitCode -ne 0) {
        throw (Protect-SetupText ((@($lines | Select-Object -Last 3) -join ' ').Trim()))
    }
    return $lines
}

# The server's own databases and phpMyAdmin's. Whatever an installation creates, its uninstall drops.
$script:SetupForeignDatabases = @('mysql', 'sys', 'information_schema', 'performance_schema', 'phpmyadmin')

function Test-SetupDatabaseNames {
    <# Problems with the names of the database and the account an installation is about to make its own. #>
    param([hashtable] $Database)
    $name = [string] $Database.Name; $user = [string] $Database.User
    if ($name -notmatch '^[A-Za-z0-9_]{1,64}$') { return @((T 'db.error.name')) }
    if ($user -notmatch '^[A-Za-z0-9_]{1,32}$') { return @((T 'db.error.user')) }
    if ($script:SetupForeignDatabases -contains $name) { return @((T 'db.error.foreign' $name)) }
    if ($user -ieq 'root' -or $user -ieq [string] $Database.AdminUser) { return @((T 'db.error.administrator' $user)) }
    return @()
}

function Get-SetupMade {
    <# The databases and accounts this installation has created: in this window, or before it stopped. #>
    param([hashtable] $State)
    $made = @{ databases = @(); accounts = @() }
    foreach ($source in @($State.Results.Made, $(if ($State.Pending) { $State.Pending.made }))) {
        if (-not $source) { continue }
        foreach ($kind in @($made.Keys)) { $made[$kind] = @(@($made[$kind]) + @($source[$kind]) | Where-Object { $_ } | Select-Object -Unique) }
    }
    return $made
}

function Get-SetupDatabaseFindings {
    <# What the connection test found that an installation is about to share: one sentence each. #>
    param([hashtable] $State)
    $database = $State.Database
    $test = $database.Test
    if ($State.Flow -ne 'install' -or -not $test -or -not $test.Ok) { return @() }
    $made = Get-SetupMade $State
    $findings = @()
    if ($test.Tables -gt 0 -and $made.databases -notcontains $database.Name) { $findings += (T 'database.existing' $database.Name $test.Tables) }
    if ($test.UserExists -and $made.accounts -notcontains $database.User) { $findings += (T 'database.userExists' $database.User) }
    return @($findings)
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

function Get-SetupGrantName {
    <#
        The database's name the way a GRANT has to spell it. There "_" stands for any character, so
        media_server let the account into media-server too; "\_" is the underscore alone. A MySQL with
        partial_revokes reads names letter by letter, and "\_" would open nothing.
    #>
    param([hashtable] $Database)
    $name = [string] $Database.Name
    if (-not $name.Contains('_')) { return $name }
    if (-not $script:SetupContext.DryRun) {
        $literal = @(Invoke-SetupMySql -Database $Database -Sql "SHOW VARIABLES LIKE 'partial_revokes';" | Where-Object { $_ -match '^partial_revokes\s+ON\s*$' })
        if ($literal.Count -gt 0) { return $name }
    }
    return $name.Replace('_', '\_')
}

function Test-SetupDatabase {
    <#
        The "Test connection" button: signs in as the administrator and looks at what
        is already there. Read-only. Returns @{ Ok; Message; Version; CanCreate;
        DatabaseExists; Tables; UserExists }.
    #>
    param([hashtable] $Database)
    $name = [string] $Database.Name
    $user = [string] $Database.User
    if ($name -notmatch '^[A-Za-z0-9_]{1,64}$') { return @{ Ok = $false; Message = (T 'db.error.name') } }
    if ($user -notmatch '^[A-Za-z0-9_]{1,32}$') { return @{ Ok = $false; Message = (T 'db.error.user') } }
    # Every answer carries its own label: the client's warnings arrive in the same stream (a
    # MariaDB client warns on stderr about SSL), so counting lines would read a warning as a number.
    $sql = @"
SELECT CONCAT('version=', VERSION());
SELECT CONCAT('create=', COUNT(*)) FROM information_schema.user_privileges WHERE privilege_type IN ('CREATE', 'CREATE USER') AND REPLACE(grantee, '''', '') = CURRENT_USER();
SELECT CONCAT('schema=', COUNT(*)) FROM information_schema.schemata WHERE schema_name = '$name';
SELECT CONCAT('tables=', COUNT(*)) FROM information_schema.tables WHERE table_schema = '$name';
SELECT CONCAT('user=', COUNT(*)) FROM mysql.user WHERE user = '$user';
"@
    try {
        $lines = @(Invoke-SetupMySql -Database $Database -Sql $sql | Where-Object { $_.Trim() })
    } catch {
        return @{ Ok = $false; Message = [string] $_.Exception.Message }
    }
    $answer = ConvertFrom-SetupDatabaseAnswer $lines
    if ($answer.Ok -and $answer.Tables -gt 0) { $answer.Recorded = @(Get-SetupRecordedRoots $Database) }
    return $answer
}

function Get-SetupRecordedRoots {
    <# The libraries of a database that is already there and where they were. As hexadecimal: the client escapes backslashes. #>
    param([hashtable] $Database)
    $lines = try {
        @(Invoke-SetupMySql -Database $Database -Sql "SELECT CONCAT('root=', slug, ' ', HEX(filesystem_path)) FROM ``$($Database.Name)``.media_roots;")
    } catch { @() }
    return @($lines | ForEach-Object {
            if ($_ -match '^root=(\S+) ((?:[0-9A-F]{2})+)$') {
                $id = $Matches[1]; $hex = $Matches[2]
                $bytes = [byte[]] @(for ($at = 0; $at -lt $hex.Length; $at += 2) { [Convert]::ToByte($hex.Substring($at, 2), 16) })
                @{ id = $id; path = [System.Text.Encoding]::UTF8.GetString($bytes) }
            }
        })
}

function ConvertFrom-SetupDatabaseAnswer {
    <# The labelled lines of the connection test, read by label; anything missing or not a number is "no answer". #>
    param([string[]] $Lines)
    $values = @{}
    foreach ($line in @($Lines)) {
        if ($line -match '^\s*(version|create|schema|tables|user)=(.*)$') { $values[$Matches[1]] = $Matches[2].Trim() }
    }
    $numbers = @{}
    foreach ($key in @('create', 'schema', 'tables', 'user')) {
        $number = 0
        if (-not $values.ContainsKey($key) -or -not [int]::TryParse([string] $values[$key], [ref] $number)) {
            return @{ Ok = $false; Message = (T 'db.error.answer') }
        }
        $numbers[$key] = $number
    }
    if (-not $values['version']) { return @{ Ok = $false; Message = (T 'db.error.answer') } }
    return @{
        Ok = $true; Message = ''
        Version = [string] $values['version']
        CanCreate = ($numbers['create'] -ge 2)
        DatabaseExists = ($numbers['schema'] -gt 0)
        Tables = $numbers['tables']
        UserExists = ($numbers['user'] -gt 0)
    }
}

# -- validation shared by the pages and the unattended run ---------------------------------------

function Test-SetupMediaFolder {
    <# Problems with one media folder: @{ Errors = @(...); Warnings = @(...) }. Reads only. -Known: it is served already, so when it is not there now its drive may only be unplugged. #>
    param([string] $Path, [string] $ProjectRoot, [string[]] $Others = @(), [switch] $Known)
    $errors = @(); $warnings = @()
    $trimmed = ([string] $Path).Trim()
    if (-not $trimmed) { return @{ Errors = @((T 'media.error.empty')); Warnings = @() } }
    if ($trimmed -notmatch '^[A-Za-z]:\\' -and $trimmed -notmatch '^\\\\[^\\]+\\[^\\]+') {
        return @{ Errors = @((T 'media.error.relative' $trimmed)); Warnings = @() }
    }
    $full = $trimmed
    try { $full = [System.IO.Path]::GetFullPath($trimmed) } catch { return @{ Errors = @((T 'media.error.invalid' $trimmed)); Warnings = @() } }
    if (-not (Test-Path -LiteralPath $full -PathType Container)) {
        if ($Known) { $warnings += (T 'media.warn.away' $full) } else { $errors += (T 'media.error.missing' $full) }
    }
    $normal = $full.TrimEnd('\') + '\'
    if ($ProjectRoot) {
        $project = [System.IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\') + '\'
        if ($normal.StartsWith($project, [StringComparison]::OrdinalIgnoreCase) -or $project.StartsWith($normal, [StringComparison]::OrdinalIgnoreCase)) {
            $errors += (T 'media.error.project' $full)
        }
    }
    foreach ($system in @($env:SystemRoot, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($system -and $normal.StartsWith($system.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $errors += (T 'media.error.system' $full) }
    }
    foreach ($other in $Others) {
        if (-not $other) { continue }
        $otherNormal = $other.TrimEnd('\') + '\'
        if ($otherNormal -ieq $normal) { $errors += (T 'media.error.duplicate' $full) }
        elseif ($normal.StartsWith($otherNormal, [StringComparison]::OrdinalIgnoreCase) -or $otherNormal.StartsWith($normal, [StringComparison]::OrdinalIgnoreCase)) {
            $errors += (T 'media.error.nested' $full $other)
        }
    }
    if ($full.StartsWith('\\')) {
        if (-not $Known) { $warnings += (T 'media.warn.network') }
        return @{ Errors = @($errors); Warnings = @($warnings); Network = (-not $Known) }
    } else {
        $root = [System.IO.Path]::GetPathRoot($full)
        if ($root -ieq $full -or $root -ieq ($full + '\')) { $warnings += (T 'media.warn.driveRoot' $root) }
        try { if ((New-Object System.IO.DriveInfo $root).DriveType -eq 'Network') { $errors += (T 'media.error.mapped' $root) } } catch { }
    }
    return @{ Errors = @($errors); Warnings = @($warnings) }
}

function Test-SetupSharesFromTask {
    <#
        The shared folders a background task cannot open. The service's task keeps no password, so it
        cannot sign in to the network; a share that lets anybody in works all the same, and only a task
        of the same kind can tell. This one lives for a few seconds.
    #>
    param([string[]] $Paths)
    $quote = { param($text) "'" + ([string] $text).Replace("'", "''") + "'" }
    $closed = @()
    foreach ($path in $Paths) {
        $name = 'TryHackX Media Share Test ' + [Guid]::NewGuid().ToString('N')
        $answer = Join-Path ([System.IO.Path]::GetTempPath()) ('thx-share-' + [Guid]::NewGuid().ToString('N') + '.txt')
        $look = "`$said = try { `$null = Get-ChildItem -LiteralPath $(& $quote $path) -ErrorAction Stop; 'open' } catch { 'closed' }; [System.IO.File]::WriteAllText($(& $quote $answer), `$said)"
        $said = ''
        Write-SetupLog (T 'log.share.task' $path $name) 'cmd'
        try {
            $action = New-ScheduledTaskAction -Execute (Get-SetupPowerShell) -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand ' + [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($look)))
            $principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType S4U -RunLevel Limited
            Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -ErrorAction Stop | Out-Null
            Start-ScheduledTask -TaskName $name -ErrorAction Stop
            $deadline = [DateTime]::UtcNow.AddSeconds(30)
            while (-not $said -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 300
                if (Test-Path -LiteralPath $answer) { $said = [System.IO.File]::ReadAllText($answer) }
            }
        } catch { Write-SetupLog ([string] $_.Exception.Message) 'warn' }
        finally {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $answer -Force -ErrorAction SilentlyContinue
        }
        if ($said -ne 'open') { $closed += $path }
    }
    return , @($closed)
}

function Test-SetupProgramTree {
    <# Whether a folder holds this program and nothing private: what an uninstall leaves for the owner to delete. #>
    param([string] $Path)
    $project = Join-Path $Path 'pyproject.toml'
    if (-not (Test-Path -LiteralPath $project -PathType Leaf)) { return $false }
    return ([System.IO.File]::ReadAllText($project) -match '(?m)^\s*name\s*=\s*"tryhackx-media-server"')
}

function Test-SetupTargetFolder {
    <# Problems with the installation folder: a list of sentences, empty when it is fine. #>
    param([string] $Path, [string] $SourceRoot, $Wamp, [string] $ResumeRoot = '')
    $trimmed = ([string] $Path).Trim()
    if ($trimmed -notmatch '^[A-Za-z]:\\.+') { return @((T 'location.error.absolute')) }
    if ($trimmed -match '[^\x20-\x7E]') { return @((T 'location.error.ascii')) }
    if ($trimmed -match '["<>|?*]' -or $trimmed.Substring(2).Contains(':')) { return @((T 'location.error.characters')) }
    # Apache reads [ ] in a <Directory> path as a pattern, so the rules would miss the folder (audit P3-3).
    if ($trimmed -match '[\[\]]') { return @((T 'location.error.brackets')) }
    $full = $trimmed
    try { $full = [System.IO.Path]::GetFullPath($trimmed).TrimEnd('\') } catch { return @((T 'location.error.characters')) }
    $problems = @()
    $sourceFull = [System.IO.Path]::GetFullPath($SourceRoot).TrimEnd('\')
    # Copying a folder into itself makes robocopy nest a half copy inside the copy.
    if ($full -ine $sourceFull -and ($full + '\').StartsWith($sourceFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
        $problems += (T 'location.error.inside' $sourceFull)
    }
    if ($Wamp -and $Wamp.Found) {
        $www = (Join-Path $Wamp.InstallDir 'www').TrimEnd('\') + '\'
        if (($full + '\').StartsWith($www, [StringComparison]::OrdinalIgnoreCase)) { $problems += (T 'location.error.webroot' $www) }
    }
    foreach ($system in @($env:SystemRoot)) {
        if ($system -and ($full + '\').StartsWith($system.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $problems += (T 'location.error.system') }
    }
    $same = ($full -ieq $sourceFull)
    # Finishing an installation that stopped half way: its folder is the one to use.
    $resuming = ($ResumeRoot -and $full -ieq $ResumeRoot.TrimEnd('\'))
    if (-not $same -and -not $resuming -and (Test-Path -LiteralPath $full)) {
        if (Test-Path -LiteralPath (Join-Path $full 'config\config.local.toml')) { $problems += (T 'location.error.installed' $full) }
        elseif (-not (Test-SetupProgramTree $full) -and @(Get-ChildItem -LiteralPath $full -Force -ErrorAction SilentlyContinue | Select-Object -First 1).Count -gt 0) { $problems += (T 'location.error.notEmpty' $full) }
    }
    $disk = Get-SetupDisk $full
    if ($disk.Drive) {
        if ($disk.Type -ne 'Fixed') { $problems += (T 'location.error.drive') }
        # Files without rights of their own: neither the folder nor the private configuration could be closed.
        elseif (@('NTFS', 'ReFS') -notcontains $disk.Format) { $problems += (T 'location.error.format' $disk.Drive $disk.Format) }
        elseif ($disk.FreeBytes -lt 1GB) { $problems += (T 'location.error.space' $disk.Drive ([Math]::Round($disk.FreeBytes / 1MB))) }
    }
    return @($problems)
}

function Test-SetupAdminAccount {
    <# The application's own rules (src/media_server/accounts.py), checked before anything is installed. #>
    param([string] $Username, [string] $Email, [string] $Password, [string] $Repeat)
    $problems = @()
    if ($Username -notmatch '^[A-Za-z0-9._-]{3,32}$') { $problems += (T 'admin.error.username') }
    if ($Email) {
        $at = $Email.LastIndexOf('@')
        if ($at -lt 1 -or $Email.Substring($at + 1) -notmatch '\.' -or $Email -match '\s' -or $Email.Length -gt 254) { $problems += (T 'admin.error.email') }
    }
    # Characters, as the panel counts them: four bytes each in UTF-32, whatever the letter.
    if ([System.Text.Encoding]::UTF32.GetByteCount([string] $Password) -lt 4 * 12) { $problems += (T 'admin.error.short') }
    elseif ([System.Text.Encoding]::UTF8.GetByteCount([string] $Password) -gt 4096) { $problems += (T 'admin.error.long') }
    elseif ($Password -ne $Repeat) { $problems += (T 'admin.error.mismatch') }
    return @($problems)
}

# -- the steps ---------------------------------------------------------------------------------

# Private files and everything a machine builds for itself stay behind: the target gets its
# own environment, its own configuration and its own caches. Shared by the copy and its file list.
$script:SetupCopyExcludeDirs = @('.git', '.venv', 'node_modules', 'runtime', 'logs', 'scratch', 'dist', 'backups', '.pytest_cache', '.ruff_cache', '__pycache__', 'build.next', 'build.old', '.claude', '.idea', '.vscode')
$script:SetupCopyExcludeFiles = @('*.local.toml', '*.local.php', '*.local.json', 'installer.pending.json', 'installer.update.json', '*.pyc', '*.log', '*.pid')

# Folders left behind only where they stand at the top of the tree. frontend\ holds the
# interface's sources, the packs of frontend\vendor and node_modules - what Step-BuildFrontend
# builds public\assets\build from; the installation needs the result, not the material (a GB).
$script:SetupCopyExcludeTopDirs = @('frontend')

function Get-SetupPackageFiles {
    <# Every file the copy brings, as paths relative to the package root (the same exclusions as robocopy's). #>
    param([string] $Source)
    $root = [System.IO.Path]::GetFullPath($Source).TrimEnd('\')
    $files = New-Object System.Collections.Generic.List[string]
    $pending = New-Object System.Collections.Generic.Stack[string]
    $pending.Push($root)
    while ($pending.Count -gt 0) {
        $folder = $pending.Pop()
        foreach ($entry in @(Get-ChildItem -LiteralPath $folder -Force -ErrorAction SilentlyContinue)) {
            if ($entry.PSIsContainer) {
                $top = ($folder -eq $root -and $script:SetupCopyExcludeTopDirs -contains $entry.Name)
                if (-not $top -and $script:SetupCopyExcludeDirs -notcontains $entry.Name) { $pending.Push($entry.FullName) }
                continue
            }
            $skip = $false
            foreach ($pattern in $script:SetupCopyExcludeFiles) { if ($entry.Name -like $pattern) { $skip = $true; break } }
            if (-not $skip) { $files.Add($entry.FullName.Substring($root.Length + 1)) }
        }
    }
    $files.Sort([System.StringComparer]::OrdinalIgnoreCase)
    return , $files.ToArray()
}

function Remove-SetupStaleFiles {
    <#
        An update copies over the old version, so a file the new one dropped (a module, a
        migration) would stay and still be loaded (audit P3-12). The previous update's list says
        what the package brought; what is on it and not in the new package goes. Nothing that
        was never on a list - a file somebody added - is touched, and a first update only writes the list.
    #>
    param([hashtable] $State, [string] $Target, [string[]] $NewFiles)
    # A git working copy is git's to keep: a file left out of a package may well be tracked there.
    if (Test-Path -LiteralPath (Join-Path $Target '.git')) { Write-SetupLog (T 'log.copy.gitTree' $Target) 'ok'; return }
    $manifest = Join-Path $Target 'runtime\installer-files.txt'
    if (Test-Path -LiteralPath $manifest -PathType Leaf) {
        $keep = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($relative in $NewFiles) { [void] $keep.Add($relative) }
        $rootPrefix = [System.IO.Path]::GetFullPath($Target).TrimEnd('\') + '\'
        foreach ($relative in [System.IO.File]::ReadAllLines($manifest)) {
            $relative = $relative.Trim()
            if (-not $relative -or $keep.Contains($relative) -or $relative -like '*.local.*') { continue }
            $path = [System.IO.Path]::GetFullPath((Join-Path $Target $relative))
            # A list is a file on disk: whatever it says, nothing outside the installation is deleted.
            if (-not $path.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
            Invoke-SetupChange -What (T 'log.copy.stale' $path) -Do { Remove-Item -LiteralPath $path -Force -ErrorAction Stop } | Out-Null
        }
    }
    Invoke-SetupChange -What (T 'log.copy.manifest' $manifest $NewFiles.Count) -Do {
        Write-SetupTextFile $manifest (($NewFiles -join "`r`n") + "`r`n")
    } | Out-Null
}

function Step-BuildFrontend {
    <#
        A clone of the repository has no built interface: `npm ci` and `npm run build` in its own
        frontend\ folder, before anything is copied - with whatever packs a clone of the private
        vendor repository put in frontend\vendor. The copy then takes public\assets\build and leaves
        frontend\ behind. npm runs as `node npm-cli.js`; the folder of that node goes first on PATH,
        because npm's scripts start tsc and vite through node, and a Node.js installed a minute ago
        (winget) is not on this process's PATH yet.
    #>
    param([hashtable] $State)
    $frontend = $State.Env.Frontend
    $node = $frontend.Node
    if (-not $node -or -not $node.Ok) { throw (T 'error.frontend.node') }
    $packs = @($frontend.Packs)
    if ($packs.Count -gt 0) { Write-SetupLog (T 'plan.frontend.packs' ($packs -join ', ')) 'ok' } else { Write-SetupLog (T 'plan.frontend.public') 'ok' }
    $folder = Join-Path $State.SourceRoot 'frontend'
    $nodeDir = Split-Path -Parent $node.Exe
    # NO_COLOR: the log window shows text, not the terminal colour codes Vite would add.
    # MEDIA_BUILD_STRICT: a pack of which nothing is left stops the build.
    $environment = @{ npm_config_update_notifier = 'false'; npm_config_fund = 'false'; npm_config_audit = 'false'; NO_COLOR = '1'; MEDIA_BUILD_STRICT = '1' }
    if (@($env:Path.Split(';') | Where-Object { $_.TrimEnd('\') -ieq $nodeDir.TrimEnd('\') }).Count -eq 0) { $environment['PATH'] = $nodeDir + ';' + $env:Path }
    Invoke-SetupCommand -File $node.Exe -Arguments @($node.Npm, 'ci', '--no-audit', '--no-fund') -WorkingDirectory $folder -Environment $environment -TimeoutSeconds 1800 | Out-Null
    Invoke-SetupCommand -File $node.Exe -Arguments @($node.Npm, 'run', 'build') -WorkingDirectory $folder -Environment $environment -TimeoutSeconds 3600 | Out-Null
    $index = Join-Path $State.SourceRoot 'public\assets\build\index.html'
    if (-not $script:SetupContext.DryRun -and -not (Test-Path -LiteralPath $index -PathType Leaf)) { throw (T 'error.frontend.noBuild' $index) }
}

function Save-SetupRecord {
    <#
        What a run switched off or on is written down at once, not at its end: a run that stops half
        way can still be undone by a later one. A first installation keeps it in its own marker.
    #>
    param([hashtable] $State, [scriptblock] $Change)
    $paths = Get-SetupPaths $State
    $file = if ($State.Flow -eq 'install') { $paths.PendingFile } else { $paths.StateFile }
    $record = Read-SetupJsonFile $file
    if (-not $record) { $record = @{} }
    & $Change $record
    Invoke-SetupChange -What (T 'log.state.write' $file) -Do { Write-SetupTextFile $file (ConvertTo-Json -InputObject $record -Depth 6) } | Out-Null
}

function Start-SetupInstallation {
    <#
        From here on the folder is an installation in progress, until Step-SaveState takes the marker
        away: a run that stops half way (a failed download, a closed window) is offered to be finished
        next time. The registry says where it is; the package it was started from does not know.
    #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    if ($State.Flow -ne 'install' -or (Test-Path -LiteralPath $paths.PendingFile)) { return }
    $marker = @{ started = (Get-Date).ToString('s'); source = [string] $State.SourceRoot; parent_made = [string] $State.Results.ParentMade }
    Invoke-SetupChange -What (T 'log.pending.write' $paths.PendingFile) -Do { Write-SetupTextFile $paths.PendingFile (ConvertTo-Json -InputObject $marker -Depth 2) } | Out-Null
    try { Set-SetupInstallRoot $paths.Root } catch { Write-SetupLog ([string] $_.Exception.Message) 'warn' }
}

function Set-SetupInstallRoot {
    param([string] $Root)
    Invoke-SetupChange -What "New-ItemProperty -Path '$script:SetupRegistryKey' -Name InstallRoot -Value '$Root'" -Do {
        if (-not (Test-Path -Path $script:SetupRegistryKey)) { New-Item -Path $script:SetupRegistryKey -Force -ErrorAction Stop | Out-Null }
        New-ItemProperty -Path $script:SetupRegistryKey -Name 'InstallRoot' -Value $Root -PropertyType String -Force -ErrorAction Stop | Out-Null
    } | Out-Null
}

function Step-RemoveRecord {
    <# The last thing an uninstall does: until then a later start still finds the installation. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    foreach ($file in @($paths.PendingFile, $paths.UpdateFile)) {
        if (Test-Path -LiteralPath $file) { Invoke-SetupChange -What "Remove-Item '$file'" -Do { Remove-Item -LiteralPath $file -Force -ErrorAction Stop } | Out-Null }
    }
    if (Get-SetupInstallRoot) { Remove-SetupInstallRoot }
    # The configuration stays, and with it the record "Repair" brings the server back from.
    $record = Read-SetupJsonFile $paths.StateFile
    if ($record) {
        $record.uninstalled = (Get-Date).ToString('s')
        Invoke-SetupChange -What (T 'log.state.write' $paths.StateFile) -Do { Write-SetupTextFile $paths.StateFile (ConvertTo-Json -InputObject $record -Depth 6) } | Out-Null
    }
}

function Remove-SetupInstallRoot {
    Invoke-SetupChange -What "Remove-Item '$script:SetupRegistryKey'" -Do {
        Remove-Item -Path $script:SetupRegistryKey -Force -ErrorAction Stop
        $parent = Split-Path -Parent $script:SetupRegistryKey
        if (@(Get-ChildItem -Path $parent -ErrorAction SilentlyContinue).Count -eq 0 -and @((Get-Item -Path $parent).Property).Count -eq 0) { Remove-Item -Path $parent -Force -ErrorAction SilentlyContinue }
    } | Out-Null
}

function Set-SetupUpdateMarker {
    <# While it is there the site says that an update is running, and the next start of the wizard offers to finish it. #>
    param([hashtable] $State, [hashtable] $Change)
    $file = (Get-SetupPaths $State).UpdateFile
    $record = Read-SetupJsonFile $file
    if (-not $record) { $record = @{ started = (Get-Date).ToString('s'); from = (Get-SetupVersion $State.TargetRoot); copied = [bool] $State.InPlace } }
    $record.to = [string] $State.Version
    $record.source = [string] $State.SourceRoot
    foreach ($key in $Change.Keys) { $record[$key] = $Change[$key] }
    Invoke-SetupChange -What (T 'log.update.marker' $file) -Do { Write-SetupTextFile $file (ConvertTo-Json -InputObject $record -Depth 2) } | Out-Null
}

function Clear-SetupUpdateMarker {
    param([hashtable] $State)
    $file = (Get-SetupPaths $State).UpdateFile
    if (-not (Test-Path -LiteralPath $file)) { return }
    Invoke-SetupChange -What (T 'log.update.markerGone' $file) -Do { Remove-Item -LiteralPath $file -Force -ErrorAction Stop } | Out-Null
}

function Copy-SetupFfmpeg {
    <# An FFmpeg found inside the package goes along: the package may be deleted afterwards. #>
    param([hashtable] $State)
    $source = $State.SourceRoot.TrimEnd('\') + '\'
    $path = [string] $State.FfmpegPath
    if (-not $path.StartsWith($source, [StringComparison]::OrdinalIgnoreCase)) { return }
    $relative = $path.Substring($source.Length)
    $target = Join-Path $State.TargetRoot $relative
    if (-not (Test-Path -LiteralPath $target)) {
        # runtime\ffmpeg-7.1\bin\ffmpeg.exe: the folder below runtime, with its licences.
        $parts = $relative.Split('\')
        $folder = if ($parts.Count -gt 3) { $parts[0..1] -join '\' } else { Split-Path -Parent $relative }
        Invoke-SetupCommand -File (Join-Path $env:SystemRoot 'System32\robocopy.exe') -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) -Arguments @(
            (Join-Path $source $folder), (Join-Path $State.TargetRoot $folder), '/E', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH') | Out-Null
    }
    $State.FfmpegPath = $target
}

function Step-CopyFiles {
    param([hashtable] $State)
    if ($State.InPlace) { Write-SetupLog (T 'log.copy.inPlace' $State.TargetRoot); return }
    Start-SetupInstallation $State
    # The folder is this window's own now: going back to its page must not refuse it.
    $State.Results.CopiedTo = [string] $State.TargetRoot
    if ($State.Flow -eq 'update') { $State.Results.HalfDone = $true }
    $robocopy = Join-Path $env:SystemRoot 'System32\robocopy.exe'
    $source = $State.SourceRoot.TrimEnd('\')
    $target = $State.TargetRoot.TrimEnd('\')
    # A name in /XD matches at any depth; a full path matches that one folder only.
    $excludeDirs = @($script:SetupCopyExcludeDirs) + @($script:SetupCopyExcludeTopDirs | ForEach-Object { Join-Path $source $_ })
    $excludeFiles = $script:SetupCopyExcludeFiles
    $arguments = @($source, $target, '/E', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH', '/XD') + $excludeDirs + @('/XF') + $excludeFiles
    Invoke-SetupCommand -File $robocopy -Arguments $arguments -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) | Out-Null
    if ($State.Flow -eq 'update') {
        # The built frontend names its files after their content; without mirroring,
        # every update would leave the previous version's files beside the new ones.
        $build = 'public\assets\build'
        Invoke-SetupCommand -File $robocopy -Arguments @((Join-Path $source $build), (Join-Path $target $build), '/MIR', '/R:2', '/W:2', '/NP', '/NFL', '/NDL', '/NJH') `
            -OemOutput -SuccessCodes @(0, 1, 2, 3, 4, 5, 6, 7) | Out-Null
    }
    if ($State.Flow -eq 'install') { Copy-SetupFfmpeg $State }
    Remove-SetupStaleFiles $State $target (Get-SetupPackageFiles $source)
    if ($State.Flow -eq 'update') { Set-SetupUpdateMarker $State @{ copied = $true } }
}

function Get-SetupServiceAccountSids {
    <#
        The accounts the server's tasks run as. The tasks are registered for whoever runs the
        wizard, so that account always; on an existing installation also the accounts its tasks
        name now - a maintenance task kept as the owner made it keeps its own. The tasks run with
        limited rights (S4U), where the Administrators group does not count: each account needs
        its own entry, or a repair by another administrator locks the service out of its files.
    #>
    param([hashtable] $State)
    $sids = New-Object System.Collections.ArrayList
    [void] $sids.Add([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    if ($State.Mode -eq 'maintain' -and $State.Env -and $State.Env.Existing) {
        foreach ($task in @($State.Env.Existing.ServiceTask, $State.Env.Existing.MaintenanceTask)) {
            if (-not $task -or -not $task.Exists -or -not $task.UserId) { continue }
            try {
                $sid = [string] (New-Object System.Security.Principal.NTAccount ([string] $task.UserId)).Translate([System.Security.Principal.SecurityIdentifier]).Value
                if (-not $sids.Contains($sid)) { [void] $sids.Add($sid) }
            } catch { }
        }
    }
    return @($sids)
}

function Step-HardenFolder {
    param([hashtable] $State)
    $target = $State.TargetRoot.TrimEnd('\')
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $grants = @(Get-SetupServiceAccountSids $State | ForEach-Object { "*${_}:(OI)(CI)M" })
    $parent = [string] (@($State.SavedState, $State.Pending) | Where-Object { $_ } | ForEach-Object { $_.parent_made } | Where-Object { $_ } | Select-Object -First 1)
    if ($State.Flow -eq 'install') {
        # Before the copy, so that nothing stands open meanwhile. The folders above that are made for
        # this one are closed too: whoever may rename C:\TryHackX puts a folder of their own in its place.
        for ($above = Split-Path -Parent $target; $above -and -not (Test-Path -LiteralPath $above); $above = Split-Path -Parent $above) { $parent = $above }
        if (-not (Test-Path -LiteralPath $target)) { Invoke-SetupChange -What (T 'log.folder.create' $target) -Do { New-Item -ItemType Directory -Path $target -Force | Out-Null } | Out-Null }
    }
    if ($parent -and ($State.Flow -eq 'install' -or (Test-Path -LiteralPath $parent -PathType Container))) {
        Invoke-SetupCommand -File $icacls -OemOutput -Arguments @(
            $parent, '/inheritance:r', '/grant:r', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-545:(OI)(CI)RX', '/Q') | Out-Null
        $State.Results.ParentMade = $parent
    }
    # A folder created under C:\ lets every signed-in user change it. This one holds
    # code that Apache runs as SYSTEM, so it is closed to everybody but the
    # administrators, SYSTEM and the account that installs (and later runs) the server.
    Invoke-SetupCommand -File $icacls -OemOutput -Arguments (@(
            $target, '/inheritance:r', '/grant:r', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F') + $grants + @('/Q')
    ) | Out-Null
    # Remembered, so that a repair puts it back after a move or a restore took it away.
    $State.Results.Hardened = $true
}

function Step-ProtectSecrets {
    <#
        Repair: the private configuration, its copies and the keys are closed again to all but the
        administrators, SYSTEM (Apache) and the service's account. Moving the tree with
        robocopy /MOVE or restoring it from a backup leaves only inherited rights (audit P2-9, P2-10).
    #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $grants = @(Get-SetupServiceAccountSids $State | ForEach-Object { "*${_}:(F)" })
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    foreach ($folder in @('config\origin', 'config\tls')) {
        $path = Join-Path $paths.Root $folder
        if (Test-Path -LiteralPath $path -PathType Container) {
            Invoke-SetupChange -What (T 'log.cert.folder' $path) -Do { Protect-SetupFolder $path } | Out-Null
        }
    }
    $files = @(Get-SetupSecretFiles $paths.Root)
    foreach ($file in $files) {
        Invoke-SetupCommand -File $icacls -OemOutput -Arguments (@($file, '/inheritance:r', '/grant:r') + $grants + @('*S-1-5-18:(F)', '*S-1-5-32-544:(F)', '/Q')) | Out-Null
    }
    if ($files.Count -eq 0) { Write-SetupLog (T 'log.secrets.none') 'ok' }
}

function Step-DownloadPackages {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $lock = Join-Path $State.SourceRoot 'requirements.lock'
    $python = if (Test-SetupPip $paths.VenvPython) { $paths.VenvPython } else { [string] $State.Env.Python.Exe }
    if ($State.Results.Packages -and (Test-Path -LiteralPath $State.Results.Packages)) { return }
    $pip = @('-m', 'pip', '--disable-pip-version-check')
    $required = @('--require-hashes', '-r', $lock)
    if ($python -eq $paths.VenvPython) {
        $check = Invoke-SetupProcess -File $python -Arguments ($pip + @('install', '--dry-run', '--no-index', '--quiet') + $required) -Quiet -TimeoutSeconds 300
        if ($check.ExitCode -eq 0) { Write-SetupLog (T 'log.packages.current') 'ok'; return }
    }
    $folder = Join-Path ([System.IO.Path]::GetTempPath()) ('thx-packages-' + [Guid]::NewGuid().ToString('N'))
    try {
        Invoke-SetupCommand -File $python -Arguments ($pip + @('download', '--dest', $folder) + $required) -TimeoutSeconds 1800 `
            -Environment @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1' } | Out-Null
    } catch {
        Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-SetupCancelled) { throw }
        throw (T 'error.packages')
    }
    $State.Results.Packages = $folder
}

function Step-CheckSettings {
    <# The settings as the new version reads them, asked while the old one still runs. Reads only, so a dry run asks too. #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $result = Invoke-SetupProcess -File (Get-SetupHelperPython $State) -WorkingDirectory $State.SourceRoot -Quiet -TimeoutSeconds 60 `
        -Environment @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1'; PYTHONDONTWRITEBYTECODE = '1' } `
        -Arguments @((Join-Path $State.SourceRoot 'scripts\install.py'), '--check-config', '--config', $paths.Config)
    if ($result.ExitCode -ne 0) { throw [string] (@($result.Output | Where-Object { $_ -and $_.Trim() }) | Select-Object -Last 1) }
    Write-SetupLog (T 'log.settings.ok') 'ok'
}

function Step-LongPaths {
    param([hashtable] $State)
    $key = $script:SetupNames.LongPaths
    Invoke-SetupChange -What "Set-ItemProperty '$key' LongPathsEnabled 1" -Do { Set-ItemProperty -LiteralPath $key -Name 'LongPathsEnabled' -Value 1 -Type DWord } | Out-Null
}

function Step-PythonEnvironment {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $python = $State.Env.Python.Exe
    $arguments = @((Join-Path $paths.Scripts 'install.py'), '--non-interactive', '--port', [string] $State.ServicePort)
    $environment = @{ PYTHONIOENCODING = 'utf-8'; PYTHONUTF8 = '1' }
    $venvDir = Join-Path $paths.Root '.venv'
    $packages = [string] $State.Results.Packages
    if ($packages) { $arguments += @('--packages', $packages) }
    if (@('update', 'repair') -contains $State.Flow) { $State.Results.HalfDone = $true }
    if ((Test-Path -LiteralPath $venvDir) -and -not (Test-SetupPip $paths.VenvPython)) {
        Invoke-SetupChange -What (T 'log.venv.broken' $venvDir) -Do { Remove-Item -LiteralPath $venvDir -Recurse -Force } | Out-Null
    }
    Start-SetupInstallation $State
    if ($State.Flow -eq 'install' -and (Test-Path -LiteralPath $paths.Config)) {
        # install.py never rewrites a configuration that exists, and the answers may have changed since
        # the last attempt. One from an earlier start of the wizard may have been in use: it is kept.
        if ($State.Results.ConfigCreated) {
            Invoke-SetupChange -What (T 'log.config.redo' $paths.Config) -Do { Remove-Item -LiteralPath $paths.Config -Force } | Out-Null
        } elseif ($State.ResumeRoot) {
            $copy = Join-Path (Split-Path -Parent $paths.Config) ('config.backup-{0}.local.toml' -f (Get-SetupStamp))
            Invoke-SetupChange -What (T 'log.config.kept' $copy) -Do { Move-Item -LiteralPath $paths.Config -Destination $copy } | Out-Null
        }
    }
    $fresh = -not (Test-Path -LiteralPath $paths.Config)
    if ($fresh) {
        $database = $State.Database
        $arguments += @('--db-host', [string] $database.Host, '--db-port', [string] $database.Port, '--db-name', [string] $database.Name, '--db-user', [string] $database.User)
        $ffmpeg = if ($State.FfmpegPath) { $State.FfmpegPath } else { 'ffmpeg' }
        $arguments += @('--ffmpeg-path', $ffmpeg)
        foreach ($root in @($State.Roots)) { $arguments += @('--root', ('{0}={1}' -f $root.Id, $root.Path)) }
        if (-not $State.Options.TitleLookup) { $arguments += '--no-title-lookup' }
        # install.py takes the password from the environment of its own process and
        # from nowhere else; it is not an argument and it is not ours to keep.
        $environment['MEDIA_SERVER_DB_PASSWORD'] = [string] $database.AppPassword
    }
    try {
        $result = Invoke-SetupCommand -File $python -Arguments $arguments -WorkingDirectory $paths.Root -Environment $environment -TimeoutSeconds 2400 -SuccessCodes @(0, 1)
        # install.py ends a refusal with one sentence; the pip output above it stays in the log.
        if ($result.ExitCode -ne 0) {
            $reason = [string] (@($result.Output | Where-Object { $_ -and $_.Trim() }) | Select-Object -Last 1)
            throw $(if ($reason) { $reason } else { T 'error.command' 'install.py' $result.ExitCode '' })
        }
    } finally {
        # install.py writes the configuration first and builds the environment after:
        # when the download fails, the file is already there, and it is this run's.
        if ($fresh -and -not $script:SetupContext.DryRun -and (Test-Path -LiteralPath $paths.Config)) { $State.Results.ConfigCreated = $true }
    }
    if (-not $script:SetupContext.DryRun) {
        if (-not (Test-Path -LiteralPath $paths.Config)) { throw (T 'error.noConfig' $paths.Config) }
        if (-not (Test-Path -LiteralPath $paths.VenvPython)) { throw (T 'error.noVenv' $paths.VenvPython) }
    }
    if ($packages) { Remove-Item -LiteralPath $packages -Recurse -Force -ErrorAction SilentlyContinue; $State.Results.Remove('Packages') }
    if ($State.Flow -eq 'repair') { $State.Results.HalfDone = $false }
}

function Step-ConfigAccess {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $values = Get-SetupAccessValues $State.Access
    $exists = Test-Path -LiteralPath $paths.Config
    if (-not $exists) {
        # Only a dry run of a fresh installation gets here: the file is not there to compare with.
        Write-SetupLog (T 'log.config.access' $paths.Config ($(if ($values.BaseUrl) { $values.BaseUrl } else { '/' })) ($(if ($values.Trusted) { $values.Trusted } else { '-' })) ($(if ($values.RequireHttps) { 'true' } else { 'false' }))) 'dry'
        return
    }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'config-access' -Request @{
        config = $paths.Config; project_root = $State.SourceRoot; base_url = $values.BaseUrl; proxy_trusted = $values.Trusted
        require_https = $values.RequireHttps; dry_run = [bool] $script:SetupContext.DryRun
    }
    Write-SetupConfigAnswer $State $answer
}

function Write-SetupConfigAnswer {
    param([hashtable] $State, $Answer)
    if (-not $Answer.changed) { Write-SetupLog (T 'log.config.unchanged') 'ok'; return }
    $level = if ($script:SetupContext.DryRun) { 'dry' } else { 'ok' }
    foreach ($change in @($Answer.changes)) { Write-SetupLog ("config.local.toml: $change") $level }
    if (-not $Answer.backup) { return }
    Write-SetupLog (T 'log.config.backup' $Answer.backup)
    if ($State.Flow -ne 'install') { $State.ConfigBackup = @{ Path = (Get-SetupPaths $State).Config; Copy = [string] $Answer.backup } }
}

function Step-ConfigRoots {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $roots = @($State.Roots | ForEach-Object { @{ id = [string] $_.Id; path = [string] $_.Path } })
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'config-roots' -Request @{
        config = $paths.Config; project_root = $State.SourceRoot; roots = $roots; dry_run = [bool] $script:SetupContext.DryRun
    }
    Write-SetupConfigAnswer $State $answer
}

function Step-DatabaseCreate {
    param([hashtable] $State)
    $database = $State.Database
    $name = [string] $database.Name; $user = [string] $database.User; $password = [string] $database.AppPassword
    $problems = @(Test-SetupDatabaseNames $database)
    if ($problems.Count -gt 0) { throw $problems[0] }
    if ($password -notmatch '^[A-Za-z0-9_-]{20,}$') { throw (T 'db.error.name') }
    # Two accounts with one password: a server set to skip name resolution sees the
    # application arrive from 127.0.0.1, any other sees it arrive from localhost.
    # Data rights only - the schema is changed by the administrator, never by the app.
    $grantName = Get-SetupGrantName $database
    $sql = "CREATE DATABASE IF NOT EXISTS ``$name`` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;`n"
    foreach ($origin in @('localhost', '127.0.0.1')) {
        $sql += "CREATE USER IF NOT EXISTS '$user'@'$origin' IDENTIFIED BY '$password';`n"
        $sql += "ALTER USER '$user'@'$origin' IDENTIFIED BY '$password';`n"
        $sql += "GRANT SELECT, INSERT, UPDATE, DELETE ON ``$grantName``.* TO '$user'@'$origin';`n"
    }
    $note = "CREATE DATABASE IF NOT EXISTS $name (utf8mb4); CREATE USER $user@localhost, $user@127.0.0.1; GRANT SELECT, INSERT, UPDATE, DELETE ON $grantName.*"
    Invoke-SetupMySql -Database $database -Sql $sql -Change -Note $note | Out-Null
    # The test looked before anything was created, and "Try again" does not look again.
    $test = $database.Test
    $made = Get-SetupMade $State
    if ($test -and -not $test.DatabaseExists) { $made.databases = @(@($made.databases) + $name | Select-Object -Unique) }
    if ($test -and -not $test.UserExists) { $made.accounts = @(@($made.accounts) + $user | Select-Object -Unique) }
    $State.Results.Made = $made
    Save-SetupRecord $State { param($record) $record.made = $made }
}

function Step-DatabaseRights {
    <#
        An installation made before Get-SetupGrantName: the same rights under the exact name, and the
        old ones go. Not worth stopping an update for: what cannot be changed stays as it was.
    #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $database = $State.Database
    $name = [string] $database.Name; $user = [string] $database.User
    $origins = @('localhost', '127.0.0.1')
    $change = {
        param($from, $to)
        $sql = (@($origins | ForEach-Object { "GRANT SELECT, INSERT, UPDATE, DELETE ON ``$to``.* TO '$user'@'$_';" }) +
            @($origins | ForEach-Object { "REVOKE SELECT, INSERT, UPDATE, DELETE ON ``$from``.* FROM '$user'@'$_';" })) -join "`n"
        Invoke-SetupMySql -Database $database -Sql ($sql + "`n") -Change -Note "GRANT SELECT, INSERT, UPDATE, DELETE ON $to.* TO $user; REVOKE SELECT, INSERT, UPDATE, DELETE ON $from.* FROM $user" | Out-Null
    }
    try {
        $exact = Get-SetupGrantName $database
        if ($exact -ne $name -and -not $script:SetupContext.DryRun) {
            foreach ($origin in $origins) {
                $grants = @(Invoke-SetupMySql -Database $database -Sql "SHOW GRANTS FOR '$user'@'$origin';")
                if (@($grants | Where-Object { $_.StartsWith("GRANT SELECT, INSERT, UPDATE, DELETE ON ``$name``.* TO ") }).Count -eq 0) { $exact = $name }
            }
        }
        if ($exact -eq $name) { Write-SetupLog (T 'log.db.rightsOk' $user) 'ok'; return }
        & $change $name $exact
        if ($script:SetupContext.DryRun) { return }
        $check = Invoke-SetupProcess -File $paths.VenvPython -WorkingDirectory $paths.Root -Quiet -TimeoutSeconds 60 -Environment @{ PYTHONIOENCODING = 'utf-8' } `
            -Arguments @('-m', 'media_server', '--config', $paths.Config, 'roots', 'list')
        if ($check.ExitCode -eq 0) { Write-SetupLog (T 'log.db.rightsOk' $user) 'ok'; return }
        & $change $exact $name
        Write-SetupLog (T 'log.db.rightsBack' $user) 'warn'
    } catch { Write-SetupLog (T 'log.db.rightsFailed' $user ([string] $_.Exception.Message)) 'warn' }
}

function Step-DatabaseMigrate {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $database = $State.Database
    Invoke-SetupCommand -File $paths.VenvPython -WorkingDirectory $paths.Root -Environment @{ PYTHONIOENCODING = 'utf-8' } -Arguments @(
        '-m', 'media_server', '--config', $paths.Config, 'migrate', '--as-user', [string] $database.AdminUser, '--password-stdin'
    ) -StdinText ([string] $database.AdminPassword + "`n") -StdinNote (T 'log.stdin.adminPassword') -Uninterruptible | Out-Null
    # The program and its database agree again: from here on the service may be started.
    $State.Results.HalfDone = $false
}

function Get-SetupDumpTool {
    <# mysqldump.exe (or mariadb-dump.exe) beside the client WampServer's database server came with. #>
    param([hashtable] $Database)
    if (-not $Database.Client) { return $null }
    $folder = Split-Path -Parent ([string] $Database.Client)
    foreach ($name in @('mysqldump.exe', 'mariadb-dump.exe')) {
        $candidate = Join-Path $folder $name
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

function Step-DatabaseBackup {
    <#
        Before an update migrates anything: the whole database, dumped with the administrator's
        sign-in into backups\database, a folder only the administrators, SYSTEM and this account
        can open (audit P3-12). A migration that goes wrong is then a restore, not a loss
        (docs\BACKUP.md).
    #>
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $database = $State.Database
    $name = [string] $database.Name
    if ($name -notmatch '^[A-Za-z0-9_]{1,64}$') { throw (T 'db.error.name') }
    $folder = Join-Path $paths.Root 'backups\database'
    $file = Join-Path $folder ('{0}-{1}-before-{2}.sql' -f $name, (Get-SetupStamp), ([string] $State.Version -replace '[^0-9A-Za-z.+_-]', '_'))
    $tool = Get-SetupDumpTool $database
    $shown = "mysqldump --single-transaction --no-tablespaces --hex-blob --result-file=`"$file`" $name   <<< " + (T 'log.stdin.optionsFile')
    if ($script:SetupContext.DryRun) { Write-SetupLog $shown 'dry'; return }
    if (-not $tool) { throw (T 'error.noDump' $(if ($database.Client) { Split-Path -Parent ([string] $database.Client) } else { 'WampServer' })) }
    Write-SetupLog $shown 'cmd'
    Protect-SetupFolder $folder
    $options = New-SetupMySqlOptions $database
    try {
        $result = Invoke-SetupProcess -File $tool -Quiet -Arguments @(
            "--defaults-extra-file=$options", '--single-transaction', '--no-tablespaces', '--hex-blob', '--default-character-set=utf8mb4', "--result-file=$file", $name)
        if ($result.ExitCode -ne 0) {
            $tail = (@($result.Output | Where-Object { $_ -and $_.Trim() } | Select-Object -Last 3) -join ' ').Trim()
            throw (T 'error.dump' $result.ExitCode (Protect-SetupText $tail))
        }
    } catch {
        # Half a dump is worse than none: it looks like a backup.
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        throw
    } finally {
        Remove-Item -LiteralPath $options -Force -ErrorAction SilentlyContinue
    }
    $megabytes = [Math]::Round((Get-Item -LiteralPath $file).Length / 1MB, 1)
    $State.Results.DatabaseBackup = $file
    Write-SetupLog (T 'log.db.backup' $file $megabytes) 'ok'
}

function Get-SetupDatabaseCopies {
    <# The copies of the database that updates left, the newest first. #>
    param([hashtable] $State)
    return @(Get-ChildItem -LiteralPath (Join-Path $State.TargetRoot 'backups\database') -Filter '*.sql' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
}

function Step-RegisterRoots {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $arguments = @('-m', 'media_server', '--config', $paths.Config, 'roots', 'sync', '--disable-unconfigured')
    foreach ($root in @($State.Roots)) {
        # One folder that is not there would have the whole command refused.
        if (Test-Path -LiteralPath $root.Path -PathType Container) { $arguments += @('--kind', ('{0}={1}' -f $root.Id, $root.Kind)) }
    }
    Invoke-SetupCommand -File $paths.VenvPython -WorkingDirectory $paths.Root -Environment @{ PYTHONIOENCODING = 'utf-8' } -Arguments $arguments -TimeoutSeconds 120 | Out-Null
    # The configuration and the catalogue agree on the folders from here on.
    if ($State.Flow -eq 'folders') { Clear-SetupUndo $State }
}

function Step-CreateAdmin {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $admin = $State.Admin
    $name = [string] $admin.Username
    # Accounts of this same installation, from an attempt that stopped later. One found in a database
    # that was there before is not among them, and its password is not ours to change.
    $made = @(@($State.Results.Admins) + @(if ($State.Pending) { $State.Pending.admins }) | Where-Object { $_ } | Select-Object -Unique)
    $arguments = @('-m', 'media_server', '--config', $paths.Config)
    if ($State.Flow -eq 'install' -and $made -contains $name) { $arguments += @('account-password', '--username', $name) }
    else {
        $arguments += @('account-create', '--username', $name, '--role', 'super_admin')
        if ($admin.Email) { $arguments += @('--email', [string] $admin.Email) }
    }
    $arguments += @('--password-stdin', '--php', [string] $State.Env.Wamp.Php.Exe)
    Invoke-SetupCommand -File $paths.VenvPython -WorkingDirectory $paths.Root -Environment @{ PYTHONIOENCODING = 'utf-8' } -Arguments $arguments `
        -StdinText ([string] $admin.Password + "`n") -StdinNote (T 'log.stdin.accountPassword') -TimeoutSeconds 120 | Out-Null
    foreach ($other in @($made | Where-Object { $_ -ne $name })) {
        $note = T 'log.admin.other' $other
        Write-SetupLog $note 'warn'
        [void] $State.Results.Warnings.Add($note)
    }
    if ($State.Flow -ne 'install') { return }
    $State.Results.Admins = @($made + $name | Select-Object -Unique)
    Save-SetupRecord $State { param($record) $record.admins = @($State.Results.Admins) }
}

function Protect-SetupFolder {
    <# A folder for private keys: no inherited permissions; this account, SYSTEM and the administrators only. #>
    param([string] $Path)
    New-Item -ItemType Directory -Path $Path -Force | Out-Null
    $security = New-Object System.Security.AccessControl.DirectorySecurity
    $security.SetAccessRuleProtection($true, $false)
    $inherit = [System.Security.AccessControl.InheritanceFlags] 'ContainerInherit, ObjectInherit'
    $none = [System.Security.AccessControl.PropagationFlags]::None
    foreach ($sid in @([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')) {
        $who = New-Object System.Security.Principal.SecurityIdentifier $sid
        $security.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($who, 'FullControl', $inherit, $none, 'Allow')))
    }
    [System.IO.Directory]::SetAccessControl($Path, $security)
}

function Find-SetupAdoptableOrigin {
    <#
        A self-signed certificate an HTTPS host in WampServer's file already serves - an
        origin made by hand and pinned on a VPS. Taking it over keeps that VPS working; a
        new one would show its maintenance page until the new certificate is installed there.
    #>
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
        # The name says nothing about the site or the program on purpose: this certificate is
        # what a scanner sees if it ever reaches the home address.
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
            $State.Results.CertificateAdopted = $true
            return
        }
    }
    Invoke-SetupChange -What (T 'log.cert.folder' $folder) -Do { Protect-SetupFolder $folder } | Out-Null
    Save-SetupCertificate $State $certificate $key
    # A server certificate, not an authority. `req -x509` with WampServer's openssl.cnf adds its
    # v3_ca extensions (CA:TRUE), and Firefox refuses a CA certificate presented by a server with no
    # way to proceed (MOZILLA_PKIX_ERROR_CA_CERT_USED_AS_END_ENTITY): for a self-signed site that is
    # every Firefox visitor, for the origin certificate whoever opens the home address directly. So
    # a minimal config of our own (no extension in it twice, which OpenSSL 1.1.1 refuses with
    # -addext); the VPS pins the certificate itself, so CA:FALSE changes nothing there.
    $config = Join-Path ([System.IO.Path]::GetTempPath()) ('tryhackx-certificate-' + [guid]::NewGuid().ToString('N') + '.cnf')
    # No keyUsage: OpenSSL before 1.1.1h (Ubuntu 20.04 on a VPS) does not accept a self-issued
    # certificate whose keyUsage lacks keyCertSign as its own trust anchor, and the pin is exactly that.
    # authorityKeyIdentifier, as on Debian: while a VPS trusts the old and the new certificate at once
    # (a replacement without downtime), two "CN=origin" without it make OpenSSL reject the first one in
    # the file - measured with WampServer's OpenSSL 3.5.1 on 13.11.2026; with it both verify in either order.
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
    $State.Results.CertificateCreated = $true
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
    <#
        Public modes (VPS, own domain): Apache and PHP stop naming themselves. Stock
        WampServer sends "Apache/2.4.x (Win64) OpenSSL/... PHP/..." in every answer and signs
        its error pages. Each file is backed up and rolled back with the rest of the Apache
        changes; the bytes around the edited lines stay as they were (Latin-1 round trip).
    #>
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

    # Another alias file that defines the same routes for a different tree cannot
    # stay: Apache would serve whichever it read last.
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
    $State.Results.VhostsManaged = ([bool] $vhosts.changed -or [bool] $vhosts.info.managed)
}

function Step-ApacheTest {
    param([hashtable] $State)
    $apache = $State.Env.Wamp.Apache
    # The configuration file is named, not left to the default: it is the one this run
    # edited, whatever ServerRoot the binary was built with.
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

function Get-SetupFirewallRules {
    <# The rules an access mode needs: data, so the summary page can list exactly what the step creates. #>
    param([hashtable] $Access)
    $rules = @()
    # A home-network rule holds on private networks only: "local subnet" on a hotel or
    # cafe network would otherwise open the server to everyone sitting there (audit P3-8).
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
    # Our own rules are always rebuilt from nothing. What is there is asked of Windows
    # now, not taken from the first look at the machine: a second attempt after a
    # failed one must not trip over rules the first attempt created.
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
        # "This computer only" leaves the firewall alone, and "own domain" opens the ports to everybody
        # anyway: rules an earlier, narrower mode switched off come back - but not one that keeps out
        # the very devices this mode is for.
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

function Test-SetupServiceUp {
    param([hashtable] $State)
    if ([bool] (Get-SetupHealth ([int] $State.ServicePort)).Running) { return $true }
    return ([string] (Get-SetupTaskInfo ([string] $State.Names.ServiceTask)).State -eq 'Running')
}

function Step-StopService {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    # The package's own script, here and at the start: the installed one may be older and take a service between two restarts for a stopped one.
    $script = Join-Path $State.SourceRoot 'scripts\stop-stage-windows.ps1'
    if (-not (Test-Path -LiteralPath $paths.Config)) {
        Write-SetupLog (T 'log.service.nothingToStop') 'ok'
        return
    }
    if (-not $script:SetupContext.DryRun -and -not $State.Results.ServiceStopped) { $State.Results.ServiceStopped = (Test-SetupServiceUp $State) }
    if ($State.Flow -eq 'update') { Set-SetupUpdateMarker $State @{ site_open = $false; service = 'stopped' } }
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
    param([hashtable] $State)
    $name = [string] $State.Names.MaintenanceTask
    Invoke-SetupChange -What "Start-ScheduledTask -TaskName '$name'" -Do {
        $before = (Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue).LastRunTime
        Start-ScheduledTask -TaskName $name -ErrorAction Stop
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        do {
            if ((Get-SetupTaskInfo $name).State -eq 'Running' -or (Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue).LastRunTime -ne $before) { return }
            Start-Sleep -Milliseconds 300
        } while ([DateTime]::UtcNow -lt $deadline)
        Write-SetupLog (T 'log.scan.notStarted' $name) 'warn'
        [void] $State.Results.Warnings.Add((T 'log.scan.notStarted' $name))
    } | Out-Null
    $State.Results.MaintenanceStopped = $false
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
    # An installation set up by hand keeps its periodic run exactly as it was made: a repair
    # brings back what is broken, it does not start what the owner chose not to run (the
    # weekly digest comes with -PhpPath).
    $manual = (-not ($State.SavedState -and $State.SavedState.access))
    $existing = $State.Env.Existing.MaintenanceTask
    if (@('repair', 'update') -contains $State.Flow -and $manual -and $existing -and $existing.Exists) {
        Write-SetupLog (T 'log.tasks.keptMaintenance' $State.Names.MaintenanceTask) 'ok'
        return
    }
    $maintenance = $common + @((Join-Path $paths.Scripts 'register-maintenance-task-windows.ps1'), '-TaskName', [string] $State.Names.MaintenanceTask, '-Replace')
    if ($State.Env.Wamp.Php.Exe) { $maintenance += @('-PhpPath', [string] $State.Env.Wamp.Php.Exe) }
    Invoke-SetupCommand -File $powershell -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 120 -Uninterruptible -Arguments $maintenance | Out-Null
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
    if ($State.Flow -eq 'update' -and (Test-Path -LiteralPath $paths.UpdateFile)) { Set-SetupUpdateMarker $State @{ service = 'running' } }
    Invoke-SetupCommand -File (Get-SetupPowerShell) -WorkingDirectory $paths.Root -OemOutput -TimeoutSeconds 180 -Arguments @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $State.SourceRoot 'scripts\start-stage-windows.ps1'),
        '-TaskName', [string] $State.Names.ServiceTask, '-WaitSeconds', '60', '-ProjectRoot', $paths.Root
    ) | Out-Null
    $State.Results.ServiceStopped = $false
}

function Step-StartService {
    param([hashtable] $State)
    Start-SetupMediaService $State
    $scanFollows = ($State.Options.StartScan -and @('install', 'folders') -contains $State.Flow)
    if ($State.Results.MaintenanceStopped -and -not $scanFollows) { Start-SetupMaintenance $State }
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

function Step-VpsBundle {
    param([hashtable] $State)
    $paths = Get-SetupPaths $State
    $access = $State.Access
    $request = @{
        template_dir = $paths.VpsTemplates; output_dir = $paths.BundleDir; host_name = [string] $access.HostName
        home_address = [string] $access.HomeAddress; vps_addresses = @($access.VpsAddresses); lan_address = [string] $State.Env.Lan.Address
        certificate = $paths.OriginCert; generated = (Get-Date).ToString('yyyy-MM-dd'); dry_run = [bool] $script:SetupContext.DryRun
    }
    # The guide says "only the VPS gets in" only when that is true: no general Apache rule left on
    # and no firewall profile switched off (audit P2-6).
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
        $State.Results.CertificateNotAfter = $request.certificate_not_after
    } catch { }
    $answer = Invoke-SetupHelper -Python (Get-SetupHelperPython $State) -Command 'vps-bundle' -Request $request
    $level = if ($script:SetupContext.DryRun) { 'dry' } else { 'ok' }
    Write-SetupLog (T 'log.bundle.files' $paths.BundleDir (@($answer.files) -join ', ')) $level
    $State.Results.CertificateFingerprint = [string] $answer.fingerprint
    # Windows opens nothing with a .md file; a .txt twin of each guide opens in Notepad with a
    # double-click, and the finish page has a button for it (audit P3-23).
    $guide = if ($script:SetupContext.Language -eq 'en') { 'VPS-GUIDE' } else { 'INSTRUKCJA-VPS' }
    foreach ($name in @('INSTRUKCJA-VPS', 'VPS-GUIDE')) {
        $markdown = Join-Path $paths.BundleDir ($name + '.md')
        if ($script:SetupContext.DryRun -or -not (Test-Path -LiteralPath $markdown)) { continue }
        Copy-Item -LiteralPath $markdown -Destination (Join-Path $paths.BundleDir ($name + '.txt')) -Force
    }
    $State.Results.GuideFile = Join-Path $paths.BundleDir ($guide + '.txt')
}

function Step-FirstScan {
    param([hashtable] $State)
    # A run that is still going does not know the folders just changed, and the task never starts a second one beside it.
    Stop-SetupMaintenance $State
    Start-SetupMaintenance $State
    $State.Results.ScanStarted = $true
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
        product_version = [string] $State.Version
        installed_at = $(if ($saved.installed_at) { $saved.installed_at } else { (Get-Date).ToString('s') })
        updated_at = (Get-Date).ToString('s')
        root = $paths.Root
        wamp = [string] $State.Env.Wamp.InstallDir
        service_port = [int] $State.ServicePort
        tasks = @{ service = [string] $State.Names.ServiceTask; maintenance = [string] $State.Names.MaintenanceTask }
        alias_file = $(if ($results.AliasFile) { $results.AliasFile } else { $saved.alias_file })
        vhosts_managed = $(if ($null -ne $results.VhostsManaged) { [bool] $results.VhostsManaged } else { [bool] $saved.vhosts_managed })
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
    if ($State.Flow -eq 'update') { Clear-SetupUpdateMarker $State }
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
    # The three newest copies stay, and only once the update works: until then the oldest one may be the only good one.
    if ($State.Flow -eq 'update' -and $State.Results.DatabaseBackup -and @($checks | Where-Object { -not $_.Ok }).Count -eq 0) {
        foreach ($old in @(Get-SetupDatabaseCopies $State | Where-Object { $_.Name -like "$($State.Database.Name)-*-before-*.sql" } | Select-Object -Skip 3)) {
            Invoke-SetupChange -What "Remove-Item '$($old.FullName)'" -Do { Remove-Item -LiteralPath $old.FullName -Force } | Out-Null
        }
    }
}

# -- uninstall ---------------------------------------------------------------------------------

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

function Step-DropDatabase {
    param([hashtable] $State)
    $database = $State.Database
    $name = [string] $database.Name; $user = [string] $database.User
    if ($name -notmatch '^[A-Za-z0-9_]{1,64}$' -or $user -notmatch '^[A-Za-z0-9_]{1,32}$') { throw (T 'db.error.name') }
    if ($State.Uninstall.ConfirmText -cne $name) { throw (T 'uninstall.error.confirm') }
    $sql = "DROP DATABASE IF EXISTS ``$name``;`n"
    $note = "DROP DATABASE $name"
    if ((Get-SetupUninstall $State).Account) {
        $sql += "DROP USER IF EXISTS '$user'@'localhost';`nDROP USER IF EXISTS '$user'@'127.0.0.1';`n"
        $note += "; DROP USER $user@localhost, $user@127.0.0.1"
    } else { Write-SetupLog (T 'plan.remove.accountStays' $user) 'ok' }
    Invoke-SetupMySql -Database $database -Sql $sql -Change -Note $note | Out-Null
}

function Step-RemoveData {
    <# Only inside the installation folder, and only what the server made for itself. Media folders are never opened. #>
    param([hashtable] $State)
    $root = [System.IO.Path]::GetFullPath($State.TargetRoot).TrimEnd('\')
    # What the server made for itself, by name. Anything else somebody put into
    # runtime\ (a bundled FFmpeg, for one) is not ours to delete.
    $takes = Get-SetupUninstall $State
    $targets = @()
    if ($takes.Data) {
        $targets += @('.venv', 'logs', 'runtime\sessions', 'runtime\thumbnails', 'runtime\subtitles', 'runtime\audio', 'runtime\filmweb-cache', 'runtime\stats', 'runtime\vps-bundle',
            'runtime\transfer-stage.json', 'runtime\transfer-stage.pid', $script:SetupNames.UpdateFile)
    }
    if ($takes.Config) {
        $targets += @('config\config.local.toml', 'config\origin', 'config\tls', $script:SetupNames.PendingFile, $script:SetupNames.StateFile)
        # The copies the helper keeps before each change hold the same database password and
        # transfer key: "remove the configuration" means them too (audit P3-11).
        foreach ($copy in @(Get-ChildItem -LiteralPath (Join-Path $root 'config') -Filter 'config.backup-*.local.toml' -File -ErrorAction SilentlyContinue)) {
            $targets += ('config\' + $copy.Name)
        }
        # Earlier runs' copies of server files go; this run's own stay as the record of what it just changed.
        $current = if ($State.BackupDir) { [System.IO.Path]::GetFullPath($State.BackupDir).TrimEnd('\') } else { '' }
        foreach ($run in @(Get-ChildItem -LiteralPath (Join-Path $root 'backups\installer') -Directory -ErrorAction SilentlyContinue)) {
            if ($run.FullName.TrimEnd('\') -ine $current) { $targets += ('backups\installer\' + $run.Name) }
        }
    }
    if ($State.Uninstall.RemoveCopies) { $targets += 'backups\database' }
    foreach ($relative in $targets) {
        $path = Join-Path $root $relative
        if (-not (Test-Path -LiteralPath $path)) { continue }
        Invoke-SetupChange -What "Remove-Item -Recurse -Force '$path'" -Do { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop } | Out-Null
    }
}

# -- the plan ----------------------------------------------------------------------------------

function New-SetupStep {
    param([string] $Id, [string] $Run, [string[]] $Details = @())
    return @{ Id = $Id; Title = (T ('step.' + $Id)); Run = $Run; Details = @($Details) }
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
    <# The steps for a flow: install, folders, access, admin, update, repair, uninstall or cleanup. #>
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
            # A VPS already in front pins the certificate it has: a new one leaves it on its
            # maintenance page until the new origin.crt is installed there.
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
            # A new version may bring a new Apache template, new task scripts and new migrations:
            # all of it is laid out again, and the database is copied before anything touches it (audit P3-12).
            $wizardMade = [bool] ($State.SavedState -and $State.SavedState.access)
            $steps += New-SetupStep 'settings' 'Step-CheckSettings' @((T 'plan.settings' $paths.Config))
            if ($buildStep) { $steps += $buildStep }
            $steps += New-SetupStep 'packages' 'Step-DownloadPackages' @((T 'plan.packages'))
            $steps += New-SetupStep 'stop' 'Step-StopService' @((T 'plan.stop'), (T 'plan.stop.site'))
            if ($State.Options.BackupDatabase) {
                $steps += New-SetupStep 'db-backup' 'Step-DatabaseBackup' @((T 'plan.db.backup' $State.Database.Name (Join-Path $paths.Root 'backups\database')))
            }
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
        'repair' {
            $wizardMade = [bool] ($State.SavedState -and $State.SavedState.access)
            # What the installation set up and a move, a restore or an accident can take away (audit P2-9).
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
    <#
        Runs the steps in order and stops at the first that fails. Reports through
        the event sink: { Type = 'step'; Id; Status } and the log. Returns
        @{ Ok; FailedStep; Error }.
    #>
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
    if ($State.Flow -eq 'update') {
        $marker = Read-SetupJsonFile (Get-SetupPaths $State).UpdateFile
        if ($marker -and $marker.copied) { Set-SetupUpdateMarker $State @{ site_open = $true } } else { Clear-SetupUpdateMarker $State }
    }
    return $Result
}
