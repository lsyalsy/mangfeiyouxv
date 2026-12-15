# 重启后恢复 WSL2/Ubuntu 24.04 并导入 D 盘发行版（普通 PowerShell 即可）。
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\源码\scripts\resume_wsl_after_reboot.ps1
#
# 本脚本不修改 PowerShell 执行策略、不强制重启、不需要管理员；
# 若 WSL 仍报告虚拟化未启用，会停止并提示检查 BIOS SVM/VT。
# Ubuntu 首次启动后仍需用户创建普通用户并在安装 ROS/PX4 时输入 sudo 密码。

param(
    [string]$Distro = "Ubuntu-24.04",
    [string]$InstallDir = "D:\WSL\Ubuntu-24.04",
    [string]$Rootfs = "D:\WSL\downloads\ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz",
    [string]$ExpectedSha256 = "8251E27FFFF381A4AF5F41DCB94D867DE3E0D9774A9241908AB34555D99315EA"
)

$ErrorActionPreference = "Stop"
$env:WSL_UTF8 = "1"

Write-Host "== 1/4 检查 WSL ==" -ForegroundColor Cyan
wsl.exe --status
if ($LASTEXITCODE -ne 0) {
    throw "wsl --status 失败；若仍提示虚拟化，请确认已重启，并在 BIOS 开启 AMD SVM/Intel VT。"
}

Write-Host "== 2/4 检查 Ubuntu rootfs ==" -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $Rootfs)) {
    throw "缺少 rootfs：$Rootfs；请重新下载或修改 -Rootfs。"
}
$actual = (Get-FileHash -LiteralPath $Rootfs -Algorithm SHA256).Hash
if ($actual -ne $ExpectedSha256) {
    throw "rootfs SHA256 不匹配：$actual"
}
Write-Host "SHA256 匹配：$actual"

Write-Host "== 3/4 检查/导入发行版到 D 盘 ==" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$installedText = (wsl.exe --list --quiet) -replace "`0", ""
$installed = $installedText -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }
if ($installed -contains $Distro) {
    Write-Host "$Distro 已存在，跳过导入。" -ForegroundColor Yellow
} else {
    wsl.exe --import $Distro $InstallDir $Rootfs --version 2
    if ($LASTEXITCODE -ne 0) {
        throw "wsl --import 失败，退出码 $LASTEXITCODE。"
    }
}

Write-Host "== 4/4 非交互检查 ==" -ForegroundColor Cyan
wsl.exe -d $Distro -- bash -lc "set -e; . /etc/os-release; echo Ubuntu=`$VERSION_ID; uname -m; whoami; df -h / | tail -1"
if ($LASTEXITCODE -ne 0) {
    throw "无法在 $Distro 内执行命令。"
}

Write-Host ""
Write-Host "WSL Ubuntu 已可用。下一步在 Ubuntu 内创建/确认普通 sudo 用户，然后运行：" -ForegroundColor Green
Write-Host "  bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/install_ros2_jazzy.sh"
Write-Host "  bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/setup_px4_gz.sh"
Write-Host ""
Write-Host "也可以先以 root 进入：wsl -d $Distro -u root" -ForegroundColor Yellow
Write-Host "创建普通用户（把 mango 换成你的用户名）：" -ForegroundColor Yellow
Write-Host "  useradd -m -s /bin/bash mango; passwd mango; usermod -aG sudo mango"
Write-Host "  printf '[user]\ndefault=mango\n' > /etc/wsl.conf"
Write-Host "  回到 PowerShell 执行 wsl --terminate $Distro，再重新进入。"
