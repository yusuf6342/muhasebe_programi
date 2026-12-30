# Kurulum yardımcısı: makine rolünü mevcut yapılandırmadan bulur ve ana makinede
# mevcut CinMuhasebe_MobilAPI görevini yerinde günceller. Yeni görev veya sunucu kurmaz.
param(
    [Parameter(Mandatory = $true)][ValidateSet('Rol', 'Mobil')][string]$Islem,
    [string]$AppDir = '',
    [string]$Paket = '',
    [string]$SHA256 = '',
    [string]$Sonuc = '',
    [switch]$Izole
)
$ErrorActionPreference = 'Stop'
$Gorev = 'CinMuhasebe_MobilAPI'
$Durum = Join-Path $env:LOCALAPPDATA 'CinMuhasebe\MobilServis'

function MobilVar {
    if (Test-Path -LiteralPath (Join-Path $Durum 'ayar.json')) { return $true }
    try { if (Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue) { return $true } } catch { }
    return $false
}

if ($Islem -eq 'Rol') {
    # 10 = ana makine, 11 = terminal, 12 = belirsiz
    try {
        if (-not $Izole -and (MobilVar)) { exit 10 }
        $dosya = Join-Path $AppDir 'baglanti_ayari.json'
        if (-not (Test-Path -LiteralPath $dosya)) { exit 12 }
        $b = Get-Content -LiteralPath $dosya -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($b.kipi -ne 'yerel_ag_postgres' -or -not $b.postgres.host) { exit 12 }
        $h = [string]$b.postgres.host
        if ($h -in @('127.0.0.1', 'localhost', '::1')) { exit 10 }
        $yerel = @(Get-NetIPAddress | Select-Object -ExpandProperty IPAddress)
        $adresler = @([Net.Dns]::GetHostAddresses($h) | ForEach-Object { $_.IPAddressToString })
        if (-not $adresler.Count) { exit 12 }
        foreach ($x in $adresler) { if ($yerel -contains $x) { exit 10 } }
        exit 11
    } catch { exit 12 }
}

function Bitir([int]$kod, [string]$metin) {
    if ($Sonuc) { [IO.File]::WriteAllText($Sonuc, $metin, (New-Object Text.UTF8Encoding($true))) }
    exit $kod
}

if ($Izole) { Bitir 20 'İzole deneme: mobil servis adımı çağrıldı, gerçek servise dokunulmadı.' }
try {
    $t = Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue
    if (-not $t) { Bitir 21 'Bu bilgisayarda CinMuhasebe_MobilAPI görevi bulunamadı. Yeni mobil servis kurulmadı.' }
    $cikti = & (Join-Path $PSScriptRoot 'guncelle.ps1') -Paket $Paket -SHA256 $SHA256 -Kurulum 6>&1 | Out-String
    Bitir 20 ($cikti.Trim())
} catch {
    Bitir 22 ("Mobil servis güncellenemedi: " + $_.Exception.Message)
}
