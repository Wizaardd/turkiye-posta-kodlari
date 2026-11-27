"""
PTT posta kodu toplayıcı.

https://www.ptt.gov.tr/posta-kodu sayfasındaki verileri il il çeker ve
her il için ayrı bir JSON dosyasına kaydeder. Kaldığı yerden devam eder.

Kullanım:
    python ptt_posta_kodlari.py                  # tüm iller
    python ptt_posta_kodlari.py --iller 6,34     # sadece Ankara ve İstanbul
    python ptt_posta_kodlari.py --csv            # toplanan veriyi CSV'ye aktar
    python ptt_posta_kodlari.py --istatistik     # sadece istatistik göster
"""

import argparse
import csv
import json
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


# ==========================================
# AYARLAR
# ==========================================

BASE_URL = "https://www.ptt.gov.tr"
PAGE_URL = f"{BASE_URL}/posta-kodu"

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "veri"
DEFAULT_CSV_FILE = SCRIPT_DIR / "posta_kodlari.csv"

# İstekler arasındaki bekleme süreleri (saniye)
REQUEST_DELAY = 5
DISTRICT_DELAY = 5
CITY_DELAY = 15

MAX_RETRY = 3
RETRY_DELAY = 30

# HTTP 429 geldiğinde sunucunun istediği bekleme bu süreyi
# aşıyorsa beklemek yerine işlem durdurulur (saniye)
MAX_RETRY_AFTER = 600

CSV_COLUMNS = [
    "il_kodu",
    "il_adi",
    "ilce_kodu",
    "ilce_adi",
    "mahalle_adi",
    "posta_kodu",
    "sokak_adi",
]

TR_TO_ASCII = str.maketrans("ÇĞİIÖŞÜçğıöşü", "CGIIOSUcgiosu")


# ==========================================
# LOGLAMA
# ==========================================

def log(message):
    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    print(f"[{now}] {message}", flush=True)


# ==========================================
# DOSYA İŞLEMLERİ
# ==========================================

def slugify(name):
    return name.translate(TR_TO_ASCII).lower().strip().replace(" ", "-")


def city_file(output_dir, city_code, city_name):
    return output_dir / f"{int(city_code):02d}_{slugify(city_name)}.json"


def write_json_atomic(path, data):
    """Önce geçici dosyaya yazar, sonra asıl dosyanın yerine koyar.

    Windows'ta dosya başka bir program tarafından kısa süreliğine
    kilitlenmişse (antivirüs, editör) birkaç kez yeniden dener.
    """
    temp_file = path.with_suffix(path.suffix + ".tmp")

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    for attempt in range(1, 6):
        try:
            os.replace(temp_file, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(1)


def load_json(path):
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def load_all_cities(output_dir):
    if not output_dir.exists():
        return []

    cities = [load_json(path) for path in output_dir.glob("*.json")]

    return sorted(cities, key=lambda city: int(city["il_kodu"]))


# ==========================================
# VERİ DÖNÜŞTÜRME
# ==========================================

def normalize_postcode(value):
    return str(value).strip().zfill(5)


def group_postcodes(records):
    """API'nin döndürdüğü sokak bazlı kayıtları mahalle bazında gruplar.

    Bir mahallede birden fazla posta kodu olabildiği için gruplama
    (mahalle, posta kodu) ikilisine göre yapılır.
    """
    groups = {}

    for record in records:

        if record.get("posta_Kodu") is None:
            raise ValueError(f"Posta kodu boş geldi: {record}")

        neighbourhood = (record.get("mahalleAdi") or "").strip()
        postcode = normalize_postcode(record["posta_Kodu"])
        street = record.get("sokakAdi")

        key = (neighbourhood, postcode)

        if key not in groups:
            groups[key] = {
                "mahalle_adi": neighbourhood,
                "posta_kodu": postcode,
                "sokaklar": {},
            }

        if street is not None and str(street).strip():
            # dict, sırayı koruyarak tekrarları eler
            groups[key]["sokaklar"][str(street).strip()] = None

    result = []

    for group in groups.values():
        group["sokaklar"] = list(group["sokaklar"])
        result.append(group)

    return result


# ==========================================
# API İSTEKLERİ
# ==========================================

class AccessStoppedError(Exception):
    pass


class RateLimitedError(Exception):
    def __init__(self, message, wait_seconds):
        super().__init__(message)
        self.wait_seconds = wait_seconds


FETCH_SCRIPT = """
    async (payload) => {

        const response = await fetch(
            "/api/posta-kodu",
            {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Accept": "*/*",
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(payload),
                signal: AbortSignal.timeout(60000)
            }
        );

        return {
            status: response.status,
            success: response.ok,
            retryAfter: response.headers.get("Retry-After"),
            data: await response.text()
        };
    }
"""


def parse_retry_after(value):
    """Retry-After başlığını saniyeye çevirir. Anlaşılamazsa None döner."""
    if not value:
        return None

    value = value.strip()

    if value.isdigit():
        return int(value)

    try:
        retry_at = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None

    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)

    return max(0, int((retry_at - datetime.now(timezone.utc)).total_seconds()))


