# FırsatVakti günlük SEO ajanı — Windows Görev Zamanlayıcı her gün 07:00'de çalıştırır.
# Elle çalıştırma:  powershell -File seo_gunluk.ps1                  (araştırma + güvenli uygulama)
#                   powershell -File seo_gunluk.ps1 -SadeceArastir   (yalnız rapor, siteye dokunmaz)
param([switch]$SadeceArastir, [switch]$BakimOlcum)

$proje = "D:\firsatvakti_new\firsatvakti_new"
$rapor = Join-Path $proje "seo_raporlari"
New-Item -ItemType Directory -Force -Path $rapor | Out-Null
$gun = Get-Date -Format "yyyy-MM-dd"
$log = Join-Path $rapor "calisma_$gun.log"
$cikti = Join-Path $rapor ".cikti_$gun.tmp"
$hata = Join-Path $rapor ".hata_$gun.tmp"
Set-Location $proje

if ($BakimOlcum) {
    $istek = "firsatvakti-bakim skill'ini YALNIZ OLCUM modunda uygula: A bolumunde adaylari say ve koruma listesine gore ayir, B bolumunde fiyat okunamayan urunleri arastir. HICBIR URUN SILME, scraper kodunu DEGISTIRME, dagitim yapma. Sonucu seo_raporlari/bakim_olcum_$gun.md dosyasina kucuk parcalar halinde yaz (her biri en fazla ~50 satir). Isi kendin, on planda yap; arka plana atma, find / calistirma."
} elseif ($SadeceArastir) {
    $istek = "firsatvakti-seo-arastirma skill'ini uygula ve seo_raporlari/$gun.md raporunu yaz. Siteyi DEGISTIRME, dagitim yapma."
} else {
    $istek = "Bugunku ($gun) FirsatVakti SEO calismasini yap: once arastirma raporunu yaz, sonra yalnizca GUVENLI maddeleri uygula, ICERIK maddelerini taslak yap, KARAR maddelerine dokunma. ONEMLI (baglanti kopmasi onlemi): raporu TEK buyuk yazma islemiyle yazma; once basligi olusturup her bolumu ayri kucuk islemle (en fazla ~60 satir) ekle, boylece baglanti koparsa o ana kadarki rapor kalir. ONEMLI: Butun isi bu oturumda KENDIN, on planda, adim adim yap; calismayi arka plana atma, baska bir surecin (ornegin gorev zamanlayici) bitmesini BEKLEME, tum dosya sistemini tarama (find /). En son firsatvakti-bakim skill'ini uygula (stok biten/gereksiz urun temizligi ve fiyatsiz urunler icin seciciler). Not: seo_raporlari/calisma_*.log icindeki stderr uyarilari (ornegin 'Ignoring permissions') hata degildir."
}

"[$(Get-Date -Format 's')] basladi (sadeceArastir=$SadeceArastir)" | Out-File $log -Append -Encoding utf8
$claude = Join-Path $env:APPDATA "npm\claude.cmd"
$arg = @(
    "-p", "`"$istek`"",
    "--agent", "firsatvakti-seo",
    "--allowedTools", "`"Bash Read Write Edit Glob Grep Agent WebSearch`"",
    "--permission-mode", "acceptEdits"
) -join " "
# Arka plan gorevleri 600 sn'de kesiliyordu (rapor yazilamadan bitiyordu); sinirsiz bekle.
$env:CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS = "0"

# Rapor dosyasi uretilmediyse (API baglanti kopmasi / kesilme) en fazla 2 kez daha dene.
$raporDosya = if ($BakimOlcum) { Join-Path $rapor "bakim_olcum_$gun.md" } else { Join-Path $rapor "$gun.md" }
$deneme = 0
do {
    $deneme++
    if ($deneme -gt 1) { "[$(Get-Date -Format 's')] yeniden deneme $deneme (rapor yok)" | Out-File $log -Append -Encoding utf8 }
    $p = Start-Process -FilePath $claude -ArgumentList $arg -WorkingDirectory $proje -NoNewWindow -PassThru `
        -RedirectStandardOutput $cikti -RedirectStandardError $hata
    # En fazla 75 dakika bekle; asilirsa surec agacini oldur (4 Aralik'ta bir deneme bos yere saatlerce askida kaldi).
    if (-not $p.WaitForExit(75 * 60 * 1000)) {
        "[$(Get-Date -Format 's')] ZAMAN ASIMI: 75 dk doldu, surec sonlandiriliyor" | Out-File $log -Append -Encoding utf8
        & taskkill /PID $p.Id /T /F | Out-Null
    }
    Get-Content $cikti -ErrorAction SilentlyContinue | Out-File $log -Append -Encoding utf8
    if ((Test-Path $hata) -and (Get-Item $hata).Length -gt 0) {
        "--- stderr ---" | Out-File $log -Append -Encoding utf8
        Get-Content $hata | Out-File $log -Append -Encoding utf8
    }
    Remove-Item $cikti, $hata -ErrorAction SilentlyContinue
    "[$(Get-Date -Format 's')] bitti (cikis kodu: $($p.ExitCode), rapor: $(Test-Path $raporDosya))" | Out-File $log -Append -Encoding utf8
} while (-not ((Test-Path $raporDosya) -and (Select-String -Path $raporDosya -Pattern ($(if ($BakimOlcum) {'Sonuc|zet'} else {'Uygulananlar'})) -Quiet)) -and $deneme -lt 3)
