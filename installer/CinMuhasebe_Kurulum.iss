; Cin Muhasebe - kurulum / guncelleme paketi (yonetici yetkisi gerekmez)
; Derleme: powershell -NoProfile -ExecutionPolicy Bypass -File installer\build_kurulum.ps1 -DistDir <dist\CinMuhasebe>
; Surum tek kaynaktan gelir: branding.py -> APP_VERSION.
;
; Program dosyalari (yeni kurulum): {localappdata}\Programs\Cin Muhasebe
; Mevcut DNM_D2 / kisayol hedefi bulundugunda: ayni klasore GUNCELLEME yapilir.
; - baglanti_ayari.json, kullanici ayarlari, DB ve PostgreSQL baglantisi korunur.
; - Guncellemede "bos firma" / "yedekten yukle" adimlari gosterilmez.
; - Program dosyalari once yedeklenir; basarisizlikta geri yuklenir.
; - Masaustu kisayolu guncellenir.

#ifndef AppVersion
  #error AppVersion tanimli degil. installer\build_kurulum.ps1 ile derleyin.
#endif
#ifndef DistDir
  #error DistDir tanimli degil.
#endif
#ifndef BuildDate
  #error BuildDate tanimli degil.
#endif
#ifndef CiktiAdi
  #define CiktiAdi "CinMuhasebe_Setup_" + AppVersion + "_" + BuildDate
#endif
; Guncelleme oncesi alinip dogrulanan ortak PostgreSQL yedeginin zamani ve veritabani ozeti
; (SHA256 "firma_db|sistem_db"). Adres, ad ve parola pakete yazilmaz.
#ifndef YedekZamani
  #define YedekZamani ""
#endif
#ifndef YedekOzeti
  #define YedekOzeti ""
#endif

#ifndef ExeOzeti
  #define ExeOzeti ""
#endif
#ifndef MobilDir
  #define MobilDir ""
#endif
#ifndef MobilOzeti
  #define MobilOzeti ""
#endif

#define AppName "Cin Muhasebe"
#define AppExe "CinMuhasebe.exe"

