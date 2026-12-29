# Cin Muhasebe mobil API servisi. Yalnız ana makinede çalıştırılır.
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Kur','Baslat','Durdur','Durum','Kaldir','Eslestir')]
    [string]$Islem,
    [string]$Baglanti = "$env:LOCALAPPDATA\CinMuhasebe\DNM_D2\CinMuhasebe\baglanti_ayari.json",
    [string]$Firma = 'DNM_D2',
    [string]$Veritabani = 'cin_firma_dnm_d2_20260901',
    [string]$Python = '',
    [ValidateSet('Tailscale','Yerel')]
    [string]$Ag = 'Tailscale',
    [switch]$Yazma,
    [switch]$YalnizOturumAcilinca
)
$ErrorActionPreference = 'Stop'
$Kok = Split-Path -Parent $PSScriptRoot
$Durum = Join-Path $env:LOCALAPPDATA 'CinMuhasebe\MobilServis'
$Ayar = Join-Path $Durum 'ayar.json'
$Gorev = 'CinMuhasebe_MobilAPI'
$Kural = 'CinMuhasebe_MobilAPI_HTTPS'

if (-not $Python) {
    foreach ($aday in @((Join-Path $Kok 'python\python.exe'), (Join-Path $Kok '.venv\Scripts\python.exe'))) {
        if (Test-Path $aday) { $Python = $aday; break }
    }
}
if (-not $Python) {
    $adaylar = @("$env:LOCALAPPDATA\Programs\Python\Python314\python.exe", "$env:ProgramFiles\Python314\python.exe")
    foreach ($aday in $adaylar) {
        if (Test-Path $aday) { $Python = $aday; break }
    }
}
if (-not $Python -and $Islem -in @('Kur','Eslestir')) { throw 'Python bulunamadı. -Python ile belirtin.' }

