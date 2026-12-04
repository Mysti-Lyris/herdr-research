<#
.SYNOPSIS
    Zero-interference bootstrap for Herdr + Synapse v2 into %USERPROFILE%\.herdr-research-v2.
    Never modifies v1 (%USERPROFILE%\.herdr-research) or desktop configs (~/.codex, ~/.gemini/config, ~/.dsh).
#>
param(
    [string]$V2Root = "$env:USERPROFILE\.herdr-research-v2",
    [string]$DragonModel = "gpt-6.2-sol",
    [ValidateSet("dsh_remote", "local")][string]$BackendMode = "dsh_remote",
    [switch]$SkipCredCopy,
    [switch]$SkipDshRemote
)

$ErrorActionPreference = "Stop"

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

$srcRoot = Split-Path -Parent $PSScriptRoot

Write-Host "==> Bootstrapping Herdr + Synapse v2 into: $V2Root"
$dirs = @(
    $V2Root,
    (Join-Path $V2Root "bin"),
    (Join-Path $V2Root "core"),
    (Join-Path $V2Root "configs"),
    (Join-Path $V2Root "docs"),
    (Join-Path $V2Root "scripts"),
    (Join-Path $V2Root "tests"),
    (Join-Path $V2Root "templates\synapse\prompts"),
    (Join-Path $V2Root "templates\synapse\docs"),
    (Join-Path $V2Root "agy-config"),
    (Join-Path $V2Root "codex-home"),
    (Join-Path $V2Root "dsh-home")
)
foreach ($d in $dirs) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

# 1. Sync code & templates
Copy-Item -Force (Join-Path $srcRoot "synapse.py") (Join-Path $V2Root "synapse.py")
Copy-Item -Force (Join-Path $srcRoot "synapse_daemon.py") (Join-Path $V2Root "synapse_daemon.py")
Copy-Item -Force (Join-Path $srcRoot "fish_pane.py") (Join-Path $V2Root "fish_pane.py")
Copy-Item -Force (Join-Path $srcRoot "herdr_web_host.py") (Join-Path $V2Root "herdr_web_host.py")
Copy-Item -Force (Join-Path $srcRoot "README.md") (Join-Path $V2Root "README.md")
Copy-Item -Force -Recurse (Join-Path $srcRoot "core\*") (Join-Path $V2Root "core")
Copy-Item -Force -Recurse (Join-Path $srcRoot "configs\*") (Join-Path $V2Root "configs")
if (Test-Path (Join-Path $srcRoot "docs")) { Copy-Item -Force -Recurse (Join-Path $srcRoot "docs\*") (Join-Path $V2Root "docs") }
Copy-Item -Force -Recurse (Join-Path $srcRoot "scripts\*") (Join-Path $V2Root "scripts")
if (Test-Path (Join-Path $srcRoot "tests")) { Copy-Item -Force -Recurse (Join-Path $srcRoot "tests\*") (Join-Path $V2Root "tests") }
Copy-Item -Force -Recurse (Join-Path $srcRoot "templates\*") (Join-Path $V2Root "templates")

# Seed machine_profile.json and dsh-fish.patch.yml if not already customized
$profDst = Join-Path $V2Root "machine_profile.json"
if (-not (Test-Path $profDst)) {
    $profTpl = if ($BackendMode -eq "local" -and (Test-Path (Join-Path $srcRoot "configs\machine_profile.local.example.json"))) {
        Join-Path $srcRoot "configs\machine_profile.local.example.json"
    } else {
        Join-Path $srcRoot "configs\machine_profile.example.json"
    }
    Copy-Item $profTpl $profDst
    Write-Host "==> Created default $profDst (mode=$BackendMode)"
}
$fishPatchDst = Join-Path $V2Root "configs\dsh-fish.patch.yml"
$fishPatchEx = Join-Path $srcRoot "configs\dsh-fish.patch.example.yml"
if ((-not (Test-Path $fishPatchDst)) -and (Test-Path $fishPatchEx)) {
    Copy-Item $fishPatchEx $fishPatchDst
    Write-Host "==> Seeded default $fishPatchDst from example (edit for your model/provider)"
}

