# 在当前 PowerShell 会话中设置 MySQL 连接；不要把真实密码写入本文件。
# 用法：. .\设置MySQL环境.example.ps1
$env:MANGO_MYSQL_HOST = "127.0.0.1"
$env:MANGO_MYSQL_PORT = "3306"
$env:MANGO_MYSQL_DB = "mango_orchard"
$env:MANGO_MYSQL_USER = "mango_app"
if (-not $env:MANGO_MYSQL_PASSWORD) {
    $secure = Read-Host "请输入 mango_app 的 MySQL 密码（输入不显示）" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $env:MANGO_MYSQL_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}
$env:MANGO_MYSQL_ALLOW_EMPTY_PASSWORD = "0"
