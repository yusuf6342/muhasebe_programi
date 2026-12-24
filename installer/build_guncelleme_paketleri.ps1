# Cin Muhasebe - ayni derlemeden Ana Makine + T2 ve T1 guncelleme paketleri (EXE + ZIP).
# Kurulum dosyasi bir kez derlenir; iki teslim ayni dosyanin farkli adli kopyasidir.
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\build_guncelleme_paketleri.ps1 `
#     -DistDir C:\CinMuhasebeDerleme\<damga>\dist\CinMuhasebe -Teslim kurulum\Teslim_<surum> `
#     -YedekZamani "gg.aa.yyyy ss:dd" -YedekOzeti <SHA256 firma_db|sistem_db>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$DistDir,
    [Parameter(Mandatory = $true)][string]$Teslim,
    [string]$YedekZamani = "",
    [string]$YedekOzeti = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$surum = (Select-String -LiteralPath (Join-Path $root "branding.py") -Pattern '^APP_VERSION\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$ara = Join-Path $env:TEMP "cin_paket_$surum"
$ortak = "Cin_Muhasebe_AnaMakine_T2_Guncelleme_$surum"
$t1 = "Cin_Muhasebe_T1_Guncelleme_$surum"

& (Join-Path $PSScriptRoot "build_kurulum.ps1") -DistDir $DistDir -Cikti $ara -CiktiAdi $ortak -YedekZamani $YedekZamani -YedekOzeti $YedekOzeti
New-Item -ItemType Directory -Path $Teslim -Force | Out-Null

foreach ($p in @(@{ Ad = $ortak; Yer = "Önce ana makinede, sonra T2'de ayrı ayrı çalıştırın." },
                 @{ Ad = $t1; Yer = "Bu paket T1 içindir." })) {
    $exe = Join-Path $Teslim "$($p.Ad).exe"
    Copy-Item -LiteralPath (Join-Path $ara "$ortak.exe") -Destination $exe -Force
    $klasor = Join-Path $ara $p.Ad
    New-Item -ItemType Directory -Path $klasor -Force | Out-Null
    $kullanim = Join-Path $klasor "KULLANIM.txt"
    @(
        "CİN Muhasebe $surum güncellemesi",
        "",
        $p.Yer,
        "",
        "1. Bu sohbetten $($p.Ad).zip dosyasını indirin ve çıkarın.",
        "2. Açık işleri kaydedin ve CİN Muhasebe'yi kapatın.",
        "3. $($p.Ad).exe dosyasını çalıştırın.",
        "4. Programı mevcut masaüstü kısayolundan açın; sürüm ve firma bağlantısını kontrol edin.",
        "",
        "Mevcut kurulum kendiliğinden bulunur. Bu bilgisayarın firma, bağlantı, lisans ve kullanıcı ayarları korunur.",
        "PostgreSQL yeniden kurulmaz, veritabanı sıfırlanmaz, yedek geri yüklenmez. USB kullanılmaz."
    ) | Set-Content -LiteralPath $kullanim -Encoding UTF8
    $zip = Join-Path $Teslim "$($p.Ad).zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -LiteralPath $exe, $kullanim -DestinationPath $zip
}
Remove-Item -LiteralPath $ara -Recurse -Force
Get-ChildItem -LiteralPath $Teslim -File | ForEach-Object {
    "{0}  {1}  {2}" -f (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash, $_.Length, $_.FullName
}
