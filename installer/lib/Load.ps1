<#
    The files of the wizard, in one place. Dot-source it with the parts that are needed:
        . (Join-Path $InstallerDir 'lib\Load.ps1') -Part 'steps', 'state', 'window'
    Pure ASCII.
#>
param([ValidateSet('steps', 'state', 'preview', 'window')] [string[]] $Part)

$SetupParts = [ordered] @{
    steps = @('Common', 'Detect', 'Validate', 'StepsFiles', 'StepsDatabase', 'StepsApache', 'StepsSystem', 'Plan')
    state = @('State')
    window = @('Ui', 'PagesInstall', 'PagesShared', 'PagesRun', 'PagesMaintain')
    preview = @('Preview')
}
foreach ($SetupPart in @($SetupParts.Keys | Where-Object { $Part -contains $_ })) {
    foreach ($SetupLibrary in $SetupParts[$SetupPart]) { . (Join-Path $PSScriptRoot "$SetupLibrary.ps1") }
}
