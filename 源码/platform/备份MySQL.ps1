# 备份芒果平台 MySQL 逻辑数据。密码从 MANGO_MYSQL_PASSWORD 读取，不写入命令行。
# 用法：powershell -ExecutionPolicy Bypass -File .\备份MySQL.ps1
# 注意：Bypass 仅针对当前显式启动的备份进程；不会修改系统执行策略。
[CmdletBinding()]
param(
    [string]$OutputDir = (Join-Path $PSScriptRoot "backups")
)

$ErrorActionPreference = "Stop"
if (-not $env:MANGO_MYSQL_PASSWORD) {
    throw "请先在当前会话设置 MANGO_MYSQL_PASSWORD，再执行备份。"
}
$hostName = if ($env:MANGO_MYSQL_HOST) { $env:MANGO_MYSQL_HOST } else { "127.0.0.1" }
$port = if ($env:MANGO_MYSQL_PORT) { $env:MANGO_MYSQL_PORT } else { "3306" }
$database = if ($env:MANGO_MYSQL_DB) { $env:MANGO_MYSQL_DB } else { "mango_orchard" }
$user = if ($env:MANGO_MYSQL_USER) { $env:MANGO_MYSQL_USER } else { "mango_app" }
$dump = Get-Command mysqldump.exe -ErrorAction SilentlyContinue
if (-not $dump) {
    $candidate = "D:\SoftWare\MySQL\MySQL Server 8.0\bin\mysqldump.exe"
    if (Test-Path $candidate) { $dump = Get-Item $candidate }
    else { throw "找不到 mysqldump.exe，请加入 PATH 或修改脚本中的候选路径。" }
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$target = Join-Path $OutputDir "$database`_$stamp.sql"
$env:MYSQL_PWD = $env:MANGO_MYSQL_PASSWORD
try {
    & $dump.Source --protocol=TCP --host=$hostName --port=$port --user=$user `
        --single-transaction --routines --triggers --default-character-set=utf8mb4 `
        --result-file="$target" $database
    if ($LASTEXITCODE -ne 0) { throw "mysqldump 退出码 $LASTEXITCODE" }
}
finally {
    Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
}
$item = Get-Item $target
Write-Output ("备份完成：{0}（{1:N1} KB）" -f $item.FullName, ($item.Length / 1KB))
Write-Output "请将备份放在受控目录；bag/图像/点云/GLB 等文件需另行备份。"
