param(
    [ValidateSet("quick", "medium", "full")]
    [string]$Profile = "medium",
    [ValidateSet("baseline", "agent", "both")]
    [string]$Mode = "agent",
    [ValidateSet("off", "adaptive", "always")]
    [string]$ReasoningMode = "adaptive",
    [ValidateSet("none", "low", "medium", "high")]
    [string]$PlanningEffort = "high",
    [ValidateRange(32, 16384)]
    [int]$PlanningMaxTokens = 2048,
    [ValidateRange(10, 1200)]
    [int]$PlanningTimeout = 600,
    [ValidateRange(1, 6)]
    [int]$MaxRounds = 4,
    [ValidateRange(300, 7200)]
    [int]$TotalTimeout = 3600,
    [ValidateRange(120, 1800)]
    [int]$ModelTimeout = 1800,
    [ValidateRange(512, 8192)]
    [int]$MaxTokens = 4096,
    [string]$Model = "qwen3-8b-rtl-8k",
    [string]$BaseUrl = "http://127.0.0.1:11434/v1",
    [string]$VivadoBinDir = $env:VIVADO_BIN_DIR,
    [string]$OutputDirectory = "",
    [switch]$RerunFailed,
    [switch]$ListOnly
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $ProjectRoot "agent"
$NativeR1 = $Model -match '(?i)(deepseek-r1|^ds-r1-)'
if ($NativeR1) {
    if (-not $PSBoundParameters.ContainsKey('BaseUrl')) { $BaseUrl = 'http://127.0.0.1:8000/v1' }
    if (-not $PSBoundParameters.ContainsKey('PlanningMaxTokens')) { $PlanningMaxTokens = 8192 }
    if (-not $PSBoundParameters.ContainsKey('MaxTokens')) { $MaxTokens = 8192 }
}

$DatasetDirectory = Get-ChildItem (Join-Path $ProjectRoot "external\archive") -Directory |
    ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
    Where-Object { Test-Path -LiteralPath $_ } |
    Select-Object -First 1
if (-not $DatasetDirectory) {
    throw "VerilogEval dataset_spec-to-rtl was not found under external\archive. Run scripts\fetch_verilog_eval.ps1 -Destination external\archive first."
}
if (-not $ListOnly) {
    . (Join-Path $PSScriptRoot "vivado_environment.ps1")
    $VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
}

# Three tasks per category, ordered from representative/moderate to difficult.
$FullSuite = [ordered]@{
    "wide_combinational" = @(
        "Prob021_mux256to1v",       # 1024-bit packed input and indexed slicing
        "Prob030_popcount255",      # 255-bit population count
        "Prob097_mux9to1v"          # multi-input mux with specified default cases
    )
    "combinational_control_bugfix" = @(
        "Prob069_truthtable1",      # truth-table implementation
        "Prob106_always_nolatches", # multi-output decode without inferred latches
        "Prob123_bugs_addsubz"      # repair an adder/subtractor and zero flag
    )
    "counters_and_timers" = @(
        "Prob068_countbcd",               # four-digit BCD counter and enables
        "Prob141_count_clock",             # 12-hour BCD clock with AM/PM
        "Prob156_review2015_fancytimer"    # sequence detector, datapath, timer, handshake
    )
    "shift_lfsr_history" = @(
        "Prob082_lfsr32",          # Galois LFSR taps
        "Prob105_rotate100",        # 100-bit bidirectional rotator
        "Prob118_history_shift"     # speculative history and mispredict rollback
    )
    "fsm_and_protocol" = @(
        "Prob119_fsm3",             # four-state Moore FSM
        "Prob140_fsm_hdlc",         # HDLC flag/stuff/error recognizer
        "Prob146_fsm_serialdata"    # serial receiver FSM plus byte datapath
    )
    "large_state_architecture" = @(
        "Prob124_rule110",          # 512-cell sequential cellular automaton
        "Prob144_conwaylife",       # 16x16 toroidal Game of Life
        "Prob153_gshare"            # branch predictor, PHT, speculation and training
    )
}

$MediumSuite = [ordered]@{
    "wide_combinational" = @("Prob030_popcount255")
    "multi_output_control" = @("Prob106_always_nolatches")
    "counter_and_timer" = @("Prob080_timer")
    "arithmetic_shift_datapath" = @("Prob115_shift18")
    "history_and_priority" = @("Prob118_history_shift")
    "byte_stream_fsm" = @("Prob128_fsm_ps2")
    "serial_protocol_fsm" = @("Prob137_fsm_serial")
    "parallel_state_update" = @("Prob108_rule90")
}

$SelectedSuite = [ordered]@{}
if ($Profile -eq "medium") {
    foreach ($Category in $MediumSuite.Keys) {
        $SelectedSuite[$Category] = @($MediumSuite[$Category])
    }
} else {
    foreach ($Category in $FullSuite.Keys) {
        if ($Profile -eq "quick") {
            $SelectedSuite[$Category] = @($FullSuite[$Category][0])
        } else {
            $SelectedSuite[$Category] = @($FullSuite[$Category])
        }
    }
}
$TaskIds = @($SelectedSuite.Values | ForEach-Object { $_ })

foreach ($TaskId in $TaskIds) {
    foreach ($Suffix in @("prompt.txt", "ref.sv", "test.sv")) {
        $Expected = Join-Path $DatasetDirectory "${TaskId}_${Suffix}"
        if (-not (Test-Path -LiteralPath $Expected)) {
            throw "Representative suite file is missing: $Expected"
        }
    }
}

if (-not $OutputDirectory) {
    $SafeModel = $Model -replace '[^A-Za-z0-9_.-]', '_'
    $SuiteLabel = if ($Profile -eq "medium") { "medium" } else { "representative" }
    $RunCategory = if ($Model -eq "qwen3-14b-awq") { "runs\awq\agent" } else { "runs\archive\agent" }
    $OutputDirectory = Join-Path $ProjectRoot "$RunCategory\${SafeModel}_${ReasoningMode}_${PlanningEffort}_${MaxTokens}out_${SuiteLabel}"
} elseif (-not [System.IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $ProjectRoot $OutputDirectory
}
$OutputDirectory = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null

$SuiteManifest = [ordered]@{
    profile = $Profile
    model = $Model
    mode = $Mode
    task_count = $TaskIds.Count
    evaluation_jobs = if ($Mode -eq "both") { $TaskIds.Count * 2 } else { $TaskIds.Count }
    categories = $SelectedSuite
}
$SuiteManifest | ConvertTo-Json -Depth 5 |
    Set-Content (Join-Path $OutputDirectory "selected_tasks.json") -Encoding UTF8

$Arguments = @(
    "-3.11", "-m", "fpga_agent.cli", "benchmark",
    "--dataset-dir", $DatasetDirectory,
    "--out", $OutputDirectory,
    "--model", $Model,
    "--mode", $Mode,
    "--base-url", $BaseUrl,
    "--vivado-bin-dir", $VivadoBinDir,
    "--max-rounds", [string]$MaxRounds,
    "--total-timeout", [string]$TotalTimeout,
    "--compile-timeout", "180",
    "--simulation-timeout", "180",
    "--synthesis-timeout", "600",
    "--temperature", $(if ($NativeR1) { "0.6" } else { "0" }),
    "--top-p", $(if ($NativeR1) { "0.95" } else { "0.01" }),
    "--max-tokens", [string]$MaxTokens,
    "--seed", "0",
    "--reasoning-effort", "none",
    "--reasoning-mode", $ReasoningMode,
    "--planning-effort", $PlanningEffort,
    "--planning-max-tokens", [string]$PlanningMaxTokens,
    "--planning-timeout", [string]$PlanningTimeout,
    "--complexity-threshold", "2",
    "--model-timeout", [string]$ModelTimeout
)
foreach ($TaskId in $TaskIds) {
    $Arguments += @("--task-id", $TaskId)
}
if ($NativeR1) {
    $Arguments += @("--self-test-max-tokens", "8192", "--self-test-timeout", "600")
}
if ($RerunFailed) {
    $Arguments += "--rerun-failed"
}

Write-Host "Representative profile: $Profile"
Write-Host "Tasks: $($TaskIds.Count); evaluation jobs: $($SuiteManifest.evaluation_jobs)"
Write-Host "Output: $OutputDirectory"
Write-Host "Reasoning: $ReasoningMode (plan: $PlanningEffort / $PlanningMaxTokens tokens; R1 effort labels do not control native thinking)"
Write-Host "Accuracy budget: $MaxRounds rounds / agent ${TotalTimeout}s / model call ${ModelTimeout}s / RTL $MaxTokens tokens"
foreach ($Category in $SelectedSuite.Keys) {
    Write-Host "  $Category`: $($SelectedSuite[$Category] -join ', ')"
}
Write-Host "Press Ctrl+C to stop safely; run the same command again to resume."

if ($ListOnly) {
    Write-Host "ListOnly selected: no model or Vivado job was started."
    exit 0
}

try {
    $ServedModels = Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/models" -TimeoutSec 15
} catch {
    throw "Model endpoint is not reachable at $BaseUrl. Check the service and SSH tunnel before rerunning."
}
$AvailableModels = @($ServedModels.data | ForEach-Object { $_.id })
$LatestName = "${Model}:latest"
if ($Model -notin $AvailableModels -and $LatestName -notin $AvailableModels) {
    throw "Model '$Model' is not served at $BaseUrl. Available models: $($AvailableModels -join ', ')"
}
Write-Host "Model preflight: OK ($Model)"

& py @Arguments
exit $LASTEXITCODE
