# One resumable command for the PIT-SEC four-cell run (configs/pit_sec_2020_protocol.json).
# Waits until the S1 GPU runner (if any) has exited, checks the pinned weight hashes, runs the real smoke test on each
# model, then the four cells and the neighbour tables. A finished cell (cell_receipt.json present) is skipped on rerun.
param(
  [Parameter(Mandatory = $true)][string]$Private,          # private output folder holding sample_v1 and boundaries_v1.json
  [string]$Models = "E:\pit_models_20261130",
  [string]$Python = "E:\quant_news_first_inference_runtime_20261114\venv\Scripts\python.exe",
  [int]$WaitForPid = 0,
  [string]$Device = "cuda",
  [string]$Dtype = "bfloat16"
)
$ErrorActionPreference = "Stop"
$Code = Split-Path -Parent $PSScriptRoot
if ($WaitForPid -gt 0) { while (Get-Process -Id $WaitForPid -ErrorAction SilentlyContinue) { Start-Sleep -Seconds 300 } }
$lock = Get-Content (Join-Path $Models "pit_file_hashes.json") -Raw | ConvertFrom-Json
foreach ($m in "PIT-4B-201912", "PIT-4B-202412") {
  $want = $lock."$m/model.safetensors".sha256
  $got = (Get-FileHash (Join-Path $Models "$m\model.safetensors") -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $want) { throw "WEIGHT_HASH_MISMATCH $m" }
  $smoke = Join-Path $Private "smoke_real_${m}_${Dtype}.json"
  if (-not (Test-Path $smoke)) {
    & $Python -B (Join-Path $Code "scripts\pit_sec_embed.py") smoke --model-dir (Join-Path $Models $m) --device $Device --dtype $Dtype --output $smoke
    if ($LASTEXITCODE -ne 0) { throw "SMOKE_FAILED $m" }
  }
}
$cells = @()
foreach ($m in "PIT-4B-201912", "PIT-4B-202412") {
  foreach ($L in 128, 123) {
    $dir = Join-Path $Private "cell_${m}_L${L}_${Dtype}"
    $cells += $dir
    if (Test-Path (Join-Path $dir "cell_receipt.json")) { continue }
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }     # an unfinished cell is redone from the start
    & $Python -B (Join-Path $Code "scripts\pit_sec_embed.py") run --model-dir (Join-Path $Models $m) --boundaries (Join-Path $Private "boundaries_v1.json") --L $L --device $Device --dtype $Dtype --output $dir
    if ($LASTEXITCODE -ne 0) { throw "CELL_FAILED $m L=$L" }
  }
}
& $Python -B (Join-Path $Code "scripts\pit_sec_neighbors.py") --cells $cells[0] $cells[1] $cells[2] $cells[3] --output (Join-Path $Private "neighbors_${Dtype}.json")
