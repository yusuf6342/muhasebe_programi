# Yalnız mobil servis kodunu ve ayarını geri alır. Veritabanı yedeği yüklenmez.
$ErrorActionPreference = 'Stop'
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'PowerShell penceresini servisi kuran Windows kullanıcısıyla yönetici olarak açın.'
}
$Yedek = $PSScriptRoot
$g = Get-Content -LiteralPath (Join-Path $Yedek '_geri_donus.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$Gorev = 'CinMuhasebe_MobilAPI'
$t = Get-ScheduledTask -TaskName $Gorev
$action = @($t.Actions)[0]
$Kok = [IO.Path]::GetFullPath([string]$action.WorkingDirectory).TrimEnd('\')
if ($Kok -ne [string]$g.kok) { throw 'Yedek, çalışan mobil servis klasörüne ait değil.' }
if ([string]$action.Arguments -notmatch '--ayar\s+"([^"]+)"' -or $Matches[1] -ne [string]$g.ayar) {
    throw 'Yedek, çalışan mobil servis ayarına ait değil.'
}
if (-not (Test-Path -LiteralPath (Join-Path $Yedek '_servis_ayari.json'))) { throw 'Önceki servis ayarı bulunamadı.' }

function HedefYol([string]$kok, [string]$ad) {
    if ([IO.Path]::IsPathRooted($ad) -or $ad -match '(^|[\\/])\.\.([\\/]|$)' -or $ad.Contains(':')) {
        throw "Geçersiz dosya yolu: $ad"
    }
    $p = [IO.Path]::GetFullPath((Join-Path $kok $ad))
    if (-not $p.StartsWith($kok.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "Geçersiz dosya yolu: $ad" }
    return $p
}
foreach ($d in $g.dosyalar) {
    [void](HedefYol $Kok $d.ad)
    if ($d.vardi -and -not (Test-Path -LiteralPath (HedefYol $Yedek $d.ad) -PathType Leaf)) {
        throw "Yedek dosyası eksik: $($d.ad)"
    }
}
$calisiyordu = $t.State -eq 'Running'
if ($calisiyordu) {
    & (Join-Path $Kok 'mobil\servis.ps1') -Islem Durdur
    if ((Get-ScheduledTask -TaskName $Gorev).State -eq 'Running') { throw 'Mobil servis durmadı.' }
}
foreach ($d in $g.dosyalar) {
    $hedef = HedefYol $Kok $d.ad
    if ($d.vardi) {
        Copy-Item -LiteralPath (HedefYol $Yedek $d.ad) -Destination $hedef -Force
    } elseif (Test-Path -LiteralPath $hedef -PathType Leaf) {
        Remove-Item -LiteralPath $hedef -Force
    }
}
Copy-Item -LiteralPath (Join-Path $Yedek '_servis_ayari.json') -Destination $g.ayar -Force
if ($calisiyordu) { Start-ScheduledTask -TaskName $Gorev }
Write-Host 'Önceki mobil servis geri yüklendi. Veritabanındaki kayıtlar korundu.'
