# Cin Muhasebe - ayni derlemeden Ana Makine + T2 guncelleme paketi (EXE + ZIP).
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\build_guncelleme_paketleri.ps1 `
#     -DistDir C:\CinMuhasebeDerleme\<damga>\dist\CinMuhasebe -Teslim kurulum\Teslim_<surum> `
#     -YedekZamani "gg.aa.yyyy ss:dd" -YedekOzeti <SHA256 firma_db|sistem_db>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$DistDir,
    [Parameter(Mandatory = $true)][string]$Teslim,
    [string]$YedekZamani = "",
    [string]$YedekOzeti = "",
    [switch]$T1Paketi
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$surum = (Select-String -LiteralPath (Join-Path $root "branding.py") -Pattern '^APP_VERSION\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$mobilSurum = (Select-String -LiteralPath (Join-Path $root "mobil\__init__.py") -Pattern '^SURUM\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$ara = Join-Path $env:TEMP "cin_paket_$surum"
$ortak = "Cin_Muhasebe_AnaMakine_T2_Guncelleme_$surum"
$t1 = "Cin_Muhasebe_T1_Guncelleme_$surum"
$bom = New-Object Text.UTF8Encoding($true)

$mobil = Join-Path $ara "mobil"
New-Item -ItemType Directory -Path $mobil -Force | Out-Null
$zipMobil = Join-Path $mobil "mobil_paket.zip"
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "mobil\paketle.py") --cikti $zipMobil
if ($LASTEXITCODE -ne 0) { throw "Mobil paket hazirlanamadi." }
[IO.File]::WriteAllText((Join-Path $mobil "guncelle.ps1"), [IO.File]::ReadAllText((Join-Path $root "mobil\guncelle.ps1"), [Text.Encoding]::UTF8), $bom)

& (Join-Path $PSScriptRoot "build_kurulum.ps1") -DistDir $DistDir -Cikti $ara -CiktiAdi $ortak -YedekZamani $YedekZamani -YedekOzeti $YedekOzeti -MobilDir $mobil
New-Item -ItemType Directory -Path $Teslim -Force | Out-Null

$paketler = @(@{ Ad = $ortak; Yer = "Kurulum sırası: önce ANA MAKİNE, sonra T2. Aynı dosyayı iki bilgisayarda ayrı ayrı çalıştırın." })
if ($T1Paketi) { $paketler += @{ Ad = $t1; Yer = "Bu paket T1 içindir." } }
foreach ($p in $paketler) {
    $exe = Join-Path $Teslim "$($p.Ad).exe"
    Copy-Item -LiteralPath (Join-Path $ara "$ortak.exe") -Destination $exe -Force
    $klasor = Join-Path $ara $p.Ad
    New-Item -ItemType Directory -Path $klasor -Force | Out-Null
    $kullanim = Join-Path $klasor "KULLANIM.txt"
    $ozet = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    $metin = @(
        "CİN Muhasebe $surum güncellemesi",
        "",
        $p.Yer,
        "",
        "1. Dosyayı güncellenecek bilgisayara indirin.",
        "2. ZIP dosyasına sağ tıklayıp 'Tümünü ayıkla' deyin.",
        "3. CİN Muhasebe'de açık işlerinizi kaydedin.",
        "4. CİN Muhasebe'yi normal şekilde kapatın.",
        "5. $($p.Ad).exe dosyasını açın.",
        "6. 'Mevcut kurulumu güncelle' seçili kalsın. Bilgisayarın rolünü (Ana Makine / T2) doğrulayın.",
        "7. Kur düğmesine basın. Ana makinede Windows izin isterse Evet deyin.",
        "8. Programı eski masaüstü kısayolundan açın.",
        "",
        "Ana makinede mobil servis de $mobilSurum sürümüne güncellenir. Telefona yeni uygulama kurmanız gerekmez; mobil sayfayı yenileyin.",
        "T2'de yalnız program güncellenir.",
        "Ortak veritabanı hazırlığı T1 güncellemesinde yapılır. Güncellenmemiş eski sürümler cari borç/alacak dekontu kaydedemez.",
        "Bu bilgisayarın firma, bağlantı, lisans ve kullanıcı ayarları korunur.",
        "Veritabanı sıfırlanmaz, yedek geri yüklenmez. USB gerekmez.",
        "",
        "Dosya doğrulama (SHA-256): $ozet"
    ) -join "`r`n"
    [IO.File]::WriteAllText($kullanim, $metin + "`r`n", $bom)
    $zip = Join-Path $Teslim "$($p.Ad).zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -LiteralPath $exe, $kullanim -DestinationPath $zip
}
Copy-Item -LiteralPath (Join-Path $ara "$ortak.sha256.txt") -Destination $Teslim -Force
Add-Content -LiteralPath (Join-Path $Teslim "$ortak.sha256.txt") -Encoding UTF8 -Value (
    "{0}  mobil_paket.zip (mobil {1})" -f (Get-FileHash -LiteralPath $zipMobil -Algorithm SHA256).Hash, $mobilSurum)
Remove-Item -LiteralPath $ara -Recurse -Force
Get-ChildItem -LiteralPath $Teslim -File | ForEach-Object {
    "{0}  {1}  {2}" -f (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash, $_.Length, $_.FullName
}
