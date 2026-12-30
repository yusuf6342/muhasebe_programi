# Ana makinede mobil API bağlantısını inceler ve yalnız mobil servisi onarır.
# PostgreSQL, masaüstü programı ve diğer terminallere dokunmaz. Parola değiştirmez.
param([switch]$YalnizIncele)
$ErrorActionPreference = 'Stop'
$Kaynak = $PSScriptRoot
$Gorev = 'CinMuhasebe_MobilAPI'
$damga = Get-Date -Format 'yyyyMMdd_HHmmss'
$Rapor = Join-Path $Kaynak "rapor_$damga.txt"

function Yaz([string]$m) {
    Write-Host $m
    Add-Content -LiteralPath $Rapor -Value $m -Encoding UTF8
}
function Bolum([string]$m) { Yaz ''; Yaz "== $m ==" }

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$pr = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'PowerShell penceresini servisi kuran Windows kullanıcısıyla yönetici olarak açın.'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Yaz "Makine: $env:COMPUTERNAME  Zaman: $(Get-Date -Format 'dd.MM.yyyy HH:mm:ss')"
Yaz "Windows açılışı: $((Get-CimInstance Win32_OperatingSystem).LastBootUpTime)"

Bolum 'Mobil API servisi'
$t = Get-ScheduledTask -TaskName $Gorev -ErrorAction SilentlyContinue
if (-not $t) { Yaz 'CinMuhasebe_MobilAPI görevi bulunamadı.'; throw 'Mobil servis görevi yok.' }
$ti = Get-ScheduledTaskInfo -TaskName $Gorev
Yaz "Görev: $($t.State)  Son çalışma: $($ti.LastRunTime)  Son sonuç: $($ti.LastTaskResult)"
Yaz "Oturum türü: $($t.Principal.LogonType)  Tetikleyici: $(@($t.Triggers | ForEach-Object { $_.CimClass.CimClassName }) -join ', ')"
$action = @($t.Actions)[0]
$Kok = [IO.Path]::GetFullPath([string]$action.WorkingDirectory).TrimEnd('\')
if ([string]$action.Arguments -notmatch '--ayar\s+"([^"]+)"') { throw 'Mobil servis ayar dosyası bulunamadı.' }
$AyarYolu = $Matches[1]
$a = Get-Content -LiteralPath $AyarYolu -Raw -Encoding UTF8 | ConvertFrom-Json
$Durum = [string]$a.durum_klasoru
if ($a.beklenen_firma_db -ne 'cin_firma_dnm_d2_20260901') { throw 'Firma veritabanı eşleşmiyor.' }
$varsayilan = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'CinMuhasebe\MobilServis')).TrimEnd('\')
if ([IO.Path]::GetFullPath($Durum).TrimEnd('\') -ne $varsayilan) {
    throw 'Bu betik mobil servisi kuran Windows kullanıcısıyla çalıştırılmalıdır.'
}
Yaz "Kod klasörü: $Kok"
Yaz "Etkin: $($a.etkin)  Adres: $($a.genel_adres)  Dinleme: $($a.host):$($a.port)  Yazma: $($a.yazma)"
foreach ($f in 'durdur', 'izleyici_durdur', 'bakim', 'servis.pid') {
    if (Test-Path -LiteralPath (Join-Path $Durum $f)) { Yaz "Durum işareti var: $f" }
}
foreach ($log in 'mobil.log', 'izleyici.log') {
    $p = Join-Path $Durum $log
    if (Test-Path -LiteralPath $p) {
        Yaz "-- $log (son satırlar)"
        Get-Content -LiteralPath $p -Tail 40 -Encoding UTF8 | ForEach-Object { Yaz $_ }
    }
}
try {
    $c = New-Object Security.Cryptography.X509Certificates.X509Certificate2([string]$a.sertifika)
    Yaz "Sertifika: $($c.Subject)  Bitiş: $($c.NotAfter)"
} catch { Yaz "Sertifika okunamadı: $($_.Exception.Message)" }

Bolum 'Tailscale'
$ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$tss = Get-Service -Name Tailscale -ErrorAction SilentlyContinue
if ($tss) { Yaz "Tailscale hizmeti: $($tss.Status) ($($tss.StartType))" } else { Yaz 'Tailscale hizmeti bulunamadı.' }
if ((Test-Path $ts) -and $tss -and $tss.Status -eq 'Running') {
    try {
        $st = (& $ts status --json) -join "`n" | ConvertFrom-Json
        Yaz "Durum: $($st.BackendState)  Ad: $($st.Self.DNSName)  IP: $(@($st.Self.TailscaleIPs) -join ', ')  Çevrimiçi: $($st.Self.Online)"
        if ($st.Health) { Yaz "Uyarılar: $(@($st.Health) -join ' | ')" }
        if ($st.Peer) {
            foreach ($p in $st.Peer.PSObject.Properties) {
                $v = $p.Value
                Yaz "Cihaz: $($v.HostName) ($($v.OS)) çevrimiçi=$($v.Online) son=$($v.LastSeen)"
            }
        }
    } catch { Yaz "Tailscale durumu okunamadı: $($_.Exception.Message)" }
    $ErrorActionPreference = 'Continue'
    $serve = (& $ts serve status 2>&1) -join ' '
    $ErrorActionPreference = 'Stop'
    Yaz "Tailscale serve: $serve"
}

Bolum '8443 erişimi'
function PortYaz {
    $l = @(Get-NetTCPConnection -LocalPort ([int]$a.port) -State Listen -ErrorAction SilentlyContinue)
    if ($l.Count) { foreach ($x in $l) { Yaz "Dinleniyor: $($x.LocalAddress):$($x.LocalPort) PID $($x.OwningProcess)" } }
    else { Yaz "Port $($a.port) dinlenmiyor." }
}
function Saglik {
    try { return Invoke-RestMethod -Uri (([string]$a.genel_adres).TrimEnd('/') + '/api/v1/saglik') -TimeoutSec 12 }
    catch { return $null }
}
PortYaz
$k = Get-NetFirewallRule -Name 'CinMuhasebe_MobilAPI_HTTPS' -ErrorAction SilentlyContinue
if ($k) {
    $uzak = ($k | Get-NetFirewallAddressFilter).RemoteAddress -join ', '
    Yaz "Güvenlik duvarı kuralı: $($k.Enabled) $($k.Action) uzak=$uzak"
} else { Yaz 'Güvenlik duvarı kuralı CinMuhasebe_MobilAPI_HTTPS yok.' }
$s = Saglik
if ($s) { Yaz "Sağlık: api=$($s.api) veritabanı=$($s.veritabani) sürüm=$($s.surum) bakım=$($s.bakim)" }
else { Yaz 'Sağlık: HTTPS yanıtı alınamadı.' }

Bolum 'PostgreSQL'
Get-Service | Where-Object { $_.Name -like 'postgresql*' } | ForEach-Object { Yaz "$($_.Name): $($_.Status) ($($_.StartType))" }
$bag = Get-Content -LiteralPath (Join-Path $Kok 'baglanti_ayari.json') -Raw -Encoding UTF8 | ConvertFrom-Json
Yaz "API bağlantı hedefi: $($bag.postgres.host):$($bag.postgres.port) $($bag.postgres.firma_db) ssl=$($bag.postgres.sslmode)"
$Python = [string]$action.Execute
if ([IO.Path]::GetFileName($Python) -ieq 'pythonw.exe') { $Python = Join-Path (Split-Path -Parent $Python) 'python.exe' }
$kontrol = @'
import sys
from sqlalchemy import text
from mobil.__main__ import ayar_oku, ortam_hazirla, olustur, _firma_motorlari
a = ayar_oku(sys.argv[1]); a["yazma"] = False; ortam_hazirla(a)
try:
    app = olustur(a)
    with app.sistem.connect() as c:
        print("sistem_db=ok", c.execute(text("select pg_postmaster_start_time()")).scalar())
    for f, e in _firma_motorlari(app):
        with e.connect() as c:
            print("firma_db=ok", c.execute(text("select current_database()")).scalar())
    with app._db() as d:
        for r in d.execute("select zaman,kullanici_id,islem,sonuc from denetim where islem='giris' order by id desc limit 15"):
            print("giris", *tuple(r))
        print("basarisiz_deneme", d.execute("select count(*) from denemeler").fetchone()[0])
except Exception as exc:
    print("hata", type(exc).__name__, type(exc.__cause__).__name__ if exc.__cause__ else "")
'@
$gecici = Join-Path $env:TEMP "cin_mobil_tani_$damga.py"
[IO.File]::WriteAllText($gecici, $kontrol, (New-Object Text.UTF8Encoding($false)))
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = $Kok
Push-Location $Kok
$ErrorActionPreference = 'Continue'
try { & $Python $gecici $AyarYolu 2>$null | ForEach-Object { Yaz "$_" } }
finally { $ErrorActionPreference = 'Stop'; Pop-Location; Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue; Remove-Item $gecici -ErrorAction SilentlyContinue }

Bolum 'Önceki veritabanı kesintisi'
$bas = (Get-Date).AddDays(-2)
Get-WinEvent -FilterHashtable @{LogName = 'System'; StartTime = $bas; Id = 41, 1074, 6005, 6006, 6008, 7031, 7034} -ErrorAction SilentlyContinue |
    Select-Object -First 15 | ForEach-Object { Yaz "$($_.TimeCreated) [$($_.Id)] $(($_.Message -split "`n")[0])" }
$pgLog = Get-ChildItem (Join-Path $env:ProgramFiles 'PostgreSQL\*\data\log\*.log') -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 3
foreach ($l in $pgLog) {
    Yaz "-- $($l.Name)"
    Select-String -LiteralPath $l.FullName -Pattern 'FATAL|PANIC|shutting down|shut down|ready to accept|recovery|interrupted|terminated|could not receive|connection reset' |
        Select-Object -Last 20 | ForEach-Object { Yaz $_.Line }
}

if ($YalnizIncele) { Yaz ''; Yaz "Yalnız inceleme yapıldı. Rapor: $Rapor"; return }

Bolum 'Onarım'
if ($tss -and $tss.Status -ne 'Running') {
    Start-Service -Name Tailscale
    Yaz 'Tailscale hizmeti başlatıldı.'
    Start-Sleep -Seconds 8
}
if ($a.tailscale_ad -and -not $k) {
    New-NetFirewallRule -Name 'CinMuhasebe_MobilAPI_HTTPS' -DisplayName 'Cin Muhasebe Mobil API HTTPS' -Direction Inbound `
        -Action Allow -Protocol TCP -LocalPort 8443 -RemoteAddress @('100.64.0.0/10', 'fd7a:115c:a1e0::/48') -Profile Any | Out-Null
    Yaz 'Eksik 8443 güvenlik duvarı kuralı yalnız Tailscale adresleri için eklendi.'
} elseif ($k -and $k.Enabled -ne 'True') {
    Enable-NetFirewallRule -Name 'CinMuhasebe_MobilAPI_HTTPS'
    Yaz '8443 güvenlik duvarı kuralı yeniden etkinleştirildi.'
}

$manifest = Get-Content -LiteralPath (Join-Path $Kaynak 'yama\manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$secilen = $null
foreach ($v in $manifest.PSObject.Properties) {
    $uygun = $true
    foreach ($d in $v.Value.PSObject.Properties) {
        $h = Join-Path $Kok ($d.Name -replace '/', '\')
        if ($d.Value.once) {
            if (-not (Test-Path -LiteralPath $h) -or (Get-FileHash -LiteralPath $h -Algorithm SHA256).Hash -ne $d.Value.once) { $uygun = $false; break }
        } elseif (Test-Path -LiteralPath $h) { $uygun = $false; break }
    }
    if ($uygun) { $secilen = $v; break }
}

function MobilDurdur {
    if ((Get-ScheduledTask -TaskName $Gorev).State -eq 'Running') {
        & (Join-Path $Kok 'mobil\servis.ps1') -Islem Durdur
        if ((Get-ScheduledTask -TaskName $Gorev).State -eq 'Running') { throw 'Mobil servis durmadı.' }
    }
    Remove-Item -LiteralPath (Join-Path $Durum 'izleyici_durdur'), (Join-Path $Durum 'durdur') -ErrorAction SilentlyContinue
}
function MobilBaslat {
    Start-ScheduledTask -TaskName $Gorev
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $r = Saglik
        if ($r -and $r.api -eq 'calisiyor' -and $r.veritabani) { return $r }
    }
    return $null
}

MobilDurdur
$Yedek = Join-Path $Durum "kod_yedekleri\baglanti_$damga"
if ($secilen) {
    $yk = Join-Path $Kaynak "yama\$($secilen.Name)"
    foreach ($d in $secilen.Value.PSObject.Properties) {
        $rel = $d.Name -replace '/', '\'
        if ((Get-FileHash -LiteralPath (Join-Path $yk $rel) -Algorithm SHA256).Hash -ne $d.Value.sonra) { throw "Yama dosyası doğrulanamadı: $rel" }
    }
    foreach ($d in $secilen.Value.PSObject.Properties) {
        $rel = $d.Name -replace '/', '\'
        $h = Join-Path $Kok $rel
        if (Test-Path -LiteralPath $h) {
            $y = Join-Path $Yedek $rel
            New-Item -ItemType Directory -Force (Split-Path -Parent $y) | Out-Null
            Copy-Item -LiteralPath $h -Destination $y -Force
        }
        Copy-Item -LiteralPath (Join-Path $yk $rel) -Destination $h -Force
    }
    Yaz "Bağlantı düzeltmesi uygulandı ($($secilen.Name)). Önceki dosyalar: $Yedek"
} else {
    Yaz 'Canlı kod bilinen sürümlerle eşleşmedi veya düzeltme zaten uygulanmış. Kod değiştirilmeden servis başlatılıyor.'
}

$r = MobilBaslat
if (-not $r -and $secilen) {
    Yaz 'Düzeltme sonrası servis doğrulanamadı; önceki dosyalar geri yükleniyor.'
    MobilDurdur
    foreach ($d in $secilen.Value.PSObject.Properties) {
        $rel = $d.Name -replace '/', '\'
        $h = Join-Path $Kok $rel
        if ($d.Value.once) { Copy-Item -LiteralPath (Join-Path $Yedek $rel) -Destination $h -Force }
        else { Remove-Item -LiteralPath $h -ErrorAction SilentlyContinue }
    }
    $r = MobilBaslat
}
PortYaz
if ($r) { Yaz "Mobil API çalışıyor ve veritabanına erişiyor. Sürüm $($r.surum)." }
else {
    Yaz 'Mobil API hâlâ yanıt vermiyor.'
    foreach ($log in 'mobil.log', 'izleyici.log') {
        $p = Join-Path $Durum $log
        if (Test-Path -LiteralPath $p) { Get-Content -LiteralPath $p -Tail 15 -Encoding UTF8 | ForEach-Object { Yaz $_ } }
    }
}
Yaz "Rapor: $Rapor"