# 2. Resolve binaries & generate shims in $V2Root\bin
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")

# 2a. Herdr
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
if (-not $herdrExe) { throw "herdr.exe not found in PATH or ~/.herdr." }
Write-Host "==> herdr -> $herdrExe"

# 2b. Antigravity CLI (agy)
$agyExe = "$env:LOCALAPPDATA\agy\bin\agy.exe"
if (-not (Test-Path $agyExe) -and (Get-Command agy -ErrorAction SilentlyContinue)) {
    $agyExe = (Get-Command agy).Source
}
if (-not (Test-Path $agyExe)) { throw "agy.exe not found at '$agyExe' or PATH." }
"@echo off`r`n`"$agyExe`" %*" | Set-Content -Encoding ASCII (Join-Path $V2Root "bin\agy.cmd")
Write-Host "==> agy.cmd -> $agyExe"

# 2c. Codex CLI
$codexExe = $null
$codexCandidates = Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin" -Recurse -Filter "codex.exe" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending
if ($codexCandidates) {
    $codexExe = $codexCandidates[0].FullName
} elseif (Get-Command codex.exe -ErrorAction SilentlyContinue) {
    $codexExe = (Get-Command codex.exe).Source
} elseif (Get-Command codex -ErrorAction SilentlyContinue) {
    $codexExe = (Get-Command codex).Source
}
if (-not $codexExe) { throw "codex.exe not found under $env:LOCALAPPDATA\OpenAI\Codex\bin or PATH." }
"@echo off`r`n`"$codexExe`" %*" | Set-Content -Encoding ASCII (Join-Path $V2Root "bin\codex.cmd")
Write-Host "==> codex.cmd -> $codexExe"

