#Requires -Version 5.1
<# Kilitsiz + kilitli senaryo — gercek T2 kurulumuna dokunmaz. #>
$ErrorActionPreference = "Stop"
$RepoKur = $PSScriptRoot
$Tmp = Join-Path $env:TEMP ("d2_kilit_test_" + [guid]::NewGuid().ToString("N"))
$Paket = Join-Path $Tmp "paket"
$Hedef = Join-Path $Tmp "hedef"
New-Item -ItemType Directory -Force -Path @(
    "$Paket\CinMuhasebe\_internal",
    "$Paket\kurulum",
    "$Hedef\CinMuhasebe\_internal"
) | Out-Null

# Sahte paket
$exeBytes = [byte[]](1..64)
[IO.File]::WriteAllBytes("$Paket\CinMuhasebe\CinMuhasebe.exe", $exeBytes)
Set-Content "$Paket\CinMuhasebe\_internal\x.txt" "ok" -Encoding ASCII
Set-Content "$Paket\CinMuhasebe\BUILD_INFO.txt" "APP_VERSION=1.1.47`nEXE_SHA256=TEST" -Encoding ASCII
Copy-Item "$RepoKur\00_D2_GUNCELLE.ps1" "$Paket\kurulum\00_D2_GUNCELLE.ps1"
$sha = (Get-FileHash "$Paket\CinMuhasebe\CinMuhasebe.exe" -Algorithm SHA256).Hash
Set-Content "$Paket\kurulum\BEKLENEN_SHA256.txt" $sha -Encoding ASCII
# Eski kurulum + baglanti
[IO.File]::WriteAllBytes("$Hedef\CinMuhasebe\CinMuhasebe.exe", [byte[]](9..20))
Set-Content "$Hedef\CinMuhasebe\_internal\eski.txt" "eski" -Encoding ASCII
Set-Content "$Hedef\CinMuhasebe\baglanti_ayari.json" '{"kipi":"yerel_ag_postgres","postgres":{"host":"192.168.1.114"}}' -Encoding UTF8

function Invoke-Guncelle([string]$Label) {
    Write-Host "=== $Label ==="
    # Betik kendi cwd'sini TEMP'e alir; biz bilerek hedefe girip baslatiyoruz
    Set-Location $Hedef\CinMuhasebe
    [Environment]::CurrentDirectory = "$Hedef\CinMuhasebe"
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$Paket\kurulum\00_D2_GUNCELLE.ps1" `
        -PaketKok $Paket -Rol TERMINAL2 -HedefKok $Hedef -AcmaYok -Force
    return $LASTEXITCODE
}

# 1) Kilitsiz (cwd hedefte baslasa bile)
$code1 = Invoke-Guncelle "KILITSIZ cwd=hedef"
$bag = Get-Content "$Hedef\CinMuhasebe\baglanti_ayari.json" -Raw
$shaYeni = (Get-FileHash "$Hedef\CinMuhasebe\CinMuhasebe.exe" -Algorithm SHA256).Hash
$ok1 = ($code1 -eq 0) -and ($shaYeni -eq $sha) -and ($bag -match '192\.168\.1\.114')
Write-Host "KILITSIZ_OK=$ok1 exit=$code1 sha_match=$($shaYeni -eq $sha) baglanti_korundu=$($bag -match '192\.168\.1\.114')"

# 2) Kilitli: dosya tutamaci
$lockPath = "$Hedef\CinMuhasebe\_internal\x.txt"
if (-not (Test-Path $lockPath)) { Set-Content $lockPath "lockme" -Encoding ASCII }
$fs = [IO.File]::Open($lockPath, 'Open', 'Read', 'None')  # paylasimsiz
try {
    Set-Location $env:TEMP
    [Environment]::CurrentDirectory = $env:TEMP
    # Yeniden eski SHA farki icin Force ile paket sha ayni — Force yine kopyalar
    # Once kurulu = paket sha → skipCopy; Force ile atlat
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$Paket\kurulum\00_D2_GUNCELLE.ps1" `
        -PaketKok $Paket -Rol TERMINAL2 -HedefKok $Hedef -AcmaYok -Force
    $code2 = $LASTEXITCODE
} catch {
    $code2 = 1
    Write-Host "KILITLI_YAKALANDI: $($_.Exception.Message)"
} finally {
    $fs.Close()
    $fs.Dispose()
}
# Kilitliyken basarisiz olmali VEYA Assert firlatmali (exit != 0)
$ok2 = ($code2 -ne 0)
Write-Host "KILITLI_ENGELLENDI=$ok2 exit=$code2"

# Baglanti hâlâ duruyor mu
$bag2 = Get-Content "$Hedef\CinMuhasebe\baglanti_ayari.json" -Raw -ErrorAction SilentlyContinue
Write-Host "BAGLANTI_SONRA=$($bag2 -match '192\.168\.1\.114')"

Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
if (-not ($ok1 -and $ok2)) { exit 1 }
Write-Host "TEST_OK"
exit 0
