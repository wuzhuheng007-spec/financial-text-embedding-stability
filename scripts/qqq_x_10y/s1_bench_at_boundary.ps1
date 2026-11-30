# Runs s1_batch_bench.py at the next chunk boundary of the running S1 runner, without losing or redoing work.
# 1. Checks that RunnerPid really is run_s1_chunks.ps1 on this work directory.
# 2. Suspends the runner (the GPU worker it started keeps going, finishes its chunk and writes the results manifest).
# 3. Waits until no S1 GPU worker is left and every results file has its manifest (a clean boundary).
# 4. Runs the bench on the now idle GPU, output in its own directory.
# 5. Always resumes the runner (finally), which then imports the finished chunk and carries on with the same PID.
param(
  [Parameter(Mandatory = $true)][int]$RunnerPid,
  [Parameter(Mandatory = $true)][string]$WorkDir,
  [Parameter(Mandatory = $true)][string]$Out,
  [string]$GpuPython = "E:\quant_news_first_inference_runtime_20261114\venv\Scripts\python.exe",
  [string]$Model = "E:\quant_news_first_inference_runtime_20261114\model_cache\models--Qwen--Qwen2.5-3B-Instruct\snapshots\aa8e72537993ba99e69dfaafa59ed015b17504d1",
  [string]$ProdCode = "C:\Users\ROG\Documents\ChatGPT\quant\worktrees\x_stance_r3_page_20261126",
  [string]$Batches = "1,2,4"
)
$ErrorActionPreference = "Stop"
$Research = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force (Split-Path -Parent $Out) | Out-Null
$Log = "$Out.boundary.log"
function Write-L([string]$m) { "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) $m" | Out-File -FilePath $Log -Append -Encoding utf8 }
Add-Type -Namespace Win -Name Nt -MemberDefinition @"
[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr h);
[DllImport("ntdll.dll")] public static extern int NtResumeProcess(IntPtr h);
"@
$runner = Get-CimInstance Win32_Process -Filter "ProcessId=$RunnerPid"
if (-not $runner -or $runner.CommandLine -notmatch "run_s1_chunks\.ps1" -or $runner.CommandLine -notmatch [regex]::Escape($WorkDir)) { Write-L "runner identity check failed"; throw "RUNNER_IDENTITY" }
$p = Get-Process -Id $RunnerPid
$suspended = $false
try {
  # suspend only while a worker is running, so the boundary is the end of that worker's chunk
  while (-not (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "x_stance_v1\.local_gpu work" -and $_.ParentProcessId -eq $RunnerPid })) { Start-Sleep -Seconds 5 }
  $rc = [Win.Nt]::NtSuspendProcess($p.Handle); if ($rc -ne 0) { throw "SUSPEND_FAILED $rc" }
  $suspended = $true
  Write-L "runner $RunnerPid suspended"
  while ($w = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "x_stance_v1\.local_gpu work" })) {
    Write-L ("waiting for worker " + (($w | ForEach-Object { $_.ProcessId }) -join ","))
    Start-Sleep -Seconds 30
  }
  $open = @(Get-ChildItem (Join-Path $WorkDir "chunks") -Filter "results_chunk_*.jsonl" | Where-Object { -not (Test-Path ($_.FullName + ".manifest.json")) })
  if ($open.Count -gt 0) { Write-L ("results without manifest: " + ($open.Name -join ",")); throw "NOT_A_CLEAN_BOUNDARY" }
  Write-L ("boundary clean; gpu " + (& nvidia-smi --query-gpu=memory.used --format=csv,noheader))
  $env:PYTHONPATH = "$Research;$ProdCode"; $env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"; $env:PYTHONIOENCODING = "utf-8"
  Push-Location $Research
  $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
  & $GpuPython -B -m scripts.qqq_x_10y.s1_batch_bench --work-dir $WorkDir --model $Model --out $Out --batches $Batches > "$Out.stdout.txt" 2> "$Out.stderr.txt"
  $brc = $LASTEXITCODE
  $ErrorActionPreference = $old
  Pop-Location
  Write-L "bench exit=$brc"
}
finally {
  if ($suspended) {
    $rc = [Win.Nt]::NtResumeProcess($p.Handle)
    Write-L "runner $RunnerPid resumed rc=$rc"
  }
}
