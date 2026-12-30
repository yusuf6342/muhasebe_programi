# Mevcut mobil servisin yalnız kodunu günceller. Ana makinede, servisi kuran Windows kullanıcısıyla çalıştırılır.
param(
    [Parameter(Mandatory=$true)][string]$Paket,
    [Parameter(Mandatory=$true)][string]$SHA256,
    [switch]$YazmayiAc,
    [string]$Turler = 'siparis,satis_fatura,alis_fatura,alis_siparis,tahsilat,odeme',
    [switch]$Kurulum
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$pr = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'PowerShell penceresini servisi kuran Windows kullanıcısıyla yönetici olarak açın.'
}
$Paket = (Resolve-Path -LiteralPath $Paket).Path
if ((Get-FileHash -LiteralPath $Paket -Algorithm SHA256).Hash -ne $SHA256) {
    throw 'Paket bütünlüğü doğrulanamadı.'
}
$Gorev = 'CinMuhasebe_MobilAPI'
$t = Get-ScheduledTask -TaskName $Gorev
if (@($t.Actions).Count -ne 1) { throw 'Mobil servis görevi beklenen yapıda değil.' }
$action = @($t.Actions)[0]
$Kok = [IO.Path]::GetFullPath([string]$action.WorkingDirectory).TrimEnd('\')
if (-not (Test-Path -LiteralPath (Join-Path $Kok 'mobil\izleyici.py'))) { throw "Mevcut mobil servis klasörü bulunamadı: $Kok" }
if ([string]$action.Arguments -notmatch '--ayar\s+"([^"]+)"') { throw 'Mobil servis ayar dosyası bulunamadı.' }
$AyarYolu = $Matches[1]
$a = Get-Content -LiteralPath $AyarYolu -Raw -Encoding UTF8 | ConvertFrom-Json
$Durum = [string]$a.durum_klasoru
if ($a.beklenen_firma_db -ne 'cin_firma_dnm_d2_20260901') { throw 'Firma veritabanı eşleşmiyor.' }
$yerel = @(Get-NetIPAddress | Select-Object -ExpandProperty IPAddress)
$bag = Get-Content -LiteralPath (Join-Path $Kok 'baglanti_ayari.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($yerel -notcontains $bag.postgres.host) { throw 'Bu bilgisayar ana makine değil.' }

$Python = [string]$action.Execute
if ([IO.Path]::GetFileName($Python) -ieq 'pythonw.exe') { $Python = Join-Path (Split-Path -Parent $Python) 'python.exe' }
if ($YazmayiAc) {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Mobil servisin Python yorumlayıcısı bulunamadı.' }
    if ($a.ortam -ne 'uretim') { throw 'Canlı mobil servis ayarı bekleniyor.' }
    $gecerli = @('siparis','satis_fatura','alis_fatura','alis_siparis','tahsilat','odeme')
    $secilen = @($Turler.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if (-not $secilen.Count -or @($secilen | Where-Object { $gecerli -notcontains $_ }).Count) {
        throw 'Etkinleştirilecek işlem türleri geçersiz.'
    }
}
$varsayilanDurum = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'CinMuhasebe\MobilServis')).TrimEnd('\')
if ([IO.Path]::GetFullPath($Durum).TrimEnd('\') -ne $varsayilanDurum) {
    throw 'Mobil servis durum klasörü bu Windows kullanıcısının servis klasörüyle eşleşmiyor.'
}

$damga = Get-Date -Format 'yyyyMMdd_HHmmss'
$gecici = Join-Path $env:TEMP "CinMobilGuncelleme_$damga"
$Yedek = Join-Path $Durum "kod_yedekleri\$damga"
New-Item -ItemType Directory -Force $gecici | Out-Null

function HedefYol([string]$kok, [string]$ad) {
    if ([IO.Path]::IsPathRooted($ad) -or $ad -match '(^|[\\/])\.\.([\\/]|$)' -or $ad.Contains(':')) {
        throw "Pakette geçersiz dosya yolu: $ad"
    }
    $p = [IO.Path]::GetFullPath((Join-Path $kok $ad))
    if (-not $p.StartsWith($kok.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Pakette geçersiz dosya yolu: $ad"
    }
    return $p
}

try {
    $zip = [IO.Compression.ZipFile]::OpenRead($Paket)
    try {
        foreach ($e in $zip.Entries) { [void](HedefYol $gecici $e.FullName) }
    } finally { $zip.Dispose() }
    [IO.Compression.ZipFile]::ExtractToDirectory($Paket, $gecici)
    $manifest = Get-Content -LiteralPath (Join-Path $gecici 'MOBIL_PAKET.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $dosyalar = @()
    foreach ($p in $manifest.dosyalar.PSObject.Properties) {
        $ad = $p.Name
        $kaynak = HedefYol $gecici $ad
        [void](HedefYol $Kok $ad)
        if ((Get-FileHash -LiteralPath $kaynak -Algorithm SHA256).Hash -ne [string]$p.Value) {
            throw "Dosya doğrulanamadı: $ad"
        }
        if ($ad -eq 'baglanti_ayari.json' -or $ad.StartsWith('python/') -or $ad.StartsWith('.venv/')) { continue }
        $dosyalar += $ad
    }
    $dosyalar += 'MOBIL_PAKET.json'

    $eskiManifest = Join-Path $Kok 'MOBIL_PAKET.json'
    $ayni = $false
    if (Test-Path -LiteralPath $eskiManifest) {
        $eski = Get-Content -LiteralPath $eskiManifest -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($eski.surum -and $manifest.surum -and ([version]$eski.surum -gt [version]$manifest.surum)) {
            throw "Kurulu mobil servis ($($eski.surum)) bu paketten ($($manifest.surum)) daha yeni; eski sürüme düşürülmedi."
        }
        $ayni = (Get-FileHash -LiteralPath $eskiManifest).Hash -eq (Get-FileHash -LiteralPath (Join-Path $gecici 'MOBIL_PAKET.json')).Hash
    }

    $calisiyordu = $t.State -eq 'Running'
    if ($Kurulum -and $ayni -and $calisiyordu) {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $r = Invoke-RestMethod -Uri (([string]$a.genel_adres).TrimEnd('/') + '/api/v1/saglik') -TimeoutSec 10
            if ($r.api -eq 'calisiyor' -and $r.surum -eq $manifest.surum) {
                Write-Host "Mobil servis zaten güncel: $($manifest.surum)"
                return
            }
        } catch { }
    }
    if ($calisiyordu) {
        & (Join-Path $Kok 'mobil\servis.ps1') -Islem Durdur
        # Servis betiği varsayılan durum klasörünü kullanır; gerçek görev durumunu ayrıca doğrula.
        if ((Get-ScheduledTask -TaskName $Gorev).State -eq 'Running') { throw 'Mobil servis durmadı.' }
    }

    $onceki = @{}
    $degisen = New-Object System.Collections.Generic.List[string]
    try {
        New-Item -ItemType Directory -Force $Yedek | Out-Null
        Copy-Item -LiteralPath $AyarYolu -Destination (Join-Path $Yedek '_servis_ayari.json')
        foreach ($ad in $dosyalar) {
            $hedef = HedefYol $Kok $ad
            $var = Test-Path -LiteralPath $hedef -PathType Leaf
            $onceki[$ad] = $var
            if ($var) {
                $y = HedefYol $Yedek $ad
                New-Item -ItemType Directory -Force (Split-Path -Parent $y) | Out-Null
                Copy-Item -LiteralPath $hedef -Destination $y -Force
            }
        }
        $geri = [ordered]@{
            kok = $Kok; ayar = $AyarYolu
            dosyalar = @($dosyalar | ForEach-Object { [ordered]@{ ad = $_; vardi = [bool]$onceki[$_] } })
        }
        [IO.File]::WriteAllText((Join-Path $Yedek '_geri_donus.json'), ($geri | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
        Copy-Item -LiteralPath (Join-Path $gecici 'mobil\geri_al.ps1') -Destination (Join-Path $Yedek 'geri_al.ps1') -Force
        foreach ($ad in $dosyalar) {
            $hedef = HedefYol $Kok $ad
            New-Item -ItemType Directory -Force (Split-Path -Parent $hedef) | Out-Null
            $degisen.Add($ad)
            Copy-Item -LiteralPath (HedefYol $gecici $ad) -Destination $hedef -Force
        }
        if ($YazmayiAc) {
            Push-Location $Kok
            try {
                & $Python -m mobil.etkinlestir --ayar $AyarYolu --turler $Turler
                if ($LASTEXITCODE -ne 0) { throw 'Yedekleme veya mobil yazma etkinleştirmesi başarısız.' }
            } finally { Pop-Location }
            $a = Get-Content -LiteralPath $AyarYolu -Raw -Encoding UTF8 | ConvertFrom-Json
            $calisiyordu = $true
        }
        if ($Kurulum -and $a.etkin) {
            if ($a.yazma) {
                Push-Location $Kok
                try {
                    & $Python -m mobil sema --ayar $AyarYolu
                    if ($LASTEXITCODE -ne 0) { throw 'Mobil şema hazırlığı başarısız.' }
                } finally { Pop-Location }
            }
            # Durmuş servis de yeni kodla başlatılır; ayar ve yazma izinleri değişmez.
            $calisiyordu = $true
        }
        if ($calisiyordu) {
            Remove-Item -LiteralPath (Join-Path $Durum 'izleyici_durdur'), (Join-Path $Durum 'durdur') -ErrorAction SilentlyContinue
            Start-ScheduledTask -TaskName $Gorev
            $saglik = ([string]$a.genel_adres).TrimEnd('/') + '/api/v1/saglik'
            $basarili = $false
            for ($i = 0; $i -lt 45; $i++) {
                Start-Sleep -Seconds 2
                try {
                    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                    $r = Invoke-RestMethod -Uri $saglik -TimeoutSec 10
                    if ($r.api -eq 'calisiyor' -and ($r.veritabani -is [bool]) -and $r.veritabani) {
                        if (-not $manifest.surum -or $r.surum -eq $manifest.surum) {
                            $profil = Invoke-RestMethod -Uri (([string]$a.genel_adres).TrimEnd('/') + '/api/v1/profil') -TimeoutSec 5
                            if ([bool]$profil.yazma -eq [bool]$a.yazma) {
                                if (-not $YazmayiAc -or ((@($profil.yazma_turleri) -join ',') -eq (@($a.yazma_turleri) -join ','))) {
                                    $basarili = $true; break
                                }
                            }
                        }
                    }
                } catch { }
            }
            if (-not $basarili) { throw 'Güncellenen mobil servis doğrulanamadı.' }
        }
        Write-Host "Mobil servis güncellendi: $Kok"
        Write-Host "Önceki kod: $Yedek"
        Write-Host "Mobil kayıt: $(if ($a.yazma) { 'Açık' } else { 'Salt okunur' })"
        if ($YazmayiAc) { Write-Host "Açık işlemler: $(@($a.yazma_turleri) -join ', ')" }
        Write-Host ('Geri alma: powershell -ExecutionPolicy Bypass -File "' + (Join-Path $Yedek 'geri_al.ps1') + '"')
    } catch {
        $hata = $_
        if ((Get-ScheduledTask -TaskName $Gorev).State -eq 'Running') {
            & (Join-Path $Kok 'mobil\servis.ps1') -Islem Durdur
        }
        foreach ($ad in $degisen) {
            $hedef = HedefYol $Kok $ad
            if ($onceki[$ad]) {
                Copy-Item -LiteralPath (HedefYol $Yedek $ad) -Destination $hedef -Force
            } elseif (Test-Path -LiteralPath $hedef -PathType Leaf) {
                Remove-Item -LiteralPath $hedef -Force
            }
        }
        Copy-Item -LiteralPath (Join-Path $Yedek '_servis_ayari.json') -Destination $AyarYolu -Force -ErrorAction SilentlyContinue
        if ($calisiyordu) { Start-ScheduledTask -TaskName $Gorev }
        throw $hata
    }
} finally {
    if (Test-Path -LiteralPath $gecici) { Remove-Item -LiteralPath $gecici -Recurse -Force -ErrorAction SilentlyContinue }
}
