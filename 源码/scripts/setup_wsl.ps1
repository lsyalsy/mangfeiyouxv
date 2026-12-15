# WSL2 + Ubuntu 24.04 安装脚本（Windows 11 管理员 PowerShell）
#
# 用法（管理员 PowerShell）：
#   powershell -ExecutionPolicy Bypass -File .\setup_wsl.ps1
#   powershell -ExecutionPolicy Bypass -File .\setup_wsl.ps1 -MemoryGB 20 -Processors 14
#
# 说明：
# - 需要 Windows 11（Build ≥ 22000）与管理员权限；
# - 默认按 16 GB 机器分配 12 GB；若已升级到 32 GB，传 -MemoryGB 20；
# - 安装完成后重启，首次启动 Ubuntu 时创建用户名/密码；
# - WSL 虚拟磁盘默认在 C 盘；若必须放 D 盘，脚本末尾会打印迁移命令。

param(
    [string]$Distro = "Ubuntu-24.04",
    [int]$MemoryGB = 12,
    [int]$Processors = 14,
    [int]$SwapGB = 8
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "请用管理员 PowerShell 运行本脚本。"
    }
}

function Get-BuildNumber {
    return [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
}

Assert-Admin

$build = Get-BuildNumber
if ($build -lt 22000) {
    throw "当前 Windows Build=$build，WSLg 需要 Windows 11（Build ≥ 22000）。"
}

Write-Host "== 1/4 更新 WSL ==" -ForegroundColor Cyan
wsl --update
wsl --set-default-version 2

Write-Host "== 2/4 安装 $Distro ==" -ForegroundColor Cyan
$installed = (wsl --list --quiet) -replace "`0", ""
if ($installed -match [regex]::Escape($Distro)) {
    Write-Host "$Distro 已安装，跳过安装步骤。"
} else {
    wsl --install -d $Distro
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Store 安装失败，尝试 --web-download。"
        wsl --install -d $Distro --web-download
    }
}

Write-Host "== 3/4 写 .wslconfig（内存 ${MemoryGB}GB / CPU ${Processors} / Swap ${SwapGB}GB）==" -ForegroundColor Cyan
$wslConfigPath = Join-Path $env:USERPROFILE ".wslconfig"
if (Test-Path $wslConfigPath) {
    $backup = "$wslConfigPath.bak_$(Get-Date -Format yyyyMMdd_HHmmss)"
    Copy-Item $wslConfigPath $backup
    Write-Host "已备份原配置到 $backup"
}
$config = @"
[wsl2]
memory=${MemoryGB}GB
processors=${Processors}
swap=${SwapGB}GB
localhostForwarding=true
guiApplications=true
"@
Set-Content -Path $wslConfigPath -Value $config -Encoding ASCII

Write-Host "== 4/4 生效配置 ==" -ForegroundColor Cyan
wsl --shutdown

Write-Host ""
Write-Host "安装完成。接下来：" -ForegroundColor Green
Write-Host "  1. 重启 Windows（首次安装 WSL 必须）"
Write-Host "  2. 打开 Ubuntu，创建用户名与密码"
Write-Host "  3. 在 Ubuntu 内运行：bash 源码/scripts/install_ros2_jazzy.sh"
Write-Host ""
Write-Host "可选：把 WSL 迁到 D 盘（先重启并完成首次用户创建）：" -ForegroundColor Yellow
Write-Host '  # 在 Ubuntu 内先固定默认用户（把 <你的用户名> 换成实际用户名）：'
Write-Host '  sudo tee /etc/wsl.conf <<EOF'
Write-Host '  [user]'
Write-Host '  default=<你的用户名>'
Write-Host '  EOF'
Write-Host '  # 回到 PowerShell：'
Write-Host '  mkdir D:\WSL'
Write-Host '  wsl --export Ubuntu-24.04 D:\WSL\ubuntu24.04.tar'
Write-Host '  wsl --unregister Ubuntu-24.04'
Write-Host '  wsl --import Ubuntu-24.04 D:\WSL\Ubuntu-24.04 D:\WSL\ubuntu24.04.tar --version 2'
Write-Host "  注意：迁移后原发行版入口会变化，可用 wsl -d Ubuntu-24.04 进入。"
