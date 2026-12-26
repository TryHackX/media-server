<#
    What SelfTest.ps1 and ChangeTest.ps1 share: the counter of checks and an imitation of
    WampServer, enough for the text work. Keep this file pure ASCII.
#>

function Check {
    param([string] $Name, [bool] $Condition, [string] $Detail = '')
    $script:Checks++
    if (-not $Condition) { [void] $script:Failures.Add("$Name $Detail".Trim()); Write-Output "FAIL  $Name  $Detail" }
}

function New-ImitationWamp {
    param([string] $Folder)
    $script:wampRoot = Join-Path $Folder 'wamp64'
    $script:apacheDir = Join-Path $wampRoot 'bin\apache\apache2.4.62'
    New-Item -ItemType Directory -Path (Join-Path $apacheDir 'conf\extra'), (Join-Path $apacheDir 'bin'), (Join-Path $wampRoot 'alias') -Force | Out-Null
    $script:ascii = [System.Text.Encoding]::ASCII
    [System.IO.File]::WriteAllText((Join-Path $apacheDir 'conf\httpd.conf'), (@(
                'ServerRoot "${SRVROOT}"', 'Listen 0.0.0.0:80', 'Listen [::0]:80',
                'LoadModule alias_module modules/mod_alias.so', 'LoadModule authz_core_module modules/mod_authz_core.so',
                'LoadModule authz_host_module modules/mod_authz_host.so', 'LoadModule dir_module modules/mod_dir.so',
                'LoadModule env_module modules/mod_env.so', 'LoadModule headers_module modules/mod_headers.so',
                'LoadModule mime_module modules/mod_mime.so', 'LoadModule proxy_module modules/mod_proxy.so',
                'LoadModule proxy_http_module modules/mod_proxy_http.so', '#LoadModule socache_shmcb_module modules/mod_socache_shmcb.so',
                '#LoadModule ssl_module modules/mod_ssl.so', 'Include conf/extra/httpd-vhosts.conf', 'IncludeOptional "${INSTALL_DIR}/alias/*"'
            ) -join "`r`n") + "`r`n", $ascii)
    [System.IO.File]::WriteAllText((Join-Path $apacheDir 'conf\extra\httpd-vhosts.conf'), (@(
                '# Virtual Hosts', '#', '<VirtualHost _default_:80>', '  ServerName localhost', '  ServerAlias localhost',
                '  DocumentRoot "${INSTALL_DIR}/www"', '  <Directory "${INSTALL_DIR}/www/">', '    Require local', '  </Directory>', '</VirtualHost>'
            ) -join "`r`n") + "`r`n", $ascii)
    [System.IO.File]::WriteAllText((Join-Path $wampRoot 'alias\adminer.conf'), "Alias /adminer `"c:/wamp64/apps/adminer/`"`r`n", $ascii)
}

function New-TestState {
    param([string] $Mode, [string] $Target)
    $state = New-SetupSampleState -SourceRoot $Repo -Variant 'ok'
    $state.SourceRoot = $Repo
    $state.TargetRoot = $Target
    $apache = $state.Env.Wamp.Apache
    $apache.Dir = $apacheDir
    $apache.Httpd = Join-Path $apacheDir 'bin\httpd.exe'
    $apache.Conf = Join-Path $apacheDir 'conf\httpd.conf'
    $apache.VhostsConf = Join-Path $apacheDir 'conf\extra\httpd-vhosts.conf'
    $apache.OpenSsl = Join-Path $apacheDir 'bin\openssl.exe'
    $apache.OpenSslConf = Join-Path $apacheDir 'conf\openssl.cnf'
    $state.Env.Wamp.InstallDir = $wampRoot
    $state.Env.Wamp.AliasDir = Join-Path $wampRoot 'alias'
    $state.Env.Python = @{ Found = $true; Ok = $true; Exe = $Python; Version = '3.x' }
    foreach ($root in $state.Roots) {
        if (-not $root.Id) { $root.Id = 'nagrania_z_wakacji' }
        $root.Path = Join-Path $Work ('libraries\' + $root.Id)
        New-Item -ItemType Directory -Path $root.Path -Force | Out-Null
    }
    Set-SetupSampleAccess $state $Mode
    if ($Mode -eq 'direct') { $state.Access.SelfSigned = $true; $paths = Get-SetupPaths $state; $state.Access.CertificateFile = $paths.SelfCert; $state.Access.KeyFile = $paths.SelfKey }
    if ($Mode -eq 'vps') { $state.Access.AllowLan = $true }
    $state.Database.AppPassword = New-SetupPassword
    $state.Admin.Password = 'self-test-' + (New-SetupPassword).Substring(0, 12)
    $state.Database.AdminPassword = 'root-' + (New-SetupPassword).Substring(0, 12)
    foreach ($secret in @($state.Database.AppPassword, $state.Admin.Password, $state.Database.AdminPassword)) { Add-SetupSecret $secret }
    return $state
}
