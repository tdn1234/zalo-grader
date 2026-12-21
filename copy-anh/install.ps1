# Cài chương trình "copy nhiều ảnh" trên Windows cho tài khoản hiện tại (không cần quyền admin), tự chạy khi đăng nhập.
#   powershell -ExecutionPolicy Bypass -File copy-anh\install.ps1            cài hoặc cập nhật
#   powershell -ExecutionPolicy Bypass -File copy-anh\install.ps1 -Remove    gỡ
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'zalo-grader-copy'
$shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) 'zalo-copy-anh.lnk'

# dừng bản đang chạy (chỉ đúng chương trình này)
Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*zalo-grader-copy\copy_helper.ps1*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

if ($Remove) {
    if (Test-Path -LiteralPath $shortcut) { Remove-Item -LiteralPath $shortcut -Force }
    if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
    Write-Host 'Đã gỡ.'
    exit 0
}

New-Item -ItemType Directory -Path $dir -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'copy_helper.ps1') -Destination $dir -Force

# đường dẫn để ở dạng $env:LOCALAPPDATA: shortcut không lưu đúng được đường dẫn có dấu tiếng Việt
$exe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -STA -Command "& ($env:LOCALAPPDATA + ''\zalo-grader-copy\copy_helper.ps1'')"'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
$link.TargetPath = $exe
$link.Arguments = $arguments
$link.WindowStyle = 7   # thu nhỏ, để không nháy cửa sổ khi đăng nhập
$link.Description = 'Copy nhiều ảnh đã chấm vào clipboard (Zalo Grader)'
$link.Save()
Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden

for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Method Options -Uri 'http://127.0.0.1:8765/copy' -Headers @{ Origin = 'http://localhost:8000' } -TimeoutSec 3
        if ($r.StatusCode -eq 200) { Write-Host 'Đã cài và đang chạy.'; exit 0 }
    } catch { $null = $_ }
}
Write-Host 'Chưa chạy được. Hãy chạy lệnh sau để xem lỗi rồi gửi lại:'
Write-Host '  powershell -NoProfile -ExecutionPolicy Bypass -STA -File "$env:LOCALAPPDATA\zalo-grader-copy\copy_helper.ps1"'
exit 1
