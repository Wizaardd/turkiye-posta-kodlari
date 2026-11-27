# Türkiye Posta Kodları

Türkiye'deki tüm il, ilçe, mahalle ve sokakların posta kodlarını [PTT'nin posta kodu sorgulama sayfasından](https://www.ptt.gov.tr/posta-kodu) toplayan Python betiği. Veriyi il başına ayrı JSON dosyalarına kaydeder, istenirse tek bir CSV dosyasına aktarır.

Betik Playwright ile gerçek bir tarayıcı açar ve istekleri sayfanın kendi API'si üzerinden, aralarında bekleyerek gönderir. Kaldığı yerden devam edebilir: her ilçe bittiğinde o ilin dosyası diske yazılır, betik yeniden çalıştırıldığında tamamlanan il ve ilçeler atlanır.

## Özellikler

- 81 ilin tamamını ya da yalnızca seçilen illeri tarar
- Kesintiden sonra kaldığı yerden devam eder
- Her il ayrı dosyada tutulur; kayıt sırasında sadece o ilin dosyası yazılır
- Sokak kayıtları mahalle ve posta kodu bazında gruplanır, tekrar eden veri tutulmaz
- Sunucuyu yormamak için istekler, ilçeler ve iller arasında bekler
- Geçici hatalarda sayfayı yenileyip yeniden dener
- `429` gelirse sunucunun istediği süre kadar bekler; `401` veya `403` gelirse hemen durur
- Excel'de açılabilen CSV çıktısı üretir

## Kurulum

Python 3.10 veya üstü gerekir.

```bash
git clone https://github.com/Wizaardd/turkiye-posta-kodlari.git
cd turkiye-posta-kodlari

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
```

## Kullanım

```bash
# Tüm illeri tara
python ptt_posta_kodlari.py

# Sadece Ankara, Bursa ve İstanbul
python ptt_posta_kodlari.py --iller 6,16,34

# Tarayıcı penceresi açmadan çalıştır
python ptt_posta_kodlari.py --headless

# Toplanan veriyi CSV'ye aktar (tarama yapmaz)
python ptt_posta_kodlari.py --csv
python ptt_posta_kodlari.py --csv cikti.csv

# Sadece istatistikleri göster
python ptt_posta_kodlari.py --istatistik
```

İşlemi istediğiniz an `Ctrl+C` ile durdurabilirsiniz; tekrar çalıştırdığınızda devam eder.

| Parametre | Açıklama |
|---|---|
| `--iller 6,34` | Taranacak il plaka kodları. Verilmezse tüm iller taranır |
| `--headless` | Tarayıcı penceresini açmadan çalıştırır |
| `--cikti KLASOR` | İl dosyalarının yazılacağı klasör (varsayılan: `veri/`) |
| `--csv [DOSYA]` | Veriyi CSV'ye aktarır (varsayılan: `posta_kodlari.csv`) |
| `--istatistik` | Sadece istatistikleri gösterir |

Bekleme süreleri ve deneme sayıları `ptt_posta_kodlari.py` dosyasının başındaki `AYARLAR` bölümündedir. Varsayılan olarak her istekten önce 5 sn, ilçeler arasında 5 sn, iller arasında 15 sn beklenir. Bu süreleri düşürmeniz önerilmez; çok sık istek atmak erişiminizin engellenmesine yol açabilir.

## Çıktı formatı

### JSON

Her il `veri/` klasöründe ayrı bir dosyaya yazılır: `01_adana.json`, `06_ankara.json`, `34_istanbul.json` …

```json
{
  "il_kodu": "1",
  "il_adi": "ADANA",
  "tamamlandi": true,
  "ilceler": [
    {
      "ilce_kodu": "1104",
      "ilce_adi": "SEYHAN",
      "tamamlandi": true,
      "mahalleler": [
        {
          "mahalle_adi": "AKKAPI MAH.",
          "posta_kodu": "01040",
          "sokaklar": ["12001", "12002", "12003"]
        }
      ]
    }
  ]
}
```

- `posta_kodu` her zaman 5 haneli metindir (`"01040"`).
- Bazı mahallelerde birden fazla posta kodu bulunur. Bu durumda aynı mahalle, her posta kodu için ayrı bir kayıt olarak yer alır.
- `tamamlandi`: ilin ya da ilçenin tamamen çekilip çekilmediğini gösterir; devam etme özelliği bu alanı kullanır.

### CSV

`--csv` ile her sokak için bir satır üretilir. Dosya UTF-8 (BOM'lu) kaydedilir, böylece Excel Türkçe karakterleri doğru gösterir. Henüz tamamlanmamış ilçeler CSV'ye eklenmez.

```csv
il_kodu,il_adi,ilce_kodu,ilce_adi,mahalle_adi,posta_kodu,sokak_adi
1,ADANA,1104,SEYHAN,AKKAPI MAH.,01040,12001
```

Toplanan veri (`veri/` ve CSV dosyası) repoya eklenmemiştir (`.gitignore`). Veriyi kendiniz toplamanız gerekir.

## Yasal uyarı

Bu proje PTT ile bağlantılı değildir ve PTT tarafından desteklenmemektedir. Veriler PTT'nin herkese açık sorgulama sayfasından alınır; verinin doğruluğu ve güncelliği PTT'ye aittir. Betiği kullanırken sitenin kullanım koşullarına uymak ve sunucuya aşırı yük bindirmemek kullanıcının sorumluluğundadır. Proje eğitim ve kişisel kullanım amacıyla paylaşılmıştır.

## Lisans

[MIT](LICENSE)
