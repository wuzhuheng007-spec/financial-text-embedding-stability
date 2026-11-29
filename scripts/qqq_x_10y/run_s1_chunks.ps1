# Runs the S1 classification chunks on the local GPU, one after another (protocol qqq-x-10y-s1-chunks-v1).
# Restartable: an imported chunk is skipped; a chunk whose results have no manifest (interrupted) is set aside and run
# again from its start; nothing is fetched from the network. After the first non-empty chunk it writes
# first_chunk_receipt.json; at the end it merges (FINAL only when every chunk is imported, otherwise PARTIAL progress).
param(
    [Parameter(Mandatory)] [string] $WorkDir,
    [Parameter(Mandatory)] [string] $GpuPython,
    [Parameter(Mandatory)] [string] $Model,
    [Parameter(Mandatory)] [string] $ProdCode,
    [Parameter(Mandatory)] [string] $ResearchCode
)
$ErrorActionPreference = 'Continue'
$Chunks = Join-Path $WorkDir 'chunks'
$Log = Join-Path $WorkDir 'run_chunks.log'
$env:HF_HUB_OFFLINE = '1'; $env:TRANSFORMERS_OFFLINE = '1'; $env:PYTHONIOENCODING = 'utf-8'
function Write-RunLog($m) { "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) $m" | Tee-Object -FilePath $Log -Append }
function Invoke-Research([string[]] $a) {
    $env:PYTHONPATH = "$ResearchCode;$ProdCode"
    Push-Location $ResearchCode
    $out = & python -m scripts.qqq_x_10y.s1_chunks @a 2>&1 | Out-String
    $rc = $LASTEXITCODE
    Pop-Location
    return @{ rc = $rc; out = $out }
}
$first = Join-Path $WorkDir 'first_chunk_receipt.json'
foreach ($c in (Get-ChildItem $Chunks -Filter 'chunk_*.jsonl' | Where-Object { $_.Name -notlike '*.manifest.json' } | Sort-Object Name)) {
    $lab = Join-Path $WorkDir ("imported\" + $c.BaseName + ".labels.jsonl")
    if (Test-Path $lab) { Write-RunLog "skip $($c.Name): imported"; continue }
    $res = Join-Path $Chunks ("results_" + $c.Name)
    if (-not (Test-Path ($res + '.manifest.json'))) {
        $r = Invoke-Research @('aside', '--work-dir', $WorkDir, '--chunk', $c.Name)
        if ($r.out -notmatch '"None"') { Write-RunLog "set aside interrupted results of $($c.Name)" }
        Write-RunLog "start $($c.Name)"
        $t0 = Get-Date
        $env:PYTHONPATH = $ProdCode
        Push-Location $ProdCode
        & $GpuPython -m scripts.x_stance_v1.local_gpu work --model $Model --work $c.FullName --results $res --profile simple-v1-qwen25-3b-local-gpu 2> ($res + '.err') | Out-Null
        $rc = $LASTEXITCODE
        Pop-Location
        $secs = [int]((Get-Date) - $t0).TotalSeconds
        Write-RunLog "done $($c.Name) exit=$rc seconds=$secs"
        if ($rc -ne 0) { Write-RunLog "worker failed on $($c.Name); stopping"; break }
    }
    $r = Invoke-Research @('import', '--work-dir', $WorkDir, '--chunk', $c.Name)
    if ($r.rc -ne 0) { Write-RunLog "import of $($c.Name) refused; stopping`n$($r.out)"; break }
    Write-RunLog "imported $($c.Name)"
    if (-not (Test-Path $first)) {
        $r.out | Out-File -FilePath $first -Encoding utf8
        Write-RunLog "first chunk receipt written"
    }
}
$m = Invoke-Research @('merge', '--work-dir', $WorkDir)
Write-RunLog "merge rc=$($m.rc)`n$($m.out)"
"ALL CHUNKS PROCESSED $((Get-Date).ToUniversalTime().ToString('o'))" | Out-File -FilePath (Join-Path $WorkDir 'RUN_DONE.txt') -Encoding utf8
