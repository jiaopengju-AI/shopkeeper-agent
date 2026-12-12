param([string]$Arm='workflow', [int]$Port=43327)
$ErrorActionPreference='Stop'
$task=$PSScriptRoot
$repo=(Resolve-Path (Join-Path $task '../..')).Path
$dbdir=Join-Path $env:TEMP ('shopkeeper-eval-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $dbdir | Out-Null
mysqld --no-defaults --initialize-insecure "--datadir=$dbdir" --log-syslog=0 --console
if ($LASTEXITCODE -ne 0) {throw 'Instance initialization failed'}
$server=Start-Process (Get-Command mysqld.exe).Source -WindowStyle Hidden -ArgumentList @('--no-defaults',"--datadir=$dbdir",'--log-syslog=0','--bind-address=127.0.0.1',"--port=$port",'--character-set-server=utf8mb4') -PassThru
try {
  $ready=$false
  for ($i=0; $i -lt 40; $i++) {
    if ($server.HasExited) {throw 'MySQL exited during startup'}
    mysqladmin --no-defaults --connect-timeout=1 '--host=127.0.0.1' "-P$port" -uroot ping --silent 2>$null
    if ($LASTEXITCODE -eq 0) { $ready=$true; break }
    Start-Sleep -Milliseconds 300
  }
  if (!$ready) {throw 'Local MySQL startup timed out'}
  $OutputEncoding=[Text.UTF8Encoding]::new($false)
  $seed=Get-Content -Raw -Encoding utf8 "$repo/docker/mysql/dw.sql"
  ($seed -replace '(?m)^GRANT .*?;','') | mysql --no-defaults '--host=127.0.0.1' "-P$port" -uroot --default-character-set=utf8mb4
  if ($LASTEXITCODE -ne 0) {throw 'Seed failed'}
  if ($Arm -in 'direct','workflow') {
    $env:PYTHONPATH=$repo
    Push-Location $repo
    try {
      & "$repo/.venv/Scripts/python.exe" "$task/evaluate_real.py" $port $Arm
    } finally {
      Pop-Location
    }
  }
  if ($LASTEXITCODE -ne 0) {throw 'Evaluation failed'}
} finally {
  if (!$server.HasExited) {Stop-Process -Id $server.Id}
}
