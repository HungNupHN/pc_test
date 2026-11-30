<#
.SYNOPSIS
    Dong bo code 1 chieu tu Mac SMB Share sang o C:\BenchLab noi bo tren Windows.
    Tuyet doi KHONG chay benchmark hay ghi log CSV truc tiep qua o mang SMB!
.EXAMPLE
    .\scripts\sync_from_mac.ps1 -Source "\\192.168.1.10\pc_test" -Dest "C:\BenchLab"
#>
param(
    [Parameter(Mandatory=$true)]
    [string]$Source,

    [string]$Dest = "C:\BenchLab"
)

if (-not (Test-Path $Source)) {
    Write-Error "Khong tim thay thu muc nguon: $Source"
    exit 1
}

Write-Host "Dang dong bo ma nguon tu $Source -> $Dest (loai tru runs/, .venv/, tools/)..." -ForegroundColor Cyan
robocopy $Source $Dest /MIR /XD ".venv" "venv" "__pycache__" ".git" "runs" "tools" /XF "*.pyc" ".DS_Store" /R:2 /W:1
Write-Host "Hoan tat! Hay chay: cd $Dest ; python main.py --remote" -ForegroundColor Green
