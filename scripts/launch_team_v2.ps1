<#
.SYNOPSIS
    Workspace-agnostic Herdr + Synapse v2 Launcher (@cat / @dragon / @fish + synapse_daemon).
    Supports stable local mirror workspaces bound to switchable AutoDL servers via dsh-remote,
    lossless migration from v1 .synapse workspaces, and per-pane -Repair.
#>
param(
    [Parameter(Mandatory = $true)][string]$ProjectDir,
    [string]$FishMirrorDir = "",
    [string]$DragonWorktree = "",
    [string]$Session = "",
    [string]$V2Root = "$env:USERPROFILE\.herdr-research-v2",
    [string]$CatModel = "gemini-4-hydrogen-xhigh",
    [string]$DragonModel = "gpt-6.2-sol",
    [switch]$UpgradePrompts,
    [switch]$Repair,
    [switch]$Reset,
    [switch]$SkipWorktrees
)

$ErrorActionPreference = "Stop"

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

$ProjectDir = [System.IO.Path]::GetFullPath($ProjectDir)
if (-not (Test-Path $ProjectDir)) { throw "ProjectDir '$ProjectDir' does not exist." }

$projectLeaf = Split-Path $ProjectDir -Leaf
$baseName = ($projectLeaf -replace '-main$','' -replace '-master$','')
if (-not $baseName) { $baseName = $projectLeaf }
$slug = (($baseName.ToLower() -replace '[^a-z0-9]+','-').Trim('-'))
if (-not $slug) { $slug = "project" }
if (-not $Session) { $Session = "$slug-research-v2" }

