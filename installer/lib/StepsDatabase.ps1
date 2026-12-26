<#
    Steps on the database, as its administrator.
    Every step can be run again: nothing here assumes it is the first attempt.
    Pure ASCII: translated text lives in installer\lang\*.psd1.
#>

# The server's own databases and phpMyAdmin's. Whatever an installation creates, its uninstall drops.
$script:SetupForeignDatabases = @('mysql', 'sys', 'information_schema', 'performance_schema', 'phpmyadmin')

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
        SQL through WampServer's client as the administrator: the password in a private option file, the statements on standard input.
        A dry run logs -Note in place of what -Change marks.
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

function Get-SetupGrantName {
    <# The database's name as a GRANT has to spell it: "_" alone stands for any character. With partial_revokes MySQL reads names letter by letter. #>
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
    <# The "Test connection" button: signs in as the administrator and only looks. #>
    param([hashtable] $Database)
    $name = [string] $Database.Name
    $user = [string] $Database.User
    if ($name -notmatch '^[A-Za-z0-9_]{1,64}$') { return @{ Ok = $false; Message = (T 'db.error.name') } }
    if ($user -notmatch '^[A-Za-z0-9_]{1,32}$') { return @{ Ok = $false; Message = (T 'db.error.user') } }
    # Every answer carries its own label, because the client's warnings arrive in the same stream.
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

function Step-DatabaseCreate {
    param([hashtable] $State)
    $database = $State.Database
    $name = [string] $database.Name; $user = [string] $database.User; $password = [string] $database.AppPassword
    $problems = @(Test-SetupDatabaseNames $database)
    if ($problems.Count -gt 0) { throw $problems[0] }
    if ($password -notmatch '^[A-Za-z0-9_-]{20,}$') { throw (T 'db.error.name') }
    # Two accounts with one password: the application arrives from 127.0.0.1 or from localhost, depending on the server. Data rights only.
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
    <# The same rights under the exact name, and the old ones go. What cannot be changed stays: not worth stopping an update. #>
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
    <# The whole database before an update migrates anything, in a folder only the administrators, SYSTEM and this account can open. #>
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
    # Accounts made by an earlier attempt of this installation. The password of one that was here before is not ours to change.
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
