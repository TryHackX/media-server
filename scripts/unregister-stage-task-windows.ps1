[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $TaskName = 'TryHackX Media Transfer Stage'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'say-windows.ps1')
$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $Existing) {
    Write-Output (Say "Zadania $TaskName juz nie ma." "The task $TaskName is already gone.")
    exit 0
}
if ($PSCmdlet.ShouldProcess($TaskName, 'unregister scheduled task')) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
Write-Output (Say "Zadanie $TaskName jest usuniete." "The task $TaskName is removed.")
