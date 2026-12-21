# Bản Windows của copy_helper.py: đưa nhiều ảnh vào clipboard dưới dạng danh sách FILE, dán một lần vào Zalo Web ra các ảnh rời.
# Chạy NGOÀI Docker, cài một lần bằng copy-anh\install.ps1. Chỉ dùng Windows PowerShell 5.1 có sẵn trong Windows.
# Giữ file này ở dạng UTF-8 có BOM, nếu không PowerShell 5.1 đọc sai tiếng Việt.
$ErrorActionPreference = 'Stop'
$Port = 8765   # đổi thì sửa cả COPY_HELPER trong app/static/index.html
$Origins = @('http://localhost:8000', 'http://127.0.0.1:8000')
$Cache = Join-Path (Join-Path $env:LOCALAPPDATA 'zalo-grader-copy') 'anh'
$MaxImages = 100
$MaxBytes = 300MB
$Keep = 3   # giữ vài lần copy gần nhất: Zalo có thể còn đang đọc file của lần trước

# --- clipboard (test trên Linux thay đoạn này)
Add-Type -AssemblyName System.Windows.Forms
function Set-ClipboardFiles([string[]]$Paths) {
    $list = New-Object System.Collections.Specialized.StringCollection
    $list.AddRange($Paths)
    [System.Windows.Forms.Clipboard]::SetFileDropList($list)   # tự thử lại khi chương trình khác đang giữ clipboard
}
# --- hết clipboard

function ConvertFrom-Body([string]$Text) {
    if ($PSVersionTable.PSVersion.Major -ge 6) { return ConvertFrom-Json $Text }
    Add-Type -AssemblyName System.Web.Extensions
    $js = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $js.MaxJsonLength = [int]::MaxValue   # mặc định chỉ 2 MB
    return $js.DeserializeObject($Text)
}

# Tên file chỉ gồm chữ không dấu, số, gạch: không trỏ ra ngoài thư mục tạm
function Get-SafeName([string]$Name) {
    $s = $Name.Replace([string][char]0x111, 'd').Replace([string][char]0x110, 'D').Normalize([Text.NormalizationForm]::FormKD)
    $s = [regex]::Replace($s, '[^\x00-\x7F]', '')
    $s = [regex]::Replace($s, '[^A-Za-z0-9-]+', '_').Trim('_')
    if ($s.Length -gt 40) { $s = $s.Substring(0, 40) }
    if ($s) { return $s }
    return 'bai'
}

function Clear-Old([int]$KeepCount) {
    Get-ChildItem -LiteralPath $Cache -Directory | Where-Object { $_.Name -match '^\d+$' } |
        Sort-Object { [long]$_.Name } -Descending | Select-Object -Skip $KeepCount |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

function Save-Images($Images) {
    $all = @($Images | Where-Object { $null -ne $_ })
    if ($all.Count -lt 1 -or $all.Count -gt $MaxImages) { throw [ArgumentException]'Số ảnh không hợp lệ.' }
    $files = @()
    foreach ($im in $all) {
        try { $bytes = [Convert]::FromBase64String([string]$im.data) } catch { throw [ArgumentException]'Dữ liệu ảnh không hợp lệ.' }
        if ($bytes.Length -lt 3 -or $bytes[0] -ne 0xFF -or $bytes[1] -ne 0xD8 -or $bytes[2] -ne 0xFF) { throw [ArgumentException]'Chỉ nhận ảnh JPEG.' }
        $files += , @((Get-SafeName ([string]$im.name)), $bytes)
    }
    $folder = Join-Path $Cache ([string][DateTime]::UtcNow.Ticks)
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    $i = 0
    foreach ($f in $files) {
        $i++
        $path = Join-Path $folder ('{0:d2}_{1}.jpg' -f $i, $f[0])
        [IO.File]::WriteAllBytes($path, $f[1])
        $path
    }
}

function Send-Reply($Context, [int]$Code, $Body) {
    $res = $Context.Response
    $origin = $Context.Request.Headers['Origin']
    $res.StatusCode = $Code
    if ($Origins -ccontains $origin) {
        $res.Headers.Add('Access-Control-Allow-Origin', $origin)
        $res.Headers.Add('Access-Control-Allow-Headers', 'Content-Type')
        $res.Headers.Add('Access-Control-Allow-Methods', 'POST')
        $res.Headers.Add('Access-Control-Allow-Private-Network', 'true')
        $res.Headers.Add('Vary', 'Origin')
    }
    $data = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json $Body -Compress))
    $res.ContentType = 'application/json; charset=utf-8'
    $res.ContentLength64 = $data.Length
    $res.OutputStream.Write($data, 0, $data.Length)
    $res.Close()
}

function Invoke-Request($Context) {
    $req = $Context.Request
    # chỉ trang chấm bài được gọi; trang web khác không ghi được clipboard của máy
    if ($Origins -cnotcontains $req.Headers['Origin']) { Send-Reply $Context 403 @{ detail = 'Trang này không được phép.' }; return }
    if ($req.HttpMethod -eq 'OPTIONS') { Send-Reply $Context 200 @{}; return }
    if ($req.HttpMethod -ne 'POST' -or $req.Url.AbsolutePath -ne '/copy') { Send-Reply $Context 404 @{ detail = 'Không có địa chỉ này.' }; return }
    if ($req.ContentLength64 -le 0 -or $req.ContentLength64 -gt $MaxBytes) { Send-Reply $Context 400 @{ detail = 'Dữ liệu ảnh quá lớn hoặc rỗng.' }; return }
    try {
        $reader = New-Object IO.StreamReader($req.InputStream, [Text.Encoding]::UTF8)
        try { $body = ConvertFrom-Body $reader.ReadToEnd() } catch { throw [ArgumentException]'Dữ liệu gửi lên không hợp lệ.' }
        $paths = @(Save-Images $body.images)
    } catch [ArgumentException] { Send-Reply $Context 400 @{ detail = $_.Exception.Message }; return }
    try { Set-ClipboardFiles $paths } catch { Send-Reply $Context 500 @{ detail = 'Không ghi được clipboard: ' + $_.Exception.Message }; return }
    Clear-Old $Keep
    Send-Reply $Context 200 @{ count = $paths.Count }
}

New-Item -ItemType Directory -Path $Cache -Force | Out-Null
$listener = New-Object System.Net.HttpListener
$listener.Prefixes.Add("http://127.0.0.1:$Port/")
$listener.Start()   # cổng đang bị dùng (đã có một bản đang chạy) thì báo lỗi và thoát
Clear-Old 0         # vừa mở máy: xoá hết ảnh bài làm còn sót
while ($true) {
    $context = $listener.GetContext()
    try { Invoke-Request $context }
    catch { try { $context.Response.Abort() } catch { $null = $_ } }   # trình duyệt ngắt giữa chừng: bỏ qua, chạy tiếp
}