def open_page(page):
    page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60000)


def refresh_page(page):
    """Uzun çalışmalarda oturum düşebileceği için sayfayı yeniden açar."""
    try:
        log("Sayfa yenileniyor...")
        open_page(page)
    except Exception as ex:
        log(f"Sayfa yenilenemedi: {ex}")


def single_request(page, payload):
    response = page.evaluate(FETCH_SCRIPT, payload)

    status = response["status"]

    if status in (401, 403):
        raise AccessStoppedError(
            f"HTTP {status} - Erişim engellendi. İşlem durduruldu."
        )

    if status == 429:
        raise RateLimitedError(
            f"HTTP 429 - İstek limiti aşıldı. "
            f"Retry-After: {response['retryAfter']}",
            parse_retry_after(response["retryAfter"]),
        )

    if status >= 500:
        raise RuntimeError(f"Sunucu hatası: HTTP {status}")

    if not response["success"]:
        raise AccessStoppedError(
            f"HTTP {status}: {response['data'][:300]}"
        )

    data = json.loads(response["data"])

    if not isinstance(data, list):
        raise ValueError(f"Beklenmeyen API yanıtı: {str(data)[:300]}")

    return data


def api_request(page, payload):

    for attempt in range(1, MAX_RETRY + 1):

        time.sleep(REQUEST_DELAY)

        try:
            return single_request(page, payload)

        except AccessStoppedError:
            raise

        except RateLimitedError as ex:

            wait = ex.wait_seconds

            if wait is None or wait > MAX_RETRY_AFTER or attempt >= MAX_RETRY:
                raise AccessStoppedError(f"{ex}. İşlem durduruldu.") from ex

            log(f"{ex}. {wait} saniye bekleniyor...")
            time.sleep(wait)

        except Exception as ex:

            log(f"İstek hatası ({attempt}/{MAX_RETRY}): {ex}")

            if attempt >= MAX_RETRY:
                raise

            log(f"{RETRY_DELAY} saniye bekleniyor...")
            time.sleep(RETRY_DELAY)
            refresh_page(page)

    raise AccessStoppedError("İstek limiti nedeniyle işlem durduruldu.")


# ==========================================
# İLLER / İLÇELER / POSTA KODLARI
# ==========================================

def get_cities(page, target_cities):

    page.wait_for_selector(
        "#il-select option[value='1']",
        state="attached",
        timeout=60000
    )

    cities = page.locator("#il-select option").evaluate_all("""
        options => options
            .filter(option => option.value !== "")
            .map(option => ({
                il_kodu: option.value,
                il_adi: option.textContent.trim()
            }))
            .filter(option => /^\\d+$/.test(option.il_kodu))
    """)

    log(f"Toplam {len(cities)} il bulundu.")

    if target_cities:
        cities = [
            city for city in cities
            if city["il_kodu"] in target_cities
        ]

    return sorted(cities, key=lambda city: int(city["il_kodu"]))