[Setup]
AppId={{4E7A9C21-6B3D-4F58-A1E2-9D0C7B5F3A64}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Cin Muhasebe
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Cin Muhasebe
DefaultGroupName={param:GRUP|{#AppName}}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
PrivilegesRequired=lowest
OutputBaseFilename={#CiktiAdi}
; /IZOLE=1: paketi ayri klasorde deneme; kisayol, Baslat menusu ve kaldirma kaydi yazilmaz
Uninstallable=not IzoleDeneme
CreateUninstallRegKey=not IzoleDeneme
SetupIconFile=..\assets\branding\CinLogo.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=no
RestartApplications=no
SetupLogging=yes
InfoBeforeFile=KURULUM_VE_ILK_GIRIS.txt

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
; baglanti / kimlik / yerel DB paket kaynaklarinda yok; mevcut hedeftekiler ezilmez
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.db,*.db-wal,*.db-shm,veri_konumu.txt,VERITABANI_KONUMU.txt,test_kurulumu.txt,ILK_YONETICI_SIFRE.txt,baglanti_ayari.json,kullanici_ayarlari.json,ayarlar.json,credentials.json,evo_credentials.json,evobulut_credentials.json,\_internal\data\*"
Source: "KURULUM_VE_ILK_GIRIS.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\scripts\veri_paketle.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\ilk_kurulum_veri_yukle.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "kurulum_yardimci.ps1"; DestDir: "{tmp}"; Flags: dontcopy
#if MobilDir != ""
Source: "{#MobilDir}\mobil_paket.zip"; DestDir: "{tmp}"; Flags: dontcopy
Source: "{#MobilDir}\guncelle.ps1"; DestDir: "{tmp}"; Flags: dontcopy
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Check: not IzoleDeneme
Name: "{group}\Veri Paketinden Yükle (ilk kurulum)"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\ilk_kurulum_veri_yukle.ps1"" -HedefKlasor ""{code:VeriKlasoru}"""; WorkingDir: "{app}"; Check: IlkKurulumIkonlari
Name: "{group}\Veri Paketi Oluştur (yedek)"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -NoExit -File ""{app}\scripts\veri_paketle.ps1"" -Kaynak ""{code:VeriKlasoru}"""; WorkingDir: "{app}"; Check: not IzoleDeneme
Name: "{group}\Kurulum ve ilk giriş"; Filename: "{app}\KURULUM_VE_ILK_GIRIS.txt"; Check: not IzoleDeneme
Name: "{group}\{#AppName} Kaldır"; Filename: "{uninstallexe}"; Check: not IzoleDeneme
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"; Check: MasaustuKisayoluYazilsin

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent; Check: CalistirilabilirMi

[Code]
var
  VeriSayfasi: TInputOptionWizardPage;
  PaketSayfasi: TInputFileWizardPage;
  GuncellemeSayfasi: TInputOptionWizardPage;
  RolSayfasi: TInputOptionWizardPage;
  SunucuSayfasi: TInputQueryWizardPage;
  VeriVardi: Boolean;
  VeriYuklemeBasarisiz: Boolean;
  GuncellemeModu: Boolean;
  MevcutKurulumDir: String;
  MevcutKurulumKaynak: String;
  ProgramYedekDir: String;
  BaglantiYedekDosya: String;
  MakineSayfasi: TInputOptionWizardPage;
  TespitRol: String;
  MobilSonuc: String;
  KurulumBasladi: Boolean;
  KurulumBitti: Boolean;

function IzoleDeneme(): Boolean;
begin
  Result := ExpandConstant('{param:IZOLE|0}') = '1';
end;

function ProgramAcik(): Boolean;
var
  Bulucu, Servis, Liste: Variant;
begin
  Result := False;
  try
    Bulucu := CreateOleObject('WbemScripting.SWbemLocator');
    Servis := Bulucu.ConnectServer('.', 'root\CIMV2');
    Liste := Servis.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name = ''CinMuhasebe.exe''');
    Result := Liste.Count > 0;
  except
    Log('WMI ile acik program denetimi yapilamadi: ' + GetExceptionMessage);
  end;
end;

{ Yalniz hedef kurulum klasorundeki EXE kilitliyse engelle (baska klasordeki ornek acik kalabilir). }
function ProgramHedefteAcik(AppDir: String): Boolean;
var
  Bulucu, Servis, Liste: Variant;
  Hedef, LikeYol, Sorgu: String;
begin
  Result := False;
  Hedef := RemoveBackslashUnlessRoot(AppDir);
  if Hedef = '' then
  begin
    Result := ProgramAcik();
    exit;
  end;
  try
    LikeYol := Hedef;
    StringChangeEx(LikeYol, '\', '\\', True);
    LikeYol := LikeYol + '\\%';
    Sorgu := 'SELECT ProcessId FROM Win32_Process WHERE Name = ''CinMuhasebe.exe'' AND ExecutablePath LIKE ''' + LikeYol + '''';
    Bulucu := CreateOleObject('WbemScripting.SWbemLocator');
    Servis := Bulucu.ConnectServer('.', 'root\CIMV2');
    Liste := Servis.ExecQuery(Sorgu);
    Result := Liste.Count > 0;
    if Result then
      Log('Hedefte acik process var: ' + Hedef);
  except
    Log('Hedef kilit denetimi basarisiz, genel denetime dusuluyor: ' + GetExceptionMessage);
    Result := ProgramAcik();
  end;
end;

function DegiskenAc(S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '%LOCALAPPDATA%', GetEnv('LOCALAPPDATA'), True);
  StringChangeEx(Result, '%APPDATA%', GetEnv('APPDATA'), True);
  StringChangeEx(Result, '%USERPROFILE%', GetEnv('USERPROFILE'), True);
end;

function KonumDosyasindan(Dosya: String): String;
var
  Satirlar: TArrayOfString;
  I: Integer;
  S: String;
begin
  Result := '';
  if not LoadStringsFromFile(Dosya, Satirlar) then
    exit;
  for I := 0 to GetArrayLength(Satirlar) - 1 do
  begin
    S := Satirlar[I];
    if (Length(S) >= 3) and (Ord(S[1]) = $EF) and (Ord(S[2]) = $BB) and (Ord(S[3]) = $BF) then
      Delete(S, 1, 3);
    if (Length(S) >= 1) and (Ord(S[1]) = $FEFF) then
      Delete(S, 1, 1);
    S := Trim(S);
    if (S <> '') and (S[1] <> '#') then
    begin
      Result := DegiskenAc(S);
      exit;
    end;
  end;
end;

function ProgramKlasoru(): String;
begin
  try
    Result := ExpandConstant('{app}');
  except
    Result := WizardDirValue;
  end;
end;

function VeriKlasoru(Param: String): String;
begin
  Result := ExpandConstant('{param:VERIKLASORU|}');
  if Result = '' then
    Result := KonumDosyasindan(AddBackslash(ProgramKlasoru) + 'veri_konumu.txt');
  if Result = '' then
    Result := ExpandConstant('{localappdata}') + '\MuhasebeProgrami\data';
  Result := RemoveBackslashUnlessRoot(Result);
end;

function VeriVar(Klasor: String): Boolean;
begin
  Result := FileExists(Klasor + '\system.db') or FileExists(Klasor + '\muhasebe.db');
end;

function CalistirilabilirMi(): Boolean;
begin
  Result := not VeriYuklemeBasarisiz;
end;

function IlkKurulumIkonlari(): Boolean;
begin
  Result := (not GuncellemeModu) and (not IzoleDeneme());
end;

function ExeKlasoruMu(Klasor: String): Boolean;
begin
  Result := (Klasor <> '') and FileExists(AddBackslash(Klasor) + '{#AppExe}');
end;

function KisayolHedefKlasoru(LnkYol: String): String;
var
  Shell, Lnk: Variant;
  Hedef: String;
begin
  Result := '';
  if not FileExists(LnkYol) then
    exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Lnk := Shell.CreateShortcut(LnkYol);
    Hedef := Trim(String(Lnk.TargetPath));
    if (Hedef <> '') and FileExists(Hedef) and
       (CompareText(ExtractFileName(Hedef), '{#AppExe}') = 0) then
      Result := RemoveBackslashUnlessRoot(ExtractFilePath(Hedef))
    else if (Hedef <> '') and
            (CompareText(ExtractFileExt(Hedef), '.bat') = 0) and
            (Trim(String(Lnk.WorkingDirectory)) <> '') and
            ExeKlasoruMu(Trim(String(Lnk.WorkingDirectory))) then
      Result := RemoveBackslashUnlessRoot(Trim(String(Lnk.WorkingDirectory)));
  except
    Log('Kisayol okunamadi: ' + LnkYol + ' — ' + GetExceptionMessage);
  end;
end;

function MasaustuKisayolundanBul(var Klasor: String; var Kaynak: String): Boolean;
var
  AdayLnk, Bulunan: String;
begin
  Result := False;
  Klasor := '';
  Kaynak := '';
  AdayLnk := ExpandConstant('{autodesktop}\{#AppName}.lnk');
  Bulunan := KisayolHedefKlasoru(AdayLnk);
  if ExeKlasoruMu(Bulunan) then
  begin
    Klasor := Bulunan;
    Kaynak := 'kisayol: ' + AdayLnk;
    Result := True;
    exit;
  end;
  AdayLnk := ExpandConstant('{userdesktop}\{#AppName}.lnk');
  Bulunan := KisayolHedefKlasoru(AdayLnk);
  if ExeKlasoruMu(Bulunan) then
  begin
    Klasor := Bulunan;
    Kaynak := 'kisayol: ' + AdayLnk;
    Result := True;
    exit;
  end;
  { DNM terminal / ana kisayol adlari }
  AdayLnk := ExpandConstant('{autodesktop}\CİN MUHASEBE — DNM D2 — TERMINAL.lnk');
  Bulunan := KisayolHedefKlasoru(AdayLnk);
  if ExeKlasoruMu(Bulunan) then
  begin
    Klasor := Bulunan;
    Kaynak := 'kisayol: ' + AdayLnk;
    Result := True;
    exit;
  end;
  AdayLnk := ExpandConstant('{autodesktop}\CİN MUHASEBE — DNM D2 — ANA.lnk');
  Bulunan := KisayolHedefKlasoru(AdayLnk);
  if ExeKlasoruMu(Bulunan) then
  begin
    Klasor := Bulunan;
    Kaynak := 'kisayol: ' + AdayLnk;
    Result := True;
  end;
end;

function MevcutKurulumTespit(var Klasor: String; var Kaynak: String): Boolean;
var
  Dnm, Prog, KisayolDir, KisayolKaynak: String;
begin
  Result := False;
  Klasor := '';
  Kaynak := '';
  Dnm := ExpandConstant('{localappdata}\CinMuhasebe\DNM_D2\CinMuhasebe');
  Prog := ExpandConstant('{localappdata}\Programs\Cin Muhasebe');

  { Oncelik: DNM_D2 (canli firma / AG kurulumlari) }
  if ExeKlasoruMu(Dnm) then
  begin
    Klasor := Dnm;
    Kaynak := 'klasor: DNM_D2';
    Result := True;
    exit;
  end;

  if MasaustuKisayolundanBul(KisayolDir, KisayolKaynak) then
  begin
    Klasor := KisayolDir;
    Kaynak := KisayolKaynak;
    Result := True;
    exit;
  end;

  if ExeKlasoruMu(Prog) then
  begin
    Klasor := Prog;
    Kaynak := 'klasor: Programs\Cin Muhasebe';
    Result := True;
  end;
end;

{ Program klasoru yedegi / geri yukleme (PowerShell Copy-Item; robocopy Exec tip sorunlarindan kacinir) }
function KlasorKopyala(Kaynak, Hedef: String): Boolean;
var
  Kod: Integer;
  Cmd: String;
begin
  Result := False;
  if not DirExists(Kaynak) then
  begin
    Log('KlasorKopyala: kaynak yok ' + Kaynak);
    exit;
  end;
  if not ForceDirectories(Hedef) then
  begin
    Log('KlasorKopyala: hedef olusturulamadi ' + Hedef);
    exit;
  end;
  Cmd := '-NoProfile -ExecutionPolicy Bypass -Command "Copy-Item -Path ''' +
    Kaynak + '\*'' -Destination ''' + Hedef + ''' -Recurse -Force -ErrorAction Stop; ' +
    'if (-not (Test-Path -LiteralPath ''' + Hedef + '\CinMuhasebe.exe'')) { exit 3 }"';
  try
    if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
        Cmd, '', SW_HIDE, ewWaitUntilTerminated, Kod) then
    begin
      Log('KlasorKopyala: powershell baslatilamadi');
      exit;
    end;
    Result := Kod = 0;
    Log('KlasorKopyala kod=' + IntToStr(Kod) + ' ' + Kaynak + ' -> ' + Hedef);
  except
    Log('KlasorKopyala hata: ' + GetExceptionMessage);
    Result := False;
  end;
end;

function ProgramDosyalariniYedekle(Kaynak: String; var Yedek: String): Boolean;
begin
  if IzoleDeneme() then
    Yedek := RemoveBackslashUnlessRoot(Kaynak) + '_GERI_' + GetDateTimeString('yyyymmdd_hhnnss', '-', ':')
  else
    Yedek := ExpandConstant('{localappdata}') + '\CinMuhasebe\KURULUM_GERI_' +
      GetDateTimeString('yyyymmdd_hhnnss', '-', ':');
  Result := KlasorKopyala(Kaynak, Yedek);
  if Result then
  begin
    ProgramYedekDir := Yedek;
    Log('Program yedegi: ' + Yedek);
  end
  else
    Log('Program yedegi basarisiz: ' + Kaynak);
end;

function BaglantiyiKenaraAl(AppDir: String): Boolean;
var
  Kaynak: String;
begin
  Result := True;
  BaglantiYedekDosya := '';
  Kaynak := AddBackslash(AppDir) + 'baglanti_ayari.json';
  if not FileExists(Kaynak) then
    exit;
  BaglantiYedekDosya := ExpandConstant('{tmp}') + '\baglanti_ayari.kurulum_koruma.json';
  Result := CopyFile(Kaynak, BaglantiYedekDosya, False);
  if Result then
    Log('baglanti_ayari kenara alindi')
  else
    Log('baglanti_ayari kenara alinamadi');
end;

procedure BaglantiyiGeriYaz(AppDir: String);
begin
  if (BaglantiYedekDosya <> '') and FileExists(BaglantiYedekDosya) then
  begin
    if CopyFile(BaglantiYedekDosya, AddBackslash(AppDir) + 'baglanti_ayari.json', False) then
      Log('baglanti_ayari geri yazildi')
    else
      Log('baglanti_ayari geri yazilamadi');
  end;
end;

function ProgramDosyalariniGeriYukle(AppDir, Yedek: String): Boolean;
begin
  Result := False;
  if (Yedek = '') or not DirExists(Yedek) then
    exit;
  Result := KlasorKopyala(Yedek, AppDir);
  if Result then
    Log('Program geri yuklendi: ' + Yedek)
  else
    Log('Program geri yuklenemedi: ' + Yedek);
end;

function MasaustuKisayoluYazilsin(): Boolean;
begin
  Result := (not IzoleDeneme()) and (WizardIsTaskSelected('desktopicon') or
    FileExists(ExpandConstant('{autodesktop}\{#AppName}.lnk')) or
    FileExists(ExpandConstant('{userdesktop}\{#AppName}.lnk')) or
    GuncellemeModu);
end;

procedure KisayolYaz(Yol, Exe, Calisma: String);
var
  Shell, Lnk: Variant;
begin
  try
    Shell := CreateOleObject('WScript.Shell');
    Lnk := Shell.CreateShortcut(Yol);
    { Ayni EXE'yi acan kisayolun firma/terminal parametreleri korunur }
    if CompareText(ExtractFileName(String(Lnk.TargetPath)), '{#AppExe}') <> 0 then
      Lnk.Arguments := '';
    Lnk.TargetPath := Exe;
    Lnk.WorkingDirectory := Calisma;
    Lnk.IconLocation := Exe + ',0';
    Lnk.Description := '{#AppName} {#AppVersion}';
    Lnk.Save;
    Log('Kisayol guncellendi: ' + Yol);
  except
    Log('Kisayol yazilamadi: ' + Yol + ' — ' + GetExceptionMessage);
  end;
end;

function KisayolHedefiYanlisMi(Hedef: String; AppDir: String): Boolean;
var
  U: String;
begin
  Result := False;
  U := UpperCase(Hedef);
  if U = '' then
    exit;
  if Pos('CINMUHASEBE.EXE', U) = 0 then
    exit;
  { Zaten dogru kalici kurulum }
  if CompareText(RemoveBackslashUnlessRoot(ExtractFilePath(Hedef)), AppDir) = 0 then
    exit;
  { USB / derleme / test / eski Programs kopyalari → kaliciya cek }
  if (Pos('\CINMUHASEBEDERLEME\', U) > 0) or
     (Pos('\_GUNCELLE_TEST\', U) > 0) or
     (Pos('\SURUMLER\', U) > 0) or
     (Pos('\CINMUHASEBEKURULUM\', U) > 0) or
     (Pos('\DNM_D2\', U) > 0) or
     (Pos('\PROGRAMS\CIN MUHASEBE', U) > 0) or
     (Pos('\CINMUHASEBE\', U) > 0) then
    Result := True;
end;

procedure MasaustuKlasorKisayollariniTara(Klasor, Exe, Calisma, AppDir: String);
var
  Bul: TFindRec;
  Yol, Hedef: String;
  Shell, Lnk: Variant;
begin
  if (Klasor = '') or not DirExists(Klasor) then
    exit;
  if FindFirst(AddBackslash(Klasor) + '*.lnk', Bul) then
  try
    repeat
      if (Bul.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
      begin
        Yol := AddBackslash(Klasor) + Bul.Name;
        try
          Shell := CreateOleObject('WScript.Shell');
          Lnk := Shell.CreateShortcut(Yol);
          Hedef := String(Lnk.TargetPath);
        except
          Hedef := '';
        end;
        if KisayolHedefiYanlisMi(Hedef, AppDir) then
          KisayolYaz(Yol, Exe, Calisma);
      end;
    until not FindNext(Bul);
  finally
    FindClose(Bul);
  end;
end;

procedure MasaustuKisayollariniGuncelle();
var
  Exe, Calisma, Ad, Yol, AppDir: String;
  MevcutHedef: Boolean;
begin
  if IzoleDeneme() then
    exit;
  Exe := ExpandConstant('{app}\{#AppExe}');
  Calisma := ExpandConstant('{app}');
  AppDir := RemoveBackslashUnlessRoot(Calisma);
  MevcutHedef := (MevcutKurulumDir <> '') and
    (CompareText(AppDir, RemoveBackslashUnlessRoot(MevcutKurulumDir)) = 0);
  Ad := '{#AppName}.lnk';
  { Mevcut DNM/kurulum guncelleniyorsa veya yeni kurulumda masaustu gorevi secildiyse }
  Yol := ExpandConstant('{autodesktop}\') + Ad;
  if WizardIsTaskSelected('desktopicon') or (MevcutHedef and FileExists(Yol)) or
     ((not GuncellemeModu) and FileExists(Yol)) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{userdesktop}\') + Ad;
  if (Yol <> ExpandConstant('{autodesktop}\') + Ad) and
     (WizardIsTaskSelected('desktopicon') or (MevcutHedef and FileExists(Yol)) or
      ((not GuncellemeModu) and FileExists(Yol))) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{commondesktop}\') + Ad;
  if FileExists(Yol) and (MevcutHedef or (not GuncellemeModu) or WizardIsTaskSelected('desktopicon')) then
    KisayolYaz(Yol, Exe, Calisma);
  { DNM kisayollari — yalniz gercek DNM klasoru guncellenirken }
  if not MevcutHedef then
    exit;
  Yol := ExpandConstant('{autodesktop}\CİN MUHASEBE — DNM D2 — TERMINAL.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{autodesktop}\CİN MUHASEBE — DNM D2 — ANA.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{userdesktop}\CİN MUHASEBE — DNM D2 — TERMINAL.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{userdesktop}\CİN MUHASEBE — DNM D2 — ANA.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{commondesktop}\CİN MUHASEBE — DNM D2 — TERMINAL.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  Yol := ExpandConstant('{commondesktop}\CİN MUHASEBE — DNM D2 — ANA.lnk');
  if FileExists(Yol) then
    KisayolYaz(Yol, Exe, Calisma);
  { Uc masaustunde CinMuhasebe.exe hedefleyen eski/USB/derleme kisayollarini tara }
  MasaustuKlasorKisayollariniTara(ExpandConstant('{autodesktop}'), Exe, Calisma, AppDir);
  MasaustuKlasorKisayollariniTara(ExpandConstant('{userdesktop}'), Exe, Calisma, AppDir);
  MasaustuKlasorKisayollariniTara(ExpandConstant('{commondesktop}'), Exe, Calisma, AppDir);
end;

{ /DIR= komut satirinda verildiyse sihirbaz bunu ezmesin (klon/test veya ozel hedef). }
function SetupDirParamVerildi(): Boolean;
var
  I: Integer;
  S: String;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    S := ParamStr(I);
    if (CompareText(Copy(S, 1, 5), '/DIR=') = 0) or (CompareText(S, '/DIR') = 0) then
    begin
      Result := True;
      exit;
    end;
  end;
end;

function PowerShellYolu(): String;
begin
  Result := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
end;

function YardimciParam(const Islem, AppDir: String): String;
begin
  Result := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
    ExpandConstant('{tmp}\kurulum_yardimci.ps1') + '" -Islem ' + Islem +
    ' -AppDir "' + RemoveBackslashUnlessRoot(AppDir) + '"';
  if IzoleDeneme() then
    Result := Result + ' -Izole';
end;

{ Mevcut mobil servis veya baglanti ayarindaki sunucu adresinden rol }
function RolTespit(const AppDir: String): String;
var
  Kod: Integer;
begin
  Result := '';
  ExtractTemporaryFile('kurulum_yardimci.ps1');
  if not Exec(PowerShellYolu(), YardimciParam('Rol', AppDir), '', SW_HIDE, ewWaitUntilTerminated, Kod) then
    Kod := -1;
  if Kod = 10 then
    Result := 'ana'
  else if Kod = 11 then
    Result := 't2';
  Log('Rol tespiti: ' + Result + ' kod=' + IntToStr(Kod));
end;

procedure InitializeWizard();
var
  Paket, Ozet: String;
begin
  MobilSonuc := 'uygulanmadi';
  GuncellemeModu := False;
  MevcutKurulumDir := '';
  MevcutKurulumKaynak := '';
  ProgramYedekDir := '';
  BaglantiYedekDosya := '';

  if MevcutKurulumTespit(MevcutKurulumDir, MevcutKurulumKaynak) then
  begin
    GuncellemeModu := True;
    if not SetupDirParamVerildi() then
      WizardForm.DirEdit.Text := MevcutKurulumDir;
    Log('Mevcut kurulum: ' + MevcutKurulumDir + ' (' + MevcutKurulumKaynak + ')');
  end;

  Ozet := 'Bu bilgisayarda mevcut kurulum bulunamadı. Yeni kurulum yapılacak.';
  if GuncellemeModu then
    Ozet := 'Mevcut kurulum bulundu:' + #13#10 + MevcutKurulumDir + #13#10 +
      '(' + MevcutKurulumKaynak + ')' + #13#10#13#10 +
      'Önerilen: program dosyalarını güncelleyin. Firma verileri, baglanti_ayari.json ' +
      've PostgreSQL bağlantısı korunur. Boş firma / yedekten yükleme adımı atlanır.';
  if GuncellemeModu and ('{#YedekZamani}' <> '') then
    Ozet := Ozet + #13#10#13#10 + 'Ortak veritabanının doğrulanmış yedeği: {#YedekZamani}';

  { InfoBefore'dan sonra, klasor seciminden once }
  GuncellemeSayfasi := CreateInputOptionPage(wpInfoBefore, 'Kurulum türü',
    'Güncelleme veya yeni kurulum', Ozet, True, False);
  if GuncellemeModu then
  begin
    GuncellemeSayfasi.Add('Mevcut kurulumu güncelle (önerilen) — veriler ve bağlantı korunur');
    GuncellemeSayfasi.Add('Yeni klasöre kur (mevcut kuruluma dokunma)');
    GuncellemeSayfasi.SelectedValueIndex := 0;
  end
  else
  begin
    GuncellemeSayfasi.Add('Yeni kurulum');
    GuncellemeSayfasi.SelectedValueIndex := 0;
  end;

  TespitRol := '';
  if GuncellemeModu then
    TespitRol := RolTespit(WizardForm.DirEdit.Text);
  if TespitRol = 'ana' then
    Ozet := 'Bu bilgisayar mevcut ayarlarından Ana Makine olarak tanındı.'
  else if TespitRol = 't2' then
    Ozet := 'Bu bilgisayar mevcut ayarlarından terminal (T2) olarak tanındı.'
  else
    Ozet := 'Bu bilgisayarın rolü otomatik belirlenemedi. Lütfen seçin.';
  MakineSayfasi := CreateInputOptionPage(GuncellemeSayfasi.ID, 'Bu bilgisayarın rolü',
    'Ana Makine veya T2', Ozet + #13#10#13#10 +
    'Her iki seçimde de bu bilgisayarın kendi bağlantı ve kullanıcı ayarları korunur.', True, False);
  MakineSayfasi.Add('Ana Makine — programı ve mevcut mobil servisi güncelle');
  MakineSayfasi.Add('T2 — yalnız programı güncelle');
  if CompareText(ExpandConstant('{param:ROL|}'), 'ana') = 0 then
    MakineSayfasi.SelectedValueIndex := 0
  else if (CompareText(ExpandConstant('{param:ROL|}'), 't2') = 0) or
          (CompareText(ExpandConstant('{param:ROL|}'), 'terminal') = 0) then
    MakineSayfasi.SelectedValueIndex := 1
  else if TespitRol = 'ana' then
    MakineSayfasi.SelectedValueIndex := 0
  else if TespitRol = 't2' then
    MakineSayfasi.SelectedValueIndex := 1;

  RolSayfasi := CreateInputOptionPage(MakineSayfasi.ID, 'Bu bilgisayarın rolü',
    'Ana makine veya terminal',
    'Yerinde güncellemede bu adım atlanır; mevcut baglanti_ayari.json ve firma veritabanı korunur.' + #13#10 +
    'Ana makine: bu kurulum PostgreSQL kurmaz, ikinci bir sunucu başlatmaz ve firma veritabanını sıfırlamaz.' + #13#10 +
    'Terminal: ana makinenin adresine bağlanır. Adres gerekir. Ana makine o anda kapalıysa kurulum yine tamamlanır; bağlantı ilk açılışta ayarlanır. Boş yerel veritabanına geçilmez.' + #13#10 +
    'Parola bu kurulumda sorulmaz, dosyaya veya günlüğe yazılmaz.',
    True, False);
  RolSayfasi.Add('Ana makine — mevcut PostgreSQL ve firma verisi kalır');
  RolSayfasi.Add('Terminal — ana makineye bağlan');
  RolSayfasi.SelectedValueIndex := 1;
  if CompareText(ExpandConstant('{param:ROL|}'), 'ana') = 0 then
    RolSayfasi.SelectedValueIndex := 0;
  if CompareText(ExpandConstant('{param:ROL|}'), 'terminal') = 0 then
    RolSayfasi.SelectedValueIndex := 1;

  SunucuSayfasi := CreateInputQueryPage(RolSayfasi.ID, 'Ana makine adresi',
    'Terminalin bağlanacağı sunucu',
    'Ana makinenin adı veya IP adresi zorunludur. 127.0.0.1 ve localhost terminal için kabul edilmez. Adres yazılır; ana makine o anda yanıt vermese de kurulum tamamlanır. Parola istenmez, ilk açılışta bağlantı ekranından girilir.');
  SunucuSayfasi.Add('Ana makine adı veya IP:', False);
  SunucuSayfasi.Add('Kapı (port):', False);
  SunucuSayfasi.Values[0] := ExpandConstant('{param:SUNUCU|}');
  SunucuSayfasi.Values[1] := ExpandConstant('{param:PORT|5432}');

  Paket := ExpandConstant('{param:VERIPAKETI|}');
  VeriSayfasi := CreateInputOptionPage(SunucuSayfasi.ID, 'Firma verisi',
    'Program ilk açılışta hangi veriyle başlasın?',
    'Bu bilgisayarda Cin Muhasebe verisi bulunamadı. Birini seçin:', True, False);
  VeriSayfasi.Add('Boş firma ile başla (firma adı ve bilgileri programda girilir)');
  VeriSayfasi.Add('Veri paketinden (yedekten) yükle - "Veri Paketi Oluştur" ile alınmış .zip dosyası');
  if Paket <> '' then
    VeriSayfasi.SelectedValueIndex := 1
  else
    VeriSayfasi.SelectedValueIndex := 0;
  PaketSayfasi := CreateInputFilePage(VeriSayfasi.ID, 'Veri paketi', 'Yüklenecek veri paketini seçin',
    'Paket doğrulanır (MANIFEST / SHA256) ve yalnız boş veri klasörüne yüklenir.');
  PaketSayfasi.Add('Veri paketi (.zip):', 'Cin Muhasebe veri paketi (*.zip)|*.zip', '.zip');
  PaketSayfasi.Values[0] := Paket;
end;

function GuncelleSecildi(): Boolean;
begin
  Result := GuncellemeModu and (GuncellemeSayfasi.SelectedValueIndex = 0);
end;

function TerminalSecildi(): Boolean;
begin
  Result := (not GuncelleSecildi()) and (RolSayfasi.SelectedValueIndex = 1);
end;

function SunucuAdiGecerli(const S: String): Boolean;
var
  I: Integer;
  C: Char;
begin
  Result := (Length(S) >= 1) and (Length(S) <= 253);
  if not Result then
    exit;
  for I := 1 to Length(S) do
  begin
    C := S[I];
    if not (((C >= 'A') and (C <= 'Z')) or ((C >= 'a') and (C <= 'z')) or
            ((C >= '0') and (C <= '9')) or (C = '.') or (C = '-') or (C = '_')) then
    begin
      Result := False;
      exit;
    end;
  end;
end;

function TerminalSunucusuYerel(const S: String): Boolean;
begin
  Result := (CompareText(S, 'localhost') = 0) or (CompareText(S, '127.0.0.1') = 0) or
    (CompareText(S, '::1') = 0) or (CompareText(S, '0.0.0.0') = 0);
end;

function TcpPortAcik(const Host: String; Port: Integer): Boolean;
var
  Cmd: String;
  Kod: Integer;
begin
  Result := False;
  Cmd := '-NoProfile -NonInteractive -Command "try { $c = New-Object System.Net.Sockets.TcpClient; $iar = $c.BeginConnect(''' +
    Host + ''',' + IntToStr(Port) + ',$null,$null); if (-not $iar.AsyncWaitHandle.WaitOne(5000,$false)) { exit 2 }; $c.EndConnect($iar); $c.Close(); exit 0 } catch { exit 1 }"';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Cmd, '', SW_HIDE,
      ewWaitUntilTerminated, Kod) then
    Kod := -1;
  Log('Terminal baglanti denetimi kod=' + IntToStr(Kod));
  Result := Kod = 0;
end;

function TerminalBaglantisiTamam(var Mesaj: String): Boolean;
var
  Host: String;
  Port: Integer;
begin
  Mesaj := '';
  Result := True;
  if not TerminalSecildi() then
    exit;
  Host := Trim(SunucuSayfasi.Values[0]);
  Port := StrToIntDef(Trim(SunucuSayfasi.Values[1]), 0);
  if not SunucuAdiGecerli(Host) or TerminalSunucusuYerel(Host) then
  begin
    Mesaj := 'Terminal için ana makinenin adı veya IP adresi gerekli. localhost ve 127.0.0.1 kabul edilmez; boş yerel veritabanına geçilmez.';
    Result := False;
    exit;
  end;
  if (Port < 1) or (Port > 65535) then
  begin
    Mesaj := 'Kapı numarası 1 ile 65535 arasında olmalıdır.';
    Result := False;
    exit;
  end;
  if not TcpPortAcik(Host, Port) then
    Log('Terminal ana makineye su anda ulasilamadi; kurulum devam eder: ' + Host + ':' + IntToStr(Port));
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = GuncellemeSayfasi.ID then
    Result := False
  else if PageID = MakineSayfasi.ID then
    Result := not GuncelleSecildi()
  else if PageID = RolSayfasi.ID then
    Result := GuncelleSecildi()
  else if PageID = SunucuSayfasi.ID then
    Result := GuncelleSecildi() or (RolSayfasi.SelectedValueIndex <> 1)
  else if PageID = VeriSayfasi.ID then
    Result := GuncelleSecildi() or TerminalSecildi() or VeriVar(VeriKlasoru(''))
  else if PageID = PaketSayfasi.ID then
    Result := GuncelleSecildi() or TerminalSecildi() or VeriVar(VeriKlasoru('')) or (VeriSayfasi.SelectedValueIndex <> 1)
  else if PageID = wpSelectDir then
  begin
    { Guncellemede klasor sabit — kullanici "yeni klasore kur" demedikce atla }
    if GuncelleSecildi() then
    begin
      if not SetupDirParamVerildi() then
        WizardForm.DirEdit.Text := MevcutKurulumDir;
      Result := True;
    end;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Mesaj: String;
begin
  Result := True;
  if CurPageID = GuncellemeSayfasi.ID then
  begin
    if GuncelleSecildi() then
    begin
      if not SetupDirParamVerildi() then
        WizardForm.DirEdit.Text := MevcutKurulumDir;
    end
    else if GuncellemeModu and (GuncellemeSayfasi.SelectedValueIndex = 1) then
      WizardForm.DirEdit.Text := ExpandConstant('{localappdata}\Programs\Cin Muhasebe');
  end;
  if (CurPageID = MakineSayfasi.ID) and not WizardSilent then
  begin
    if MakineSayfasi.SelectedValueIndex < 0 then
    begin
      MsgBox('Ana Makine veya T2 seçin.', mbError, MB_OK);
      Result := False;
    end
    else if (MakineSayfasi.SelectedValueIndex = 0) and (TespitRol = 't2') then
    begin
      MsgBox('Bu bilgisayar başka bir bilgisayardaki veritabanına bağlanıyor. T2 seçin.', mbError, MB_OK);
      Result := False;
    end;
  end;
  if (CurPageID = PaketSayfasi.ID) and not FileExists(PaketSayfasi.Values[0]) then
  begin
    MsgBox('Veri paketi bulunamadı. Lütfen .zip dosyasını seçin.', mbError, MB_OK);
    Result := False;
  end;
  if (CurPageID = SunucuSayfasi.ID) or (CurPageID = RolSayfasi.ID) then
  begin
    if (CurPageID = SunucuSayfasi.ID) and not TerminalBaglantisiTamam(Mesaj) then
    begin
      MsgBox(Mesaj, mbError, MB_OK);
      Result := False;
    end
    else if (CurPageID = SunucuSayfasi.ID) and TerminalSecildi() and
            (not TcpPortAcik(Trim(SunucuSayfasi.Values[0]), StrToIntDef(Trim(SunucuSayfasi.Values[1]), 0))) then
      MsgBox('Ana makineye şu anda ulaşılamadı. Kurulum devam edecek.' + #13#10 +
        'Program ilk açılışta bağlantı ayarı ekranını gösterir. Boş veya test veritabanına geçilmez.',
        mbInformation, MB_OK);
  end;
end;

function DosyalariKopyala(Kaynak, Hedef: String): Boolean;
var
  B: TFindRec;
begin
  Result := True;
  if FindFirst(Kaynak + '\*.db*', B) then
  try
    repeat
      if (B.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
      begin
        if not ForceDirectories(Hedef) then
        begin
          Result := False;
          exit;
        end;
        if not CopyFile(Kaynak + '\' + B.Name, Hedef + '\' + B.Name, False) then
        begin
          Log('Yedeklenemedi: ' + Kaynak + '\' + B.Name);
          Result := False;
          exit;
        end;
      end;
    until not FindNext(B);
  finally
    FindClose(B);
  end;
end;

function GuncellemeYedegi(Veri: String; var Yol: String): Boolean;
begin
  Yol := Veri + '\yedekler\kurulum_oncesi_' + GetDateTimeString('yyyymmdd_hhnnss', '-', ':');
  Result := DosyalariKopyala(Veri, Yol) and DosyalariKopyala(Veri + '\companies', Yol + '\companies');
  if Result then
    Log('Guncelleme oncesi veri yedegi: ' + Yol);
end;

{ baglanti_ayari.json icinden duz metin degeri: "anahtar": "deger" }
function JsonMetni(const S, Anahtar: String): String;
var
  P: Integer;
  K: String;
begin
  Result := '';
  P := Pos('"' + Anahtar + '"', S);
  if P = 0 then
    exit;
  K := Copy(S, P + Length(Anahtar) + 2, Length(S));
  P := Pos(':', K);
  if P = 0 then
    exit;
  K := Trim(Copy(K, P + 1, Length(K)));
  if (K = '') or (K[1] <> '"') then
    exit;
  Delete(K, 1, 1);
  P := Pos('"', K);
  if P > 0 then
    Result := Copy(K, 1, P - 1);
end;

{ Bu bilgisayarda bugun programin kendi Yedek Al islemiyle alinmis, ayni firmaya ait yedek }
function BugunkuYerelYedek(const FirmaDb: String): Boolean;
var
  B: TFindRec;
  Kok: String;
  Icerik: AnsiString;
begin
  Result := False;
  if FirmaDb = '' then
    exit;
  Kok := ExpandConstant('{localappdata}\CinMuhasebe\yedekler\');
  if FindFirst(Kok + '*' + GetDateTimeString('yyyymmdd', '-', ':') + '*', B) then
  try
    repeat
      if LoadStringFromFile(Kok + B.Name + '\YEDEK_BILGI.json', Icerik) then
        if CompareText(JsonMetni(String(Icerik), 'firma_db'), FirmaDb) = 0 then
        begin
          Log('Bugunku yerel yedek bulundu: ' + B.Name);
          Result := True;
        end;
    until Result or not FindNext(B);
  finally
    FindClose(B);
  end;
end;

{ Ag kipinde guncellemeden once yedek denetimi. Bos sonuc: devam. Veritabanina baglanmaz. }
function YedekDenetimi(AppDir: String): String;
var
  Icerik: AnsiString;
  S, Firma, Sistem: String;
begin
  Result := '';
  if not LoadStringFromFile(AddBackslash(AppDir) + 'baglanti_ayari.json', Icerik) then
    exit;
  S := String(Icerik);
  if CompareText(JsonMetni(S, 'kipi'), 'yerel_ag_postgres') <> 0 then
    exit;
  Firma := JsonMetni(S, 'firma_db');
  Sistem := JsonMetni(S, 'sistem_db');
  if ('{#YedekOzeti}' <> '') and
     (CompareText(GetSHA256OfString(AnsiString(Lowercase(Firma + '|' + Sistem))), '{#YedekOzeti}') = 0) then
  begin
    Log('Yedek denetimi: ortak veritabani, dogrulanmis yedek {#YedekZamani}');
    exit;
  end;
  if BugunkuYerelYedek(Firma) then
    exit;
  Log('Yedek denetimi: bu veritabani icin dogrulanmis yedek bilinmiyor');
  if not WizardSilent then
    if MsgBox('Bu bilgisayarın bağlandığı veritabanı için doğrulanmış güncel yedek bulunamadı.' + #13#10#13#10 +
        'Programdaki Yedek Al işlemiyle bugün, bu veritabanının yedeğini aldınız mı?' + #13#10 +
        'Hayır derseniz hiçbir dosya değiştirilmez.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      Log('Yedek denetimi: kullanici yedek aldigini onayladi');
      exit;
    end;
  Result := 'Güncelleme yapılmadı: önce programdaki Yedek Al işlemiyle güncel yedek alın, sonra kurulumu yeniden çalıştırın.';
end;

function SurumSayisi(const S: String): Int64;
var
  K: String;
  P, I: Integer;
begin
  Result := 0;
  K := Trim(S);
  for I := 1 to 3 do
  begin
    P := Pos('.', K);
    if P = 0 then
      P := Length(K) + 1;
    Result := Result * 100000 + StrToIntDef(Copy(K, 1, P - 1), 0);
    K := Copy(K, P + 1, Length(K));
  end;
end;

function KuruluSurum(const AppDir: String): String;
var
  Satirlar: TArrayOfString;
  I: Integer;
  S: String;
begin
  Result := '';
  if not GetVersionNumbersString(AddBackslash(AppDir) + '{#AppExe}', Result) then
    Result := '';
  if LoadStringsFromFile(AddBackslash(AppDir) + 'KURULUM_SONUC.txt', Satirlar) then
    for I := 0 to GetArrayLength(Satirlar) - 1 do
    begin
      S := Trim(Satirlar[I]);
      if Copy(S, 1, 6) = 'surum=' then
      begin
        S := Copy(S, 7, Length(S));
        if SurumSayisi(S) > SurumSayisi(Result) then
          Result := S;
      end;
    end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Veri, Yol, AppDir, Mesaj, Kurulu: String;
begin
  Result := '';
  if GuncelleSecildi() and (MakineSayfasi.SelectedValueIndex < 0) then
  begin
    Result := 'Makine rolü belirlenemedi. Kurulumu açıp Ana Makine veya T2 seçin.';
    exit;
  end;
  if GuncelleSecildi() and (MakineSayfasi.SelectedValueIndex = 0) and (TespitRol = 't2') then
  begin
    Result := 'Bu bilgisayar başka bir bilgisayardaki veritabanına bağlanıyor; Ana Makine olarak güncellenemez.';
    exit;
  end;
  if not TerminalBaglantisiTamam(Mesaj) then
  begin
    Result := Mesaj;
    exit;
  end;
  if not GuncelleSecildi() and (RolSayfasi.SelectedValueIndex = 0) then
    Log('Ana makine: PostgreSQL kurulumu yok, firma veritabani sifirlanmaz');
  { /DIR verildiyse ona uy; yoksa guncellemede tespit edilen mevcut klasor }
  AppDir := WizardDirValue;
  if GuncelleSecildi() and not SetupDirParamVerildi() then
    AppDir := MevcutKurulumDir;
  Log('PrepareToInstall hedef: ' + AppDir + ' (guncelleme=' + IntToStr(Ord(GuncelleSecildi())) + ')');

  while ProgramHedefteAcik(AppDir) do
  begin
    if WizardSilent or (MsgBox('Güncellenecek kurulum klasöründeki Cin Muhasebe şu anda açık.' + #13#10 +
        AppDir + #13#10#13#10 +
        'Kayıtlarınızı tamamlayıp programı normal şekilde kapatın, sonra "Yeniden Dene"ye basın.' + #13#10 +
        'Program açıkken dosyalar değiştirilmez (zorla kapatılmaz).', mbError, MB_RETRYCANCEL) = IDCANCEL) then
    begin
      Result := 'Cin Muhasebe açık olduğu için kurulum yapılmadı. Programı kapatıp kurulumu yeniden çalıştırın.';
      exit;
    end;
  end;

  if ExeKlasoruMu(AppDir) then
  begin
    Kurulu := KuruluSurum(AppDir);
    Log('Kurulu surum: ' + Kurulu);
    if SurumSayisi(Kurulu) > SurumSayisi('{#AppVersion}') then
    begin
      Result := 'Bu bilgisayarda daha yeni bir sürüm (' + Kurulu + ') kurulu. {#AppVersion} sürümüne düşürülmedi.';
      exit;
    end;
    Result := YedekDenetimi(AppDir);
    if Result <> '' then
      exit;
    if not BaglantiyiKenaraAl(AppDir) then
    begin
      Result := 'baglanti_ayari.json korunamadı. Kurulum durduruldu.';
      exit;
    end;
    if not ProgramDosyalariniYedekle(AppDir, ProgramYedekDir) then
    begin
      Result := 'Mevcut program dosyaları yedeklenemedi (' + AppDir + '). Kurulum durduruldu.';
      exit;
    end;
  end;

  Veri := VeriKlasoru('');
  VeriVardi := VeriVar(Veri);
  if VeriVardi and not GuncelleSecildi() then
  begin
    if not GuncellemeYedegi(Veri, Yol) then
      Result := 'Mevcut veriler yedeklenemedi (' + Veri + '). Güvenlik için kurulum durduruldu; ' +
        'diskte yer olduğunu ve verinin başka bir program tarafından kullanılmadığını denetleyin.';
  end;
end;

procedure KonumDosyasiYaz();
var
  Klasor: String;
  Satirlar: TArrayOfString;
begin
  Klasor := ExpandConstant('{param:VERIKLASORU|}');
  if Klasor = '' then
    exit;
  SetArrayLength(Satirlar, 2);
  Satirlar[0] := '# Cin Muhasebe veri klasoru (kurulumda /VERIKLASORU ile verildi)';
  Satirlar[1] := Klasor;
  if not SaveStringsToUTF8File(ExpandConstant('{app}\veri_konumu.txt'), Satirlar, False) then
    Log('veri_konumu.txt yazilamadi');
end;

procedure VeriPaketiYukle();
var
  Paket, Veri, Parametre, Durum: String;
  Kod: Integer;
begin
  if GuncelleSecildi() then
    exit;
  if VeriVardi or (VeriSayfasi.SelectedValueIndex <> 1) then
    exit;
  Paket := PaketSayfasi.Values[0];
  Veri := VeriKlasoru('');
  Parametre := '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
    ExpandConstant('{app}\scripts\ilk_kurulum_veri_yukle.ps1') + '" -Paket "' + Paket +
    '" -HedefKlasor "' + Veri + '" -Sessiz';
  WizardForm.StatusLabel.Caption := 'Veri paketi doğrulanıyor ve yükleniyor...';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Parametre, '', SW_HIDE,
      ewWaitUntilTerminated, Kod) then
    Kod := -1;
  Durum := 'Veri paketi: ' + Paket + #13#10 + 'Hedef: ' + Veri + #13#10 + 'Sonuc kodu: ' + IntToStr(Kod);
  SaveStringToFile(ExpandConstant('{app}\kurulum_veri_yukleme.txt'), Durum + #13#10, False);
  Log(Durum);
  if Kod <> 0 then
  begin
    VeriYuklemeBasarisiz := True;
    SuppressibleMsgBox('Veri paketi yüklenemedi (kod ' + IntToStr(Kod) + ').' + #13#10#13#10 +
      'Ayrıntı: %TEMP% klasöründeki CinMuhasebe_VeriYukle_*.log dosyası.' + #13#10 +
      'Program kuruldu; mevcut veri değiştirilmedi. Programı açmadan önce Başlat menüsündeki ' +
      '"Veri Paketinden Yükle (ilk kurulum)" ile tekrar deneyin.', mbError, MB_OK, IDOK);
  end;
end;

procedure RolBaglantisiYaz();
var
  Yol, Host, Rol: String;
  Port: Integer;
  Satirlar: TArrayOfString;
begin
  if GuncelleSecildi() then
    exit;
  Yol := ExpandConstant('{app}\baglanti_ayari.json');
  if FileExists(Yol) then
  begin
    Log('Mevcut baglanti_ayari.json korunuyor');
    exit;
  end;
  if TerminalSecildi() then
  begin
    Host := Trim(SunucuSayfasi.Values[0]);
    Port := StrToIntDef(Trim(SunucuSayfasi.Values[1]), 5432);
    Rol := 'terminal';
  end
  else
  begin
    Host := '127.0.0.1';
    Port := 5432;
    Rol := 'ana';
  end;
  SetArrayLength(Satirlar, 14);
  Satirlar[0] := '{';
  Satirlar[1] := '  "kipi": "yerel_ag_postgres",';
  Satirlar[2] := '  "schema_surum": 1,';
  Satirlar[3] := '  "postgres": {';
  Satirlar[4] := '    "host": "' + Host + '",';
  Satirlar[5] := '    "port": ' + IntToStr(Port) + ',';
  Satirlar[6] := '    "sistem_db": "cin_sistem",';
  Satirlar[7] := '    "kullanici": "cin_app",';
  Satirlar[8] := '    "sslmode": "prefer",';
  Satirlar[9] := '    "ortam": "GERCEK",';
  Satirlar[10] := '    "firma_db": null,';
  Satirlar[11] := '    "terminal_kimligi": null';
  Satirlar[12] := '  }';
  Satirlar[13] := '}';
  if SaveStringsToUTF8File(Yol, Satirlar, False) then
    Log('Yeni baglanti dosyasi yazildi rol=' + Rol)
  else
    Log('baglanti dosyasi yazilamadi rol=' + Rol);
end;

procedure KurulumSonrasiDogrula();
var
  ExeYol, Durum: String;
  Satirlar: TArrayOfString;
begin
  ExeYol := ExpandConstant('{app}\{#AppExe}');
  Durum := '';
  if FileExists(ExeYol) then
    Durum := GetSHA256OfFile(ExeYol);
  if IzoleDeneme() and (ExpandConstant('{param:HATA|0}') = '1') then
    Durum := 'deneme';
  if (Durum = '') or (('{#ExeOzeti}' <> '') and (CompareText(Durum, '{#ExeOzeti}') <> 0)) then
  begin
    Log('Kurulum sonrasi EXE dogrulanamadi — geri yukleme deneniyor');
    VeriYuklemeBasarisiz := True;
    if (ProgramYedekDir <> '') and ProgramDosyalariniGeriYukle(ExpandConstant('{app}'), ProgramYedekDir) then
    begin
      BaglantiyiGeriYaz(ExpandConstant('{app}'));
      SuppressibleMsgBox('Program dosyaları doğrulanamadı; önceki program dosyaları geri yüklendi.' + #13#10 +
        'Veritabanı değiştirilmedi. Yedek: ' + ProgramYedekDir, mbError, MB_OK, IDOK);
    end
    else
      SuppressibleMsgBox('Program dosyaları doğrulanamadı. Kurulumu yeniden çalıştırın.' + #13#10 +
        'Veritabanı değiştirilmedi. ' + ProgramYedekDir, mbError, MB_OK, IDOK);
    exit;
  end;
  BaglantiyiGeriYaz(ExpandConstant('{app}'));
  RolBaglantisiYaz();
  SetArrayLength(Satirlar, 8);
  Satirlar[0] := 'surum={#AppVersion}';
  Satirlar[1] := 'exe=' + ExeYol;
  Satirlar[2] := 'guncelleme=' + IntToStr(Ord(GuncelleSecildi()));
  Satirlar[3] := 'kaynak=' + MevcutKurulumKaynak;
  if GuncelleSecildi() then
  begin
    if MakineSayfasi.SelectedValueIndex = 0 then
      Satirlar[4] := 'rol=ana'
    else
      Satirlar[4] := 'rol=t2';
  end
  else if TerminalSecildi() then
    Satirlar[4] := 'rol=terminal'
  else
    Satirlar[4] := 'rol=ana';
  Satirlar[5] := 'zaman=' + GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':');
  Satirlar[6] := 'exe_sha256=' + Durum;
  Satirlar[7] := 'program_yedegi=' + ProgramYedekDir;
  SaveStringsToUTF8File(ExpandConstant('{app}\KURULUM_SONUC.txt'), Satirlar, False);
  Durum := 'Kurulum OK surum={#AppVersion} app=' + ExpandConstant('{app}');
  Log(Durum);
end;

procedure MobilGuncelle();
var
  Kod: Integer;
  Param, SonucDosya, Metin: String;
  Icerik: AnsiString;
  Satirlar: TArrayOfString;
begin
  if ('{#MobilDir}' = '') or VeriYuklemeBasarisiz or not GuncelleSecildi() or
     (MakineSayfasi.SelectedValueIndex <> 0) then
    exit;
  WizardForm.StatusLabel.Caption := 'Mobil servis güncelleniyor, birkaç dakika sürebilir...';
  ExtractTemporaryFile('kurulum_yardimci.ps1');
  ExtractTemporaryFile('guncelle.ps1');
  ExtractTemporaryFile('mobil_paket.zip');
  SonucDosya := ExpandConstant('{tmp}\mobil_sonuc.txt');
  Param := YardimciParam('Mobil', ExpandConstant('{app}')) +
    ' -Paket "' + ExpandConstant('{tmp}\mobil_paket.zip') + '" -SHA256 {#MobilOzeti} -Sonuc "' + SonucDosya + '"';
  if IzoleDeneme() then
  begin
    if not Exec(PowerShellYolu(), Param, '', SW_HIDE, ewWaitUntilTerminated, Kod) then
      Kod := -1;
  end
  else if not ShellExec('runas', PowerShellYolu(), Param, '', SW_HIDE, ewWaitUntilTerminated, Kod) then
    Kod := -1;
  Metin := '';
  if LoadStringFromFile(SonucDosya, Icerik) then
    Metin := Trim(Utf8Decode(Icerik));
  if (Length(Metin) > 0) and (Ord(Metin[1]) = $FEFF) then
    Delete(Metin, 1, 1);
  if Kod = 20 then
    MobilSonuc := 'guncel'
  else if Kod = 21 then
    MobilSonuc := 'servis_yok'
  else
  begin
    MobilSonuc := 'hata';
    if Metin = '' then
      Metin := 'Windows yönetici izni verilmedi veya mobil güncelleme başlatılamadı.';
  end;
  Log('Mobil sonuc=' + MobilSonuc + ' ' + Metin);
  SetArrayLength(Satirlar, 2);
  Satirlar[0] := 'mobil=' + MobilSonuc;
  Satirlar[1] := 'mobil_ayrinti=' + Metin;
  SaveStringsToUTF8File(ExpandConstant('{app}\KURULUM_SONUC.txt'), Satirlar, True);
  if MobilSonuc = 'hata' then
    SuppressibleMsgBox('Masaüstü programı {#AppVersion} sürümüne güncellendi, ancak mobil servis güncellenemedi.' + #13#10#13#10 + Metin + #13#10#13#10 +
      'Önceki mobil servis korunur. Kurulumu yeniden çalıştırarak tekrar deneyebilirsiniz.', mbError, MB_OK, IDOK)
  else if MobilSonuc = 'servis_yok' then
    SuppressibleMsgBox('Masaüstü programı güncellendi.' + #13#10 + Metin, mbInformation, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    KurulumBasladi := True;
  if CurStep = ssPostInstall then
  begin
    KonumDosyasiYaz;
    VeriPaketiYukle;
    KurulumSonrasiDogrula;
    KurulumBitti := True;
    if not VeriYuklemeBasarisiz then
    begin
      MasaustuKisayollariniGuncelle;
      MobilGuncelle;
    end;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID <> wpFinished then
    exit;
  if VeriYuklemeBasarisiz and (ProgramYedekDir <> '') then
  begin
    WizardForm.FinishedHeadingLabel.Caption := 'Güncelleme tamamlanamadı';
    WizardForm.FinishedLabel.Caption := 'Program dosyaları doğrulanamadı. Kurulumu yeniden çalıştırın.';
  end
  else if MobilSonuc = 'hata' then
  begin
    WizardForm.FinishedHeadingLabel.Caption := 'Program güncellendi, mobil servis güncellenemedi';
    WizardForm.FinishedLabel.Caption := 'Mobil servis için kurulumu yeniden çalıştırın. Ayrıntı: ' +
      ExpandConstant('{app}\KURULUM_SONUC.txt');
  end
  else if MobilSonuc = 'guncel' then
    WizardForm.FinishedLabel.Caption := 'Cin Muhasebe {#AppVersion} ve mobil servis güncellendi. ' +
      'Programı mevcut masaüstü kısayolundan açabilirsiniz.';
end;

function GetCustomSetupExitCode(): Integer;
begin
  Result := 0;
  if VeriYuklemeBasarisiz then
    Result := 30
  else if MobilSonuc = 'hata' then
    Result := 31;
end;

procedure DeinitializeSetup();
begin
  if KurulumBasladi and not KurulumBitti and (ProgramYedekDir <> '') then
  begin
    Log('Kurulum yarida kaldi — program dosyalari geri yukleniyor');
    ProgramDosyalariniGeriYukle(ExpandConstant('{app}'), ProgramYedekDir);
    BaglantiyiGeriYaz(ExpandConstant('{app}'));
  end;
end;

var
  KaldirmaVeriKlasoru: String;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  KaldirmaVeriKlasoru := KonumDosyasindan(ExpandConstant('{app}\veri_konumu.txt'));
  if KaldirmaVeriKlasoru = '' then
    KaldirmaVeriKlasoru := ExpandConstant('{localappdata}') + '\MuhasebeProgrami\data';
  while ProgramAcik do
  begin
    if UninstallSilent or (MsgBox('Cin Muhasebe şu anda açık. Programı normal şekilde kapatıp "Yeniden Dene"ye basın.',
        mbError, MB_RETRYCANCEL) = IDCANCEL) then
    begin
      Result := False;
      exit;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('Program kaldırıldı. Firma verileriniz silinmedi:' + #13#10 + KaldirmaVeriKlasoru,
      mbInformation, MB_OK);
end;