function Yonetici {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Bu işlem yönetici PowerShell penceresinde çalıştırılmalıdır.'
    }
}
function Durdur {
    if (-not (Test-Path $Ayar)) { return }
    New-Item -ItemType Directory -Force $Durum | Out-Null
    Set-Content -Path (Join-Path $Durum 'izleyici_durdur') -Value '1' -Encoding ASCII
    Set-Content -Path (Join-Path $Durum 'durdur') -Value '1' -Encoding ASCII
    $limit = (Get-Date).AddSeconds(90)
    do {
        $t = Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue
        if (-not $t -or $t.State -ne 'Running') { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $limit)
    $t = Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue
    if ($t -and $t.State -eq 'Running') {
        throw 'Servis henüz durmadı. Devam eden işlem zorla kapatılmadı; daha sonra tekrar kontrol edin.'
    }
    Remove-Item (Join-Path $Durum 'izleyici_durdur'),(Join-Path $Durum 'durdur') -ErrorAction SilentlyContinue
}

switch ($Islem) {
 'Kur' {
    Yonetici
    if (-not (Test-Path $Baglanti)) { throw "Bağlantı ayarı bulunamadı: $Baglanti" }
    $b = Get-Content $Baglanti -Raw -Encoding UTF8 | ConvertFrom-Json
    $yerel = @(Get-NetIPAddress | Select-Object -ExpandProperty IPAddress)
    if ($yerel -notcontains $b.postgres.host) {
        throw "Bu bilgisayar ana makine değil. Veritabanı sunucusu: $($b.postgres.host)"
    }
    if ($b.postgres.firma_db -ne $Veritabani) { throw 'Firma veritabanı eşleşmiyor.' }

    $adres = ''
    if ($Ag -eq 'Tailscale') {
        $ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
        if (-not (Test-Path $ts)) {
            throw 'Tailscale kurulu değil. Resmî Tailscale uygulamasını kurup yetkili hesapla oturum açın.'
        }
        $st = & $ts status --json | ConvertFrom-Json
        if ($st.BackendState -ne 'Running') { throw 'Tailscale oturumu açık değil.' }
        $adres = ([string]$st.Self.DNSName).TrimEnd('.')
        if (-not $adres) { throw 'Tailscale MagicDNS adı bulunamadı.' }
    } else {
        $adres = $b.postgres.host
    }

    Durdur
    New-Item -ItemType Directory -Force $Durum | Out-Null
    $kullanici = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    & icacls $Durum /inheritance:r /grant:r "${kullanici}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Servis klasörü izinleri ayarlanamadı.' }

    $argsList = @('-m','mobil.kur','--baglanti',$Baglanti,'--durum',$Durum,'--firma',$Firma,
                  '--veritabani',$Veritabani,'--adres',$adres,'--port','8443')
    if ($Ag -eq 'Tailscale') { $argsList += '--tailscale' }
    if ($Yazma) { $argsList += '--yazma' }
    Push-Location $Kok
    try {
        & $Python @argsList
        if ($LASTEXITCODE -ne 0) { throw 'Mobil servis yapılandırılamadı.' }
    } finally { Pop-Location }

    $pythonw = Join-Path (Split-Path -Parent $Python) 'pythonw.exe'
    if (-not (Test-Path $pythonw)) { $pythonw = $Python }
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$Kok\mobil\izleyici.py`" --ayar `"$Ayar`"" -WorkingDirectory $Kok
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

    if ($YalnizOturumAcilinca) {
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $kullanici
        $principal = New-ScheduledTaskPrincipal -UserId $kullanici -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $Gorev -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    } else {
        Write-Host "Windows açılışında, oturum açılmadan çalışması için $kullanici Windows parolası gerekiyor."
        $cred = Get-Credential -UserName $kullanici -Message 'Mobil servisin Windows açılışında çalışacağı kullanıcı'
        if (-not $cred) { throw 'İşlem iptal edildi.' }
        if ($cred.UserName -ne $kullanici -and $cred.UserName -ne $env:USERNAME) {
            throw 'Mevcut muhasebe bağlantısının kayıtlı olduğu Windows kullanıcısı seçilmelidir.'
        }
        $trigger = New-ScheduledTaskTrigger -AtStartup
        $trigger.Delay = 'PT30S'
        Register-ScheduledTask -TaskName $Gorev -Action $action -Trigger $trigger -Settings $settings `
            -User $kullanici -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force | Out-Null
    }

    Get-NetFirewallRule -Name $Kural -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    $uzak = if ($Ag -eq 'Tailscale') { @('100.64.0.0/10','fd7a:115c:a1e0::/48') } else { @('LocalSubnet') }
    New-NetFirewallRule -Name $Kural -DisplayName 'Cin Muhasebe Mobil API HTTPS' -Direction Inbound `
        -Action Allow -Protocol TCP -LocalPort 8443 -RemoteAddress $uzak -Profile Any | Out-Null

    Start-ScheduledTask -TaskName $Gorev
    Write-Host "Mobil servis başlatıldı: https://${adres}:8443/"
    if ($Ag -eq 'Yerel') {
        Write-Host "Telefonlara yalnız şu genel sertifikayı yükleyin: $Durum\tls\ca.pem"
    }
    Write-Host 'PostgreSQL, yedekleme ve masaüstü ayarları değiştirilmedi.'
 }
 'Baslat' {
    Remove-Item (Join-Path $Durum 'izleyici_durdur'),(Join-Path $Durum 'durdur') -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName $Gorev
 }
 'Durdur' { Durdur; Write-Host 'Mobil servis durduruldu.' }
 'Durum' {
    Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue | Select-Object TaskName,State
    if (Test-Path $Ayar) {
        $a = Get-Content $Ayar -Raw -Encoding UTF8 | ConvertFrom-Json
        [pscustomobject]@{Adres=$a.genel_adres; Yazma=$a.yazma; Firma=($a.firmalar -join ','); VPN=$a.vpn}
    }
 }
 'Kaldir' {
    Yonetici
    Durdur
    Unregister-ScheduledTask -TaskName $Gorev -Confirm:$false -ErrorAction SilentlyContinue
    Get-NetFirewallRule -Name $Kural -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host 'Mobil servis kaldırıldı. Veritabanı, yedekler ve servis durum klasörü korundu.'
 }
 'Eslestir' {
    Push-Location $Kok
    try { & $Python -m mobil eslestirme --ayar $Ayar } finally { Pop-Location }
 }
}
