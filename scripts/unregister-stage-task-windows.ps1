[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $TaskName = 'TryHackX Media Transfer Stage'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
# "(once)" is there only when start-stage-windows.ps1 was interrupted.
$Existing = @($TaskName, "$TaskName (once)" | Where-Object { Get-ScheduledTask -TaskName $_ -ErrorAction SilentlyContinue })
if ($Existing.Count -eq 0) {
    Write-Output (Say "Zadania $TaskName juz nie ma." "The task $TaskName is already gone.")
    exit 0
}
foreach ($Name in $Existing) {
    if ($PSCmdlet.ShouldProcess($Name, 'unregister scheduled task')) {
        Stop-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    }
}
Write-Output (Say "Zadanie $TaskName jest usuniete." "The task $TaskName is removed.")