# 2d. Python 3.12+ (skipping WindowsApps stub)
$pyCandidates = @(
    "$env:USERPROFILE\.local\bin\python3.12.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
    (Get-Command python3.12 -ErrorAction SilentlyContinue).Source,
    (Get-Command python -ErrorAction SilentlyContinue).Source
) | Where-Object { $_ -and (Test-Path $_) -and ($_ -notmatch "WindowsApps\\python") }
$pyExe = $pyCandidates | Select-Object -First 1
if (-not $pyExe) { throw "Real Python 3.12+ executable not found in PATH." }
"@echo off`r`n`"$pyExe`" %*" | Set-Content -Encoding ASCII (Join-Path $V2Root "bin\python3.12.cmd")
Write-Host "==> python3.12.cmd -> $pyExe"

# 3. Copy credentials read-only from host desktop profiles if not already present in v2 isolated dirs
$codexHome = Join-Path $V2Root "codex-home"
$agyConfig = Join-Path $V2Root "agy-config"
$dshHome = Join-Path $V2Root "dsh-home"

if (-not $SkipCredCopy) {
    $dshCredSrc = "$env:USERPROFILE\.dsh\.credentials.yaml"
    $dshCredDst = Join-Path $dshHome ".credentials.yaml"
    if ((Test-Path $dshCredSrc) -and (-not (Test-Path $dshCredDst))) {
        Copy-Item $dshCredSrc $dshCredDst
        Write-Host "==> Copied host DSH credentials into isolated v2 dsh-home."
    }
    $codexAuthSrc = "$env:USERPROFILE\.codex\auth.json"
    $codexAuthDst = Join-Path $codexHome "auth.json"
    if ((Test-Path $codexAuthSrc) -and (-not (Test-Path $codexAuthDst))) {
        Copy-Item $codexAuthSrc $codexAuthDst
        Write-Host "==> Copied host Codex auth into isolated v2 codex-home."
    }
    $hostRw = "$env:USERPROFILE\.dsh\remote-workspaces"
    $v2Rw = Join-Path $dshHome "remote-workspaces"
    if (Test-Path $hostRw) {
        New-Item -ItemType Directory -Force -Path $v2Rw | Out-Null
        foreach ($rf in @("machines.json", "known_hosts.json")) {
            $s = Join-Path $hostRw $rf
            $d = Join-Path $v2Rw $rf
            if ((Test-Path $s) -and (-not (Test-Path $d))) {
                Copy-Item $s $d
                Write-Host "==> Copied $rf into isolated v2 dsh-home\remote-workspaces."
            }
        }
        $secSrc = Join-Path $hostRw ".secrets"
        $secDst = Join-Path $v2Rw ".secrets"
        if ((Test-Path $secSrc) -and (-not (Test-Path $secDst))) {
            Copy-Item $secSrc $secDst -Recurse
        }
    }
}

# 4. Initialize isolated codex-home/config.toml (preserving existing [projects.*] entries)
$codexCfgPath = Join-Path $codexHome "config.toml"
$existingProjects = ""
if (Test-Path $codexCfgPath) {
    $oldCfg = Get-Content $codexCfgPath -Raw -Encoding UTF8
    $idx = $oldCfg.IndexOf("[projects.")
    if ($idx -ge 0) { $existingProjects = "`r`n" + $oldCfg.Substring($idx).Trim() + "`r`n" }
}
$baseCodexConfig = @"
model = "$DragonModel"
model_reasoning_effort = "high"
service_tier = "default"
approval_policy = "never"
sandbox_mode = "danger-full-access"

[features]
hooks = true

[windows]
sandbox = "unelevated"
"@ + $existingProjects
Write-Utf8NoBom -Path $codexCfgPath -Content $baseCodexConfig

# 5. Install isolated Herdr hooks (zero touch on ~/.codex & ~/.gemini/config)
Write-Host "==> Installing isolated Herdr hooks into $V2Root..."
$env:CODEX_HOME = $codexHome
$env:ANTIGRAVITY_CLI_CONFIG_DIR = $agyConfig
try {
    & $herdrExe integration install codex
    & $herdrExe integration install antigravity-cli
} finally {
    Remove-Item Env:CODEX_HOME, Env:ANTIGRAVITY_CLI_CONFIG_DIR -ErrorAction SilentlyContinue
}

# 6. Install dsh-remote into isolated v2 dsh-home headless profile
$dshCmd = "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
if (-not (Test-Path $dshCmd)) {
    $foundDsh = Get-Command dsh -ErrorAction SilentlyContinue
    if ($foundDsh) { $dshCmd = $foundDsh.Source }
}
if (-not $SkipDshRemote -and (Test-Path $dshCmd)) {
    $dshRemoteMod = Join-Path $dshHome "profiles\headless\node_modules\dsh-remote"
    $env:DSH_HOME = $dshHome
    try {
        if (-not (Test-Path $dshRemoteMod)) {
            Write-Host "==> Installing dsh-remote into isolated v2 dsh-home headless profile..."
            & $dshCmd plugin --profile headless add dsh-remote
        } else {
            Write-Host "==> dsh-remote already installed in $dshHome\profiles\headless"
        }
        $headlessPatch = Join-Path $dshHome "profiles\headless\cordis.patch.yml"
        if (-not (Test-Path (Join-Path $dshHome "profiles\headless"))) {
            New-Item -ItemType Directory -Force -Path (Join-Path $dshHome "profiles\headless") | Out-Null
        }
        $patchContent = @"
# Isolated headless patch for @fish v2 (dsh-remote enabled, manual updates)
- id: dsh-remote
  name: dsh-remote
  config:
    updateMode: manual
    remoteSandbox: inherit
"@
        Write-Utf8NoBom -Path $headlessPatch -Content $patchContent
    } finally {
        Remove-Item Env:DSH_HOME -ErrorAction SilentlyContinue
    }
}

Write-Host "`n==> Bootstrap v2 complete! Next steps:"
Write-Host "    1) Review/edit $profDst for your AutoDL host/mirror."
Write-Host "    2) Launch on any repo via: $V2Root\scripts\launch_team_v2.ps1 -ProjectDir <RepoPath> -FishMirrorDir <MirrorPath>"