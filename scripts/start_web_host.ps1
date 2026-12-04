<#
.SYNOPSIS
    Host Herdr + Synapse v2.3 on a loopback TCP port for external port forwarding.
#>
param(
    [Parameter(Mandatory = $true)][string]$ProjectDir,
    [int]$Port = 8765,
    [string]$BindHost = "127.0.0.1",
    [string]$Session = "",
    [string]$V2Root = "$env:USERPROFILE\.herdr-research-v2",
    [string]$Password = "",
    [switch]$NoAuth,
    [switch]$ReadOnly,
    [switch]$NoPiEvolve,
    [switch]$RotateToken,
    [switch]$PrintToken
)

$ErrorActionPreference = "Stop"
$ProjectDir = [System.IO.Path]::GetFullPath($ProjectDir)
if (-not (Test-Path $ProjectDir)) { throw "ProjectDir '$ProjectDir' does not exist." }

$pyDirect = $null
$pyShim = Join-Path $V2Root "bin\python3.12.cmd"
if (Test-Path $pyShim) {
    $pyLine = (Get-Content $pyShim -ErrorAction SilentlyContinue | Select-Object -Skip 1 -First 1)
    if ($pyLine -match '"([^"]+python[^"]*\.exe)"' -and (Test-Path $Matches[1])) {
        $pyDirect = $Matches[1]
    }
}
if (-not $pyDirect) {
    foreach ($cand in @("$env:USERPROFILE\.local\bin\python3.12.exe", "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")) {
        if (Test-Path $cand) { $pyDirect = $cand; break }
    }
}
if (-not $pyDirect) { throw "Python 3.12+ executable not found." }

$herdrExe = $null
if (Get-Command herdr -ErrorAction SilentlyContinue) {
    $herdrExe = (Get-Command herdr).Source
} else {
    $relDir = "$env:USERPROFILE\.herdr\packages\standalone\releases"
    if (Test-Path $relDir) {
        $foundH = Get-ChildItem $relDir -Recurse -Filter "herdr.exe" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($foundH) { $herdrExe = $foundH.FullName }
    }
}
if ($herdrExe) { $env:HERDR_BIN_PATH = $herdrExe }
$env:HERDR_V2_ROOT = $V2Root

$hostPy = Join-Path $V2Root "herdr_web_host.py"
if (-not (Test-Path $hostPy)) { throw "herdr_web_host.py not found at '$hostPy'." }

$argsList = @($hostPy, "--project", $ProjectDir, "--host", $BindHost, "--port", "$Port")
if ($Session) { $argsList += @("--session", $Session) }
if ($Password) { $argsList += @("--password", $Password) }
if ($NoAuth) { $argsList += "--no-auth" }
if ($ReadOnly) { $argsList += "--read-only" }
if ($NoPiEvolve) { $argsList += "--no-pi-evolve" }
if ($RotateToken) { $argsList += "--rotate-token" }
if ($PrintToken) { $argsList += "--print-token" }

& $pyDirect @argsList