$parentDir = Split-Path $ProjectDir -Parent
$synDir = Join-Path $ProjectDir ".synapse"
$statePath = Join-Path $synDir "runtime\state.json"
$existingState = $null
if (Test-Path $statePath) {
    try { $existingState = Get-Content $statePath -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
}

$v1WorktreeRoot = Join-Path $parentDir "$baseName-worktrees"
$v2WorktreeRoot = Join-Path $parentDir "$baseName-worktrees-v2"
$defaultDragon = if ($existingState -and $existingState.worktrees -and $existingState.worktrees.dragon -and (Test-Path $existingState.worktrees.dragon)) {
    [string]$existingState.worktrees.dragon
} elseif (Test-Path (Join-Path $v1WorktreeRoot "dragon")) {
    Join-Path $v1WorktreeRoot "dragon"
} else {
    Join-Path $v2WorktreeRoot "dragon"
}
$defaultFish = if ($existingState -and $existingState.worktrees -and $existingState.worktrees.fish -and (Test-Path $existingState.worktrees.fish)) {
    [string]$existingState.worktrees.fish
} elseif (Test-Path (Join-Path $v1WorktreeRoot "fish")) {
    Join-Path $v1WorktreeRoot "fish"
} else {
    Join-Path $v2WorktreeRoot "fish"
}
if (-not $DragonWorktree) { $DragonWorktree = $defaultDragon }
if (-not $FishMirrorDir) { $FishMirrorDir = $defaultFish }
$DragonWorktree = [System.IO.Path]::GetFullPath($DragonWorktree)
$FishMirrorDir = [System.IO.Path]::GetFullPath($FishMirrorDir)
$worktreeRoot = Split-Path $FishMirrorDir -Parent

$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
$binDir = Join-Path $V2Root "bin"
$codexHome = Join-Path $V2Root "codex-home"
$agyConfig = Join-Path $V2Root "agy-config"
$dshHome = Join-Path $V2Root "dsh-home"
$dshPatch = Join-Path $V2Root "configs\dsh-fish.patch.yml"
if (-not (Test-Path $dshPatch)) {
    $dshPatch = Join-Path $V2Root "configs\dsh-fish.patch.example.yml"
}
$profPath = Join-Path $V2Root "machine_profile.json"
$fishBackendMode = "dsh_remote"
if (Test-Path $profPath) {
    try {
        $profObj = Get-Content $profPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($profObj.fish_backend -and $profObj.fish_backend.mode) {
            $fishBackendMode = [string]$profObj.fish_backend.mode
        }
    } catch {}
}
$fishDaemon = Join-Path $V2Root "fish_pane.py"
$synDaemon = Join-Path $V2Root "synapse_daemon.py"

# Prefer direct python.exe to avoid cmd.exe batch Ctrl+C prompts in @fish pane
$pyDirect = $null
$pyShim = Join-Path $binDir "python3.12.cmd"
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
if (-not $pyDirect) { $pyDirect = if (Test-Path $pyShim) { $pyShim } else { "python3.12" } }

$herdrCmd = Get-Command herdr -ErrorAction SilentlyContinue
$herdrExe = if ($herdrCmd) { $herdrCmd.Source } else { $null }
if (-not $herdrExe) {
    $relDir = "$env:USERPROFILE\.herdr\packages\standalone\releases"
    if (Test-Path $relDir) {
        $foundH = Get-ChildItem $relDir -Recurse -Filter "herdr.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($foundH) { $herdrExe = $foundH.FullName }
    }
}
if (-not $herdrExe) { throw "herdr.exe not found in PATH or ~/.herdr." }

# Auto-refresh codex.cmd shim so Codex Desktop upgrades never break @dragon
$codexShim = Join-Path $binDir "codex.cmd"
$codexNeedRefresh = $true
if (Test-Path $codexShim) {
    $shimLine = (Get-Content $codexShim -ErrorAction SilentlyContinue | Select-Object -Skip 1 -First 1)
    if ($shimLine -match '"([^"]+codex\.exe)"' -and (Test-Path $Matches[1])) {
        $codexNeedRefresh = $false
    }
}
if ($codexNeedRefresh) {
    $codexExe = $null
    $codexCandidates = Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin" -Recurse -Filter "codex.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
    if ($codexCandidates) {
        $codexExe = $codexCandidates[0].FullName
    } elseif (Get-Command codex.exe -ErrorAction SilentlyContinue) {
        $codexExe = (Get-Command codex.exe).Source
    }
    if (-not $codexExe) { throw "codex.exe not found." }
    "@echo off`r`n`"$codexExe`" %*" | Set-Content -Encoding ASCII $codexShim
}

$panePath = "$binDir;$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\agy\bin;$(Split-Path $herdrExe -Parent);$env:Path"

# 1. Initialize or upgrade .synapse v2 structure & render templates
foreach ($sub in @("prompts", "docs", "manifests", "specs", "artifacts", "bridges", "runtime\inboxes", "runtime\sessions", "runtime\logs", "runtime\locks")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $synDir $sub) | Out-Null
}

$isV1Upgrade = [bool]($UpgradePrompts -or ($existingState -and (-not $existingState.schema_version -or [int]$existingState.schema_version -lt 2)))
if ($isV1Upgrade) {
    $archDir = Join-Path $synDir "archive-v1"
    New-Item -ItemType Directory -Force -Path (Join-Path $archDir "prompts") | Out-Null
    if ((Test-Path (Join-Path $synDir "CHARTER.md")) -and (-not (Test-Path (Join-Path $archDir "CHARTER.md")))) {
        Copy-Item (Join-Path $synDir "CHARTER.md") (Join-Path $archDir "CHARTER.md")
    }
    foreach ($pn in @("cat.md", "dragon.md", "fish.md")) {
        $sp = Join-Path $synDir "prompts\$pn"
        $dp = Join-Path $archDir "prompts\$pn"
        if ((Test-Path $sp) -and (-not (Test-Path $dp))) { Copy-Item $sp $dp }
    }
    if ((Test-Path $statePath) -and (-not (Test-Path (Join-Path $archDir "state.json")))) {
        Copy-Item $statePath (Join-Path $archDir "state.json")
    }
    Write-Host "==> Backed up v1 .synapse docs/state to $archDir"
}

$tplRoot = Join-Path $V2Root "templates\synapse"
$upgradeOverwrite = @(
    "CHARTER.md",
    "prompts\cat.md",
    "prompts\dragon.md",
    "prompts\fish.md",
    "docs\proposal_ir_template.md",
    "docs\spec_template.md",
    "docs\decision_card_template.md",
    "docs\context_bridge_template.md",
    "docs\survey_brief_template.md",
    "docs\support_probe_template.md",
    "docs\observation_feed_template.md",
    "docs\idea_catalyst_card_template.md",
    "docs\verification_bundle_template.md",
    "docs\research_state_guide.md",
    "docs\research_mde_template.md"
)
$tplFiles = @(
    "CHARTER.md",
    "PROJECT_STATE.md",
    "prompts\cat.md",
    "prompts\dragon.md",
    "prompts\fish.md",
    "docs\proposal_ir_template.md",
    "docs\spec_template.md",
    "docs\decision_card_template.md",
    "docs\context_bridge_template.md",
    "docs\survey_brief_template.md",
    "docs\support_probe_template.md",
    "docs\observation_feed_template.md",
    "docs\idea_catalyst_card_template.md",
    "docs\verification_bundle_template.md",
    "docs\research_state_guide.md",
    "docs\research_mde_template.md"
)
foreach ($rel in $tplFiles) {
    $src = Join-Path $tplRoot $rel
    $dst = Join-Path $synDir $rel
    $shouldWrite = (-not (Test-Path $dst)) -or ($isV1Upgrade -and ($rel -in $upgradeOverwrite))
    if ((Test-Path $src) -and $shouldWrite) {
        $txt = (Get-Content $src -Raw -Encoding UTF8).
            Replace("{{PROJECT_NAME}}", $projectLeaf).
            Replace("{{HERDR_ROOT}}", $V2Root).
            Replace("{{PROJECT_DIR}}", $ProjectDir).
            Replace("{{FISH_WORKTREE}}", $FishMirrorDir).
            Replace("{{DRAGON_WORKTREE}}", $DragonWorktree)
        Write-Utf8NoBom -Path $dst -Content $txt
        Write-Host "==> Rendered $dst"
    }
}

if (-not (Test-Path (Join-Path $synDir "BOARD.md"))) {
    Write-Utf8NoBom -Path (Join-Path $synDir "BOARD.md") -Content "# Synapse v2 Research Board ($projectLeaf)`r`n`r`n> Low-noise indexed board managed by synapse.py v2.`r`n`r`n---`r`n"
}
if (-not (Test-Path (Join-Path $synDir "DECISIONS.md"))) {
    Write-Utf8NoBom -Path (Join-Path $synDir "DECISIONS.md") -Content "# Research Decisions Log ($projectLeaf)`r`n"
}

# 2. Ensure Dragon git worktree & Fish mirror directory
if (-not $SkipWorktrees -and (Test-Path (Join-Path $ProjectDir ".git"))) {
    New-Item -ItemType Directory -Force -Path $worktreeRoot | Out-Null
    if (-not (Test-Path $DragonWorktree)) {
        if (& git -C $ProjectDir branch --list "audit/dragon-review") {
            & git -C $ProjectDir worktree add $DragonWorktree audit/dragon-review
        } else {
            & git -C $ProjectDir worktree add -b audit/dragon-review $DragonWorktree
        }
    }
    if (-not (Test-Path $FishMirrorDir)) {
        if (& git -C $ProjectDir branch --list "feat/fish-exp") {
            & git -C $ProjectDir worktree add $FishMirrorDir feat/fish-exp
        } else {
            & git -C $ProjectDir worktree add -b feat/fish-exp $FishMirrorDir
        }
    }
} else {
    New-Item -ItemType Directory -Force -Path $DragonWorktree, $FishMirrorDir | Out-Null
}

# 2b. Ensure 2-level dsh-remote junction in isolated v2 dsh-home if FishMirrorDir has .dsh-remote-meta.json
$v2RwRoot = Join-Path $dshHome "remote-workspaces"
$metaFile = Join-Path $FishMirrorDir ".dsh-remote-meta.json"
if ((Test-Path $metaFile) -and (-not $FishMirrorDir.StartsWith($v2RwRoot, [System.StringComparison]::OrdinalIgnoreCase))) {
    $hostTag = Split-Path (Split-Path $ProjectDir -Parent) -Leaf
    if (-not $hostTag) { $hostTag = "$slug-remote" }
    $juncParent = Join-Path $v2RwRoot $hostTag
    $juncPath = Join-Path $juncParent (Split-Path $FishMirrorDir -Leaf)
    if (-not (Test-Path $juncPath)) {
        New-Item -ItemType Directory -Force -Path $juncParent | Out-Null
        cmd /c mklink /J "`"$juncPath`"" "`"$FishMirrorDir`"" | Out-Null
        Write-Host "==> Linked dsh-remote mirror junction: $juncPath -> $FishMirrorDir"
    }
}

