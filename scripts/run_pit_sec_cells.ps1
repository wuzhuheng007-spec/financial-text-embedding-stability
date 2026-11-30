# One resumable command for the PIT-SEC four-cell run (configs/pit_sec_2020_protocol.json).
#
# 1. Single waiter: a lock file names the running waiter; a second copy exits while that process is alive.
# 2. Waits for S1 to be FINAL, not just for an old PID to go away: while the old runner PID is alive, while any S1
#    runner or worker process exists (a resumed runner has a new PID), or while merge_receipt.json is not FINAL with
#    a matching labels hash, it keeps waiting and never touches the GPU.
# 3. Weights must match the pinned hashes.
# 4. A smoke receipt is reused only if pit_sec_resume.py check-smoke accepts it (parses, pass=true, real run of this
#    model / device / precision / weights / code / smoke configuration). Otherwise it is moved to rejected\ and the
#    smoke test runs again; if that fails, the run stops before any cell.
# 5. A cell is reused only if check-cell accepts it (receipt, input hashes, every vector file's hash, shape and values);
#    otherwise the directory is moved to rejected\ and the cell runs again.
# 6. The neighbour script's exit code is checked and its output read back; only then is pit_sec_run_complete.json written.
param(
  [Parameter(Mandatory = $true)][string]$Private,
  [string]$Models = "E:\pit_models_20261130",
  [string]$Python = "E:\quant_news_first_inference_runtime_20261114\venv\Scripts\python.exe",
  [string]$S1WorkDir = "C:\Users\ROG\Documents\ChatGPT\quant\local_only\qqq_x_10y_20261128\s1\formal_20261129",
  [int]$WaitForPid = 0,
  [string]$S1ProcessPattern = "run_s1_chunks\.ps1|x_stance_v1\.local_gpu",
  [int]$PollSeconds = 300,
  [int]$MaxWaitSeconds = 0,
  [string]$Device = "cuda",
  [string]$Dtype = "bfloat16"
)
$ErrorActionPreference = "Stop"
$Code = Split-Path -Parent $PSScriptRoot
$Embed = Join-Path $Code "scripts\pit_sec_embed.py"
$Resume = Join-Path $Code "scripts\pit_sec_resume.py"
$Neigh = Join-Path $Code "scripts\pit_sec_neighbors.py"
$Log = Join-Path $Private "pit_sec_run.log"
$Status = Join-Path $Private "pit_sec_run_status.txt"
$Lock = Join-Path $Private "pit_sec_waiter.lock"
$Rejected = Join-Path $Private "rejected"

