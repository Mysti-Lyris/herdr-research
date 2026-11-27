<#
.SYNOPSIS
    Switch active AutoDL remote server for @fish (dsh-remote) while keeping local mirror workspace path unchanged.
#>
param(
    [Parameter(Mandatory = $true)][string]$ProjectDir,
    [Parameter(Mandatory = $true)][string]$HostName,
    [int]$Port = 22,
    [string]$Username = "root",
    [string]$RemotePath = "",
    [string]$Alias = "",
    [string]$GpuSpec = "AutoDL GPU",
    [string]$MirrorDir = "",
    [string]$V2Root = "$env:USERPROFILE\.herdr-research-v2",
    [switch]$UpdateMeta,
    [switch]$ReleaseOldLease
)

$ErrorActionPreference = "Stop"
$py = if (Test-Path (Join-Path $V2Root "bin\python3.12.cmd")) { Join-Path $V2Root "bin\python3.12.cmd" } else { "python3.12" }
$syn = Join-Path $V2Root "synapse.py"
if (-not (Test-Path $syn)) { $syn = Join-Path (Split-Path -Parent $PSScriptRoot) "synapse.py" }

$argsList = @(
    $syn, "switch-remote",
    "--project", $ProjectDir,
    "--host", $HostName,
    "--port", "$Port",
    "--username", $Username,
    "--gpu-spec", $GpuSpec,
    "--v2-root", $V2Root
)
if ($RemotePath) { $argsList += @("--remote-path", $RemotePath) }
if ($Alias) { $argsList += @("--alias", $Alias) }
if ($MirrorDir) { $argsList += @("--mirror-dir", $MirrorDir) }
if ($UpdateMeta) { $argsList += "--update-meta" }
if ($ReleaseOldLease) { $argsList += "--release-old-lease" }

& $py @argsList