# Trust dirs in isolated v2 codex-home
$codexCfgPath = Join-Path $codexHome "config.toml"
$codexCfgText = if (Test-Path $codexCfgPath) { Get-Content $codexCfgPath -Raw -Encoding UTF8 } else { "" }
foreach ($tdir in @($ProjectDir, $FishMirrorDir, $DragonWorktree)) {
    if ($codexCfgText -notmatch [regex]::Escape("[projects.'$tdir']")) {
        $codexCfgText += "`r`n[projects.'$tdir']`r`ntrust_level = `"trusted`"`r`n"
    }
}
Write-Utf8NoBom -Path $codexCfgPath -Content $codexCfgText

function Invoke-HerdrJson {
    param([string[]]$HerdrArgs)
    $raw = & $herdrExe --session $Session @HerdrArgs 2>&1
    if ($LASTEXITCODE -ne 0) { throw "herdr $($HerdrArgs -join ' ') failed: $($raw -join "`n")" }
    return (($raw -join "`n") | ConvertFrom-Json)
}

if ($Reset) {
    & $herdrExe --session $Session server stop 2>$null | Out-Null
    Start-Sleep -Seconds 1
}

$statusOut = (& $herdrExe --session $Session status server 2>&1) -join "`n"
if ($statusOut -match "not running") {
    Start-Process -FilePath $herdrExe -ArgumentList "--session", $Session, "server" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

$wsList = (Invoke-HerdrJson @("workspace", "list")).result.workspaces
$liveAgents = @((Invoke-HerdrJson @("agent", "list")).result.agents)
$agentByName = @{}
$agentByPane = @{}
foreach ($ag in $liveAgents) {
    if ($ag.name) { $agentByName[$ag.name] = $ag }
    if ($ag.pane_id) { $agentByPane[$ag.pane_id] = $ag }
}

if ($wsList.Count -eq 0 -or $Reset) {
    Invoke-HerdrJson @("workspace", "create", "--label", $Session, "--cwd", $ProjectDir, "--env", "ANTIGRAVITY_CLI_CONFIG_DIR=$agyConfig", "--env", "HERDR_V2_ROOT=$V2Root", "--env", "PATH=$panePath", "--env", "HERDR_BIN_PATH=$herdrExe", "--no-focus") | Out-Null
    $panes = (Invoke-HerdrJson @("pane", "list")).result.panes
    $catPane = $panes[0].pane_id

    $splitDragon = Invoke-HerdrJson @("pane", "split", $catPane, "--direction", "right", "--cwd", $DragonWorktree, "--env", "CODEX_HOME=$codexHome", "--env", "HERDR_V2_ROOT=$V2Root", "--env", "PATH=$panePath", "--env", "HERDR_BIN_PATH=$herdrExe", "--no-focus")
    $dragonPane = $splitDragon.result.pane.pane_id

    $splitFish = Invoke-HerdrJson @("pane", "split", $dragonPane, "--direction", "down", "--cwd", $FishMirrorDir, "--env", "DSH_HOME=$dshHome", "--env", "DSH_PERMISSION_MODE=danger-full-access", "--env", "HERDR_V2_ROOT=$V2Root", "--env", "PATH=$panePath", "--env", "HERDR_BIN_PATH=$herdrExe", "--no-focus")
    $fishPane = $splitFish.result.pane.pane_id

    $fishPaneTitle = if ($fishBackendMode -eq "local") { "fish-v2 (dsh-local)" } else { "fish-v2 (dsh-remote)" }
    & $herdrExe --session $Session pane rename $catPane "cat-v2 (agy / $CatModel)" | Out-Null
    & $herdrExe --session $Session pane rename $dragonPane "dragon-v2 (codex / $DragonModel)" | Out-Null
    & $herdrExe --session $Session pane rename $fishPane $fishPaneTitle | Out-Null
    Start-Sleep -Seconds 2

    Invoke-HerdrJson @("agent", "start", "cat", "--kind", "agy", "--pane", $catPane, "--timeout", "90000", "--", "--model", $CatModel, "--mode", "auto", "--dangerously-skip-permissions", "--add-dir", $FishMirrorDir, "--add-dir", $DragonWorktree, "--add-dir", $V2Root) | Out-Null
    Invoke-HerdrJson @("agent", "start", "dragon", "--kind", "codex", "--pane", $dragonPane, "--timeout", "90000", "--", "--no-daemon", "--dangerously-bypass-hook-trust", "-m", $DragonModel, "-s", "danger-full-access", "-a", "never", "--add-dir", "$ProjectDir\.git", "--add-dir", "$ProjectDir\.synapse", "--add-dir", $FishMirrorDir) | Out-Null

    $panePrepend = "$binDir;$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\agy\bin;$(Split-Path $herdrExe -Parent)"
    $fishCmd = "`$env:DSH_HOME='$dshHome'; `$env:DSH_PERMISSION_MODE='danger-full-access'; `$env:HERDR_V2_ROOT='$V2Root'; `$env:PATH='$panePrepend;' + `$env:PATH; `$env:HERDR_BIN_PATH='$herdrExe'; & `"$pyDirect`" `"$fishDaemon`" --session `"$Session`" --project `"$ProjectDir`" --workdir `"$FishMirrorDir`" --patch `"$dshPatch`" --pane-id `"$fishPane`" --v2-root `"$V2Root`""
    & $herdrExe --session $Session pane run $fishPane $fishCmd | Out-Null
    Start-Sleep -Seconds 2

    $state = @{
        schema_version = 2
        session = $Session
        next_msg_id = if ($existingState -and $existingState.next_msg_id) { [int]$existingState.next_msg_id } else { 1 }
        next_dec_id = if ($existingState -and $existingState.next_dec_id) { [int]$existingState.next_dec_id } else { 1 }
        remote_epoch = if ($existingState -and $existingState.remote_epoch) { [int]$existingState.remote_epoch } else { 1 }
        panes = @{ cat = $catPane; dragon = $dragonPane; fish = $fishPane }
        agents = @{
            cat = @{ harness = "agy"; delivery = "herdr_daemon"; role = "orchestrator" }
            dragon = @{ harness = "codex"; delivery = "herdr_daemon"; role = "auditor" }
            fish = @{ harness = "dsh"; delivery = "fish_daemon"; role = "executor" }
        }
        cooldowns = if ($existingState -and $existingState.cooldowns) { $existingState.cooldowns } else { @{} }
        worktrees = @{ cat = $ProjectDir; dragon = $DragonWorktree; fish = $FishMirrorDir }
    }
    Write-Utf8NoBom -Path $statePath -Content ($state | ConvertTo-Json -Depth 6)
} elseif ($Repair) {
    Write-Host "==> Repairing existing v2 session '$Session'..."
    $allPanes = @((Invoke-HerdrJson @("pane", "list")).result.panes)
    $catPane = ($allPanes | Where-Object { $_.label -like "cat*" -or $_.cwd -eq $ProjectDir } | Select-Object -First 1).pane_id
    $dragonPane = ($allPanes | Where-Object { $_.label -like "dragon*" -or $_.cwd -eq $DragonWorktree } | Select-Object -First 1).pane_id
    $fishPane = ($allPanes | Where-Object { $_.label -like "fish*" -or $_.cwd -eq $FishMirrorDir } | Select-Object -First 1).pane_id

    $catAgent = if ($agentByName.ContainsKey("cat")) { $agentByName["cat"] } else { $agentByPane[$catPane] }
    if (-not ($catAgent -and $catAgent.agent_status -in @("idle", "working", "done", "blocked"))) {
        $startCat = Join-Path $V2Root "scripts\start_cat_v2.ps1"
        & $herdrExe --session $Session pane run $catPane "& `"$startCat`" -Model `"$CatModel`" -FishMirrorDir `"$FishMirrorDir`" -DragonWorktree `"$DragonWorktree`" -V2Root `"$V2Root`"" | Out-Null
    }
    if ($catPane -and (-not $agentByName.ContainsKey("cat"))) {
        & $herdrExe --session $Session agent rename $catPane "cat" 2>$null | Out-Null
    }
    $panePrepend = "$binDir;$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\agy\bin;$(Split-Path $herdrExe -Parent)"
    $dragonAgent = if ($agentByName.ContainsKey("dragon")) { $agentByName["dragon"] } else { $agentByPane[$dragonPane] }
    if (-not ($dragonAgent -and $dragonAgent.agent_status -in @("idle", "working", "done", "blocked"))) {
        $codexBin = (Get-Content $codexShim | Select-Object -Skip 1 -First 1)
        $codexPath = if ($codexBin -match '"([^"]+codex\.exe)"') { $Matches[1] } else { "codex" }
        $dragonCmd = "`$env:CODEX_HOME='$codexHome'; `$env:HERDR_V2_ROOT='$V2Root'; `$env:PATH='$panePrepend;' + `$env:PATH; `$env:HERDR_BIN_PATH='$herdrExe'; & `"$codexPath`" --no-daemon --dangerously-bypass-hook-trust -m $DragonModel -s danger-full-access -a never --add-dir `"$ProjectDir\.git`" --add-dir `"$ProjectDir\.synapse`" --add-dir `"$FishMirrorDir`""
        & $herdrExe --session $Session pane run $dragonPane $dragonCmd | Out-Null
    }
    $fishAgent = if ($agentByName.ContainsKey("fish")) { $agentByName["fish"] } else { $agentByPane[$fishPane] }
    if (-not ($fishAgent -and $fishAgent.agent_status -in @("idle", "working", "done", "blocked"))) {
        $fishCmd = "`$env:DSH_HOME='$dshHome'; `$env:DSH_PERMISSION_MODE='danger-full-access'; `$env:HERDR_V2_ROOT='$V2Root'; `$env:PATH='$panePrepend;' + `$env:PATH; `$env:HERDR_BIN_PATH='$herdrExe'; & `"$pyDirect`" `"$fishDaemon`" --session `"$Session`" --project `"$ProjectDir`" --workdir `"$FishMirrorDir`" --patch `"$dshPatch`" --pane-id `"$fishPane`" --v2-root `"$V2Root`""
        & $herdrExe --session $Session pane run $fishPane $fishCmd | Out-Null
    }
    Start-Sleep -Seconds 3
}

# 3. Ensure persistent synapse_daemon.py is running for this project (never duplicate)
$pidFile = Join-Path $synDir "runtime\daemon.pid"
$daemonAlive = $false
if (Test-Path $pidFile) {
    $dpid = [int]((Get-Content $pidFile -Raw).Trim())
    if (Get-Process -Id $dpid -ErrorAction SilentlyContinue) { $daemonAlive = $true }
}
if (-not $daemonAlive) {
    $daemonLog = Join-Path $synDir "runtime\logs\synapse_daemon.log"
    Write-Host "==> Starting persistent synapse_daemon.py in background (log: $daemonLog)..."
    Start-Process -FilePath $pyDirect -ArgumentList "`"$synDaemon`"", "--project", "`"$ProjectDir`"" -WindowStyle Hidden -RedirectStandardOutput $daemonLog -RedirectStandardError "$daemonLog.err"
}

Write-Host "`n=== LIVE HERDR AGENTS ($Session) ==="
& $herdrExe --session $Session agent list
Write-Host "`n==> Herdr + Synapse v2 ready! Attach anytime with: herdr --session $Session"