function Write-Log([string]$m) { "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) pid=$PID $m" | Out-File -FilePath $Log -Append -Encoding utf8 }
function Set-Status([string]$m) { "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) pid=$PID $m" | Out-File -FilePath $Status -Encoding utf8 }
function Invoke-Py([string[]]$PyArgs) {
  $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
  $out = & $Python -B @PyArgs 2>&1 | Out-String
  $rc = $LASTEXITCODE
  $ErrorActionPreference = $old
  Write-Log ("python " + ($PyArgs -join " ") + " -> rc=$rc`n" + $out.Trim())
  return @{ rc = $rc; out = $out }
}
function Move-Rejected([string]$path, [string]$why) {
  New-Item -ItemType Directory -Force $Rejected | Out-Null
  $dst = Join-Path $Rejected ((Split-Path $path -Leaf) + "." + (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ"))
  Move-Item -LiteralPath $path -Destination $dst
  Write-Log "rejected $path -> $dst ($why)"
}
function Stop-Run([string]$m) { Set-Status "FAILED $m"; Write-Log "FAILED $m"; throw $m }

New-Item -ItemType Directory -Force $Private | Out-Null
if (Test-Path $Lock) {
  $other = [int]((Get-Content $Lock -Raw).Trim())
  $p = Get-CimInstance Win32_Process -Filter "ProcessId=$other" -ErrorAction SilentlyContinue
  if ($p -and $other -ne $PID -and $p.CommandLine -match "run_pit_sec_cells\.ps1") { Write-Log "another waiter is active (pid $other); exiting"; exit 2 }
}
"$PID" | Out-File -FilePath $Lock -Encoding ascii
try {
  # ---- wait for S1 to be final --------------------------------------------------------------------------------
  $t0 = Get-Date
  while ($true) {
    $state = $null
    if ($WaitForPid -gt 0 -and (Get-Process -Id $WaitForPid -ErrorAction SilentlyContinue)) { $state = "WAIT_OLD_S1_PID $WaitForPid" }
    else {
      $busy = @(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine -match $S1ProcessPattern -and $_.CommandLine -notmatch "run_pit_sec_cells\.ps1" })
      if ($busy.Count -gt 0) { $state = "WAIT_S1_PROCESS " + (($busy | ForEach-Object { $_.ProcessId }) -join ",") }
      else {
        $r = Invoke-Py @($Resume, "check-s1", "--work-dir", $S1WorkDir)
        if ($r.rc -ne 0) { $state = "WAIT_S1_NOT_FINAL " + $r.out.Trim() }
      }
    }
    if (-not $state) { break }
    Set-Status $state
    if ($MaxWaitSeconds -gt 0 -and ((Get-Date) - $t0).TotalSeconds -ge $MaxWaitSeconds) { Write-Log "still waiting after $MaxWaitSeconds s: $state"; exit 3 }
    Start-Sleep -Seconds $PollSeconds
  }
  Write-Log "S1 final and no S1 process: starting"
  # ---- weights -----------------------------------------------------------------------------------------------
  $lockHashes = Get-Content (Join-Path $Models "pit_file_hashes.json") -Raw | ConvertFrom-Json
  $w = @{}
  foreach ($m in "PIT-4B-201912", "PIT-4B-202412") {
    Set-Status "HASHING $m"
    $want = $lockHashes."$m/model.safetensors".sha256
    $got = (Get-FileHash (Join-Path $Models "$m\model.safetensors") -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $want) { Stop-Run "WEIGHT_HASH_MISMATCH $m" }
    $w[$m] = $got
  }
  # ---- smoke -------------------------------------------------------------------------------------------------
  foreach ($m in "PIT-4B-201912", "PIT-4B-202412") {
    $md = Join-Path $Models $m
    $smoke = Join-Path $Private "smoke_real_${m}_${Dtype}.json"
    $chk = @($Resume, "check-smoke", "--receipt", $smoke, "--model-dir", $md, "--device", $Device, "--dtype", $Dtype, "--weights-sha256", $w[$m])
    if (Test-Path $smoke) {
      $r = Invoke-Py $chk
      if ($r.rc -eq 0) { Write-Log "smoke $m reused"; continue }
      Move-Rejected $smoke $r.out.Trim()
    }
    Set-Status "SMOKE $m"
    $r = Invoke-Py @($Embed, "smoke", "--model-dir", $md, "--device", $Device, "--dtype", $Dtype, "--weights-sha256", $w[$m], "--output", $smoke)
    $c = Invoke-Py $chk
    if ($r.rc -ne 0 -or $c.rc -ne 0) { Stop-Run "SMOKE_FAILED $m" }
  }
  # ---- cells -------------------------------------------------------------------------------------------------
  $bnd = Join-Path $Private "boundaries_v1.json"
  $cells = @()
  foreach ($m in "PIT-4B-201912", "PIT-4B-202412") {
    foreach ($L in 128, 123) {
      $md = Join-Path $Models $m
      $dir = Join-Path $Private "cell_${m}_L${L}_${Dtype}"
      $cells += $dir
      $chk = @($Resume, "check-cell", "--cell-dir", $dir, "--boundaries", $bnd, "--model-dir", $md, "--L", "$L", "--device", $Device, "--dtype", $Dtype, "--weights-sha256", $w[$m])
      if (Test-Path $dir) {
        $r = Invoke-Py $chk
        if ($r.rc -eq 0) { Write-Log "cell $m L=$L reused"; continue }
        Move-Rejected $dir $r.out.Trim()
      }
      Set-Status "CELL $m L=$L"
      $r = Invoke-Py @($Embed, "run", "--model-dir", $md, "--boundaries", $bnd, "--L", "$L", "--device", $Device, "--dtype", $Dtype, "--weights-sha256", $w[$m], "--output", $dir)
      $c = Invoke-Py $chk
      if ($r.rc -ne 0 -or $c.rc -ne 0) { Stop-Run "CELL_FAILED $m L=$L" }
    }
  }
  # ---- neighbours and completion -----------------------------------------------------------------------------
  Set-Status "NEIGHBOURS"
  $nb = Join-Path $Private "neighbors_${Dtype}.json"
  if (Test-Path $nb) { Move-Rejected $nb "recomputed from the verified cells" }
  $r = Invoke-Py @($Neigh, "--cells", $cells[0], $cells[1], $cells[2], $cells[3], "--output", $nb)
  if ($r.rc -ne 0) { Stop-Run "NEIGHBOURS_EXIT_$($r.rc)" }
  $c = Invoke-Py @($Resume, "check-neighbors", "--output", $nb)
  if ($c.rc -ne 0) { Stop-Run "NEIGHBOURS_OUTPUT_INVALID" }
  $f = Invoke-Py @($Resume, "finalize", "--private", $Private, "--dtype", $Dtype, "--s1-work-dir", $S1WorkDir, "--models", $Models)
  if ($f.rc -ne 0) { Stop-Run "FINALIZE_FAILED" }
  Set-Status "COMPLETE"
  Write-Log "COMPLETE"
}
finally {
  if ((Test-Path $Lock) -and ((Get-Content $Lock -Raw).Trim() -eq "$PID")) { Remove-Item $Lock -Force }
}