def get_districts(page, city_code):

    response = api_request(page, {
        "action": "ilceler",
        "il_kodu": str(city_code)
    })

    districts = [
        {
            "ilce_kodu": str(item["kod"]),
            "ilce_adi": item["ad"],
            "tamamlandi": False,
            "mahalleler": []
        }
        for item in response
        if int(item["kod"]) > 0
    ]

    if not districts:
        raise RuntimeError(f"{city_code} kodlu il için ilçe bulunamadı.")

    return districts


def get_postcodes(page, city_code, district_code):

    response = api_request(page, {
        "action": "postakodu",
        "il_kodu": str(city_code),
        "ilce_kodu": str(district_code)
    })

    for item in response:
        if "posta_Kodu" not in item:
            raise ValueError(f"Posta kodu alanı bulunamadı: {item}")

    return group_postcodes(response)


# ==========================================
# İSTATİSTİK
# ==========================================

def print_statistics(output_dir):

    data = load_all_cities(output_dir)

    districts = [
        district
        for city in data
        for district in city["ilceler"]
    ]

    groups = [
        group
        for district in districts
        for group in district["mahalleler"]
    ]

    print("\n" + "=" * 60)
    print("İŞLEM İSTATİSTİKLERİ")
    print("=" * 60)
    print(f"Kayıtlı il           : {len(data)}")
    print(f"Tamamlanan il        : {sum(1 for c in data if c.get('tamamlandi'))}")
    print(f"Kayıtlı ilçe         : {len(districts)}")
    print(f"Tamamlanan ilçe      : {sum(1 for d in districts if d.get('tamamlandi'))}")
    print(f"Mahalle kaydı        : {len(groups)}")
    print(f"Sokak kaydı          : {sum(len(g['sokaklar']) for g in groups)}")
    print(f"Benzersiz posta kodu : {len({g['posta_kodu'] for g in groups})}")
    print(f"Veri klasörü         : {output_dir}")
    print("=" * 60)


# ==========================================
# CSV DIŞA AKTARMA
# ==========================================

def export_csv(output_dir, csv_path):
    """Tamamlanmış ilçeleri tek bir CSV dosyasına yazar (sokak başına bir satır)."""

    data = load_all_cities(output_dir)

    if not data:
        log(f"{output_dir} içinde veri bulunamadı.")
        return

    row_count = 0
    skipped = 0

    # utf-8-sig: Excel'in Türkçe karakterleri doğru göstermesi için
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as file:

        writer = csv.writer(file)
        writer.writerow(CSV_COLUMNS)

        for city in data:
            for district in city["ilceler"]:

                if not district.get("tamamlandi"):
                    skipped += 1
                    continue

                for group in district["mahalleler"]:

                    base = [
                        city["il_kodu"],
                        city["il_adi"],
                        district["ilce_kodu"],
                        district["ilce_adi"],
                        group["mahalle_adi"],
                        group["posta_kodu"],
                    ]

                    for street in group["sokaklar"] or [""]:
                        writer.writerow(base + [street])
                        row_count += 1

    log(f"{row_count} satır yazıldı: {csv_path}")

    if skipped:
        log(f"Tamamlanmamış {skipped} ilçe CSV'ye eklenmedi.")


# ==========================================
# TARAMA
# ==========================================

