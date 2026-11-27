param(
    [string]$ConversationId = "",
    [string]$Model = "gemini-4-hydrogen-xhigh",
    [string]$FishMirrorDir = "",
    [string]$DragonWorktree = "",
    [string]$V2Root = "$env:USERPROFILE\.herdr-research-v2"
)

$ErrorActionPreference = "Stop"
$agyConfig = Join-Path $V2Root "agy-config"
$binDir = Join-Path $V2Root "bin"
$env:ANTIGRAVITY_CLI_CONFIG_DIR = $agyConfig
$env:HERDR_V2_ROOT = $V2Root
$env:PATH = "$binDir;$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\agy\bin;$env:PATH"

$agyExe = if (Test-Path "$env:LOCALAPPDATA\agy\bin\agy.exe") { "$env:LOCALAPPDATA\agy\bin\agy.exe" } else { "agy" }
$argsList = @("--model", $Model, "--mode", "auto", "--dangerously-skip-permissions", "--add-dir", $V2Root)
if ($FishMirrorDir) { $argsList += @("--add-dir", $FishMirrorDir) }
if ($DragonWorktree) { $argsList += @("--add-dir", $DragonWorktree) }
if ($ConversationId) { $argsList = @("--conversation", $ConversationId) + $argsList }
& $agyExe @argsList
