param([switch]$BackendOnly, [switch]$CheckOnly, [switch]$Usb)
& (Join-Path $PSScriptRoot 'Start AksharBuddy.ps1') @PSBoundParameters