def scrape_city(page, city, output_dir):

    city_code = city["il_kodu"]
    city_name = city["il_adi"]
    path = city_file(output_dir, city_code, city_name)

    city_data = load_json(path) if path.exists() else {
        "il_kodu": city_code,
        "il_adi": city_name,
        "tamamlandi": False,
        "ilceler": []
    }

    if city_data.get("tamamlandi"):
        log(f"{city_name} zaten tamamlanmış. Atlanıyor.")
        return False

    log("=" * 60)
    log(f"{city_name} ({city_code}) işleniyor.")

    if not city_data["ilceler"]:
        city_data["ilceler"] = get_districts(page, city_code)
        write_json_atomic(path, city_data)

    districts = city_data["ilceler"]

    log(f"{city_name} için {len(districts)} ilçe bulundu.")

    for index, district in enumerate(districts, start=1):

        prefix = f"  [{index}/{len(districts)}]"
        district_name = district["ilce_adi"]

        if district.get("tamamlandi"):
            log(f"{prefix} {district_name} zaten tamamlanmış.")
            continue

        log(f"{prefix} {city_name} / {district_name} sorgulanıyor...")

        groups = get_postcodes(page, city_code, district["ilce_kodu"])

        if not groups:
            log(f"  UYARI: {district_name} için hiç posta kodu dönmedi.")

        district["mahalleler"] = groups
        district["tamamlandi"] = True

        # Her ilçeden sonra sadece bu ilin dosyası yazılır
        write_json_atomic(path, city_data)

        street_count = sum(len(g["sokaklar"]) for g in groups)
        log(f"  {district_name}: {len(groups)} mahalle, {street_count} sokak kaydedildi.")

        time.sleep(DISTRICT_DELAY)

    city_data["tamamlandi"] = all(d.get("tamamlandi") for d in districts)
    write_json_atomic(path, city_data)

    log(f"{city_name} tamamlandı.")
    return True


def scrape(output_dir, target_cities, headless):

    # Playwright yalnızca tarama için gerekli; --csv / --istatistik onsuz da çalışır
    from playwright.sync_api import sync_playwright

    output_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:

        browser = p.chromium.launch(headless=headless)

        context = browser.new_context(
            locale="tr-TR",
            timezone_id="Europe/Istanbul",
            viewport={"width": 1920, "height": 1080}
        )

        page = context.new_page()

        try:
            log("PTT posta kodu sayfası açılıyor...")
            open_page(page)

            cities = get_cities(page, target_cities)

            log(f"İşlenecek il sayısı: {len(cities)}")

            for index, city in enumerate(cities, start=1):

                log(f"[{index}/{len(cities)}] {city['il_adi']}")

                if scrape_city(page, city, output_dir) and index < len(cities):
                    time.sleep(CITY_DELAY)

            log("Seçilen tüm iller tamamlandı.")

        except KeyboardInterrupt:
            log("Kullanıcı tarafından işlem durduruldu.")

        except AccessStoppedError as ex:
            log(str(ex))

        except Exception as ex:
            log(f"İşlem sırasında hata oluştu: {ex}")

        finally:
            context.close()
            browser.close()


# ==========================================
# KOMUT SATIRI
# ==========================================

def parse_args():

    parser = argparse.ArgumentParser(
        description="PTT posta kodlarını il il toplar."
    )

    parser.add_argument(
        "--iller",
        help="Virgülle ayrılmış il plaka kodları (örnek: 6,16,34). "
             "Verilmezse tüm iller taranır."
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Tarayıcı penceresini açmadan çalıştır."
    )
    parser.add_argument(
        "--cikti",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"İl dosyalarının yazılacağı klasör (varsayılan: {DEFAULT_OUTPUT_DIR.name}/)."
    )
    parser.add_argument(
        "--csv",
        nargs="?",
        type=Path,
        const=DEFAULT_CSV_FILE,
        metavar="DOSYA",
        help=f"Tarama yapmadan toplanan veriyi CSV'ye aktar "
             f"(varsayılan: {DEFAULT_CSV_FILE.name})."
    )
    parser.add_argument(
        "--istatistik",
        action="store_true",
        help="Tarama yapmadan sadece istatistikleri göster."
    )

    return parser.parse_args()


def main():

    args = parse_args()
    output_dir = args.cikti.resolve()

    if args.csv:
        export_csv(output_dir, args.csv)
        return

    if not args.istatistik:

        target_cities = []

        if args.iller:
            target_cities = [
                str(int(code)) for code in args.iller.split(",") if code.strip()
            ]

        scrape(output_dir, target_cities, args.headless)

    print_statistics(output_dir)


if __name__ == "__main__":
    main()
