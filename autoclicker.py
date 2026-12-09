import sys
import os
import threading
import time
import struct
import ctypes
import ctypes.wintypes

from PIL import Image

IS_WINDOWS = sys.platform == "win32"

APP_FOLDER_NAME = "Quick Clicker"

# Tek yerden yönetilen sürüm bilgisi (arayüz, tepsi ve ayar dosyası)
APP_VERSION = "v7.5"

# Sağ üstteki bağış butonunun açtığı adres (varsayılan tarayıcıda yeni sekme)
DONATE_URL = "https://donate.bynogame.com/scaletta74123"

# --- TEMA RENKLERİ (başla) ---
# Uygulamanın tüm vurgu rengi buradan gelir: rengi değiştirmek için yalnızca
# bu satırları düzenlemek yeterli (arayüzde başka yerde sabit renk yok).
ACCENT = "#3a3aff"             # ana vurgu: başlık, anahtarlar, çubuklar, seçili düğmeler, kenarlıklar
ACCENT_HOVER = "#5353ff"       # vurgulu düğmelerin üzerine gelince (daha açık)
ACCENT_HOVER_SOFT = "#6464ff"  # çubuk (slider) düğmesinin üzerine gelince
ACCENT_TEXT = "#6d6dff"        # koyu zeminde okunacak açık vurgu yazıları
ACCENT_DARK_HOVER = "#131324"  # koyu düğmelerin (Sıfırla, tepsi "Çık") üzerine gelince zemin
# --- TEMA RENKLERİ (bitiş) ---


def app_data_dir():
    """Ayarların tutulduğu klasör: %APPDATA%\\Quick Clicker"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, APP_FOLDER_NAME)
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        # Klasör açılamazsa uygulamanın yanına yaz (son çare)
        if getattr(sys, "frozen", False):
            folder = os.path.dirname(os.path.abspath(sys.executable))
        else:
            folder = os.path.dirname(os.path.abspath(__file__))
    return folder


APP_DATA_DIR = app_data_dir()
CONFIG_FILE = os.path.join(APP_DATA_DIR, "ayarlar.ini")


# ---------------------------------------------------------------------------
# SÜREÇ AYARLARI (Windows)  -  yoğun sistemde bile hızlı ve düzgün çalışma
#
# * Öncelik sınıfı "Normalin Üstü": işlemci doluyken fare/klavye kancaları ve
#   tıklama thread'i sıra beklemez. Uygulama boştayken hiçbir maliyeti yoktur.
# * Güç kısıtlamasını (EcoQoS / "Verimlilik modu") ve zamanlayıcı çözünürlüğü
#   kısıtlamasını kapatır: Windows 10/11 arka plandaki ya da küçültülmüş
#   uygulamaları yavaşlatabiliyor, tıklama hızı bu yüzden düşebiliyordu.
# * trim_memory(): çalışma kümesini (Görev Yöneticisi'nde görünen RAM) küçültür.
#
# Bu dosyaya özel bir kernel32 örneği kullanılır; başka kütüphanelerin
# (pynput, pystray) argtypes ayarlarıyla çakışmaz. Hepsi hata verirse sessizce
# vazgeçer; uygulama bunlar olmadan da aynı şekilde çalışır.
# ---------------------------------------------------------------------------
THREAD_PRIORITY_HIGHEST = 2
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
_THREAD_SET_INFO_ACCESS = 0x0020 | 0x0400  # SET_INFORMATION | SET_LIMITED_INFORMATION
_PROCESS_POWER_THROTTLING = 4              # PROCESS_INFORMATION_CLASS

if IS_WINDOWS:
    try:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.GetCurrentProcess.restype = ctypes.c_void_p
        _k32.GetCurrentThread.restype = ctypes.c_void_p
        _k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        _k32.SetPriorityClass.restype = ctypes.c_int
        _k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _k32.SetThreadPriority.restype = ctypes.c_int
        _k32.OpenThread.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        _k32.OpenThread.restype = ctypes.c_void_p
        _k32.CloseHandle.argtypes = [ctypes.c_void_p]
        _k32.CloseHandle.restype = ctypes.c_int
        _k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        _k32.SetProcessWorkingSetSize.restype = ctypes.c_int
    except Exception:
        _k32 = None
else:
    _k32 = None


def boost_current_thread(level=THREAD_PRIORITY_HIGHEST):
    """Çağıran thread'in önceliğini yükseltir (kanca thread'leri için)."""
    if _k32 is None:
        return
    try:
        _k32.SetThreadPriority(_k32.GetCurrentThread(), level)
    except Exception:
        pass


def boost_thread_by_id(native_id, level=THREAD_PRIORITY_HIGHEST):
    """Başka bir thread'in (örn. pynput klavye dinleyicisi) önceliğini yükseltir."""
    if _k32 is None or not native_id:
        return
    try:
        handle = _k32.OpenThread(_THREAD_SET_INFO_ACCESS, 0, int(native_id))
        if handle:
            try:
                _k32.SetThreadPriority(handle, level)
            finally:
                _k32.CloseHandle(handle)
    except Exception:
        pass


def tune_process():
    """Süreç önceliğini yükseltir, güç/zamanlayıcı kısıtlamasını kapatır."""
    if _k32 is None:
        return
    try:
        proc = _k32.GetCurrentProcess()
    except Exception:
        return
    try:
        _k32.SetPriorityClass(proc, ABOVE_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass
    try:
        class _PowerThrottlingState(ctypes.Structure):
            _fields_ = [
                ("Version", ctypes.c_ulong),
                ("ControlMask", ctypes.c_ulong),
                ("StateMask", ctypes.c_ulong),
            ]

        # ControlMask: EXECUTION_SPEED (0x1) | IGNORE_TIMER_RESOLUTION (0x4)
        # StateMask = 0  ->  bu kısıtlamaların İKİSİ DE kapalı
        state = _PowerThrottlingState(1, 0x1 | 0x4, 0)
        set_info = _k32.SetProcessInformation  # Windows 8'den eski sistemlerde yok
        set_info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        set_info.restype = ctypes.c_int
        set_info(proc, _PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state))
    except Exception:
        pass


def trim_memory():
    """Çalışma kümesini küçültür: kullanılmayan sayfalar sisteme geri verilir.

    Sayfalar gerektiğinde bellekten (standby listesinden) geri gelir; bu yüzden
    yalnızca başlangıçta ve tepsiye inince bir kez çağrılır.
    """
    if _k32 is None:
        return
    try:
        everything = ctypes.c_size_t(-1).value
        _k32.SetProcessWorkingSetSize(_k32.GetCurrentProcess(), everything, everything)
    except Exception:
        pass


# Açılışın en başında: yoğun sistemde başlatma da öncelikli olsun
tune_process()


# ---------------------------------------------------------------------------
# DİL (Türkçe / English)
#
# * Metinler iki küçük sözlükte; _t("anahtar") tek bir sözlük araması (çok hızlı).
# * İlk açılışta (ayarlar.ini yoksa) dil Windows görüntüleme dilinden seçilir:
#   Türkçe ise Türkçe, değilse English. Sonra kayıtlı ayar geçerlidir.
# * Dil, Ayarlar penceresinden anında değiştirilir (yeniden başlatma gerekmez).
# ---------------------------------------------------------------------------
_LANG = ["tr"]

_STRINGS = {
    "tr": {
        "hold": "BASILI TUT",
        "toggle": "BAS BIRAK",
        "left_click": "SOL CLICK",
        "right_click": "SAG CLICK",
        "left_key_title": "SOL TIK TUSU",
        "right_key_title": "SAG TIK TUSU",
        "left_cps": "SOL CPS",
        "right_cps": "SAG CPS",
        "accel": "HIZLANMA",
        "unset": "ATANMADI",
        "press_key": "TUSA BAS...",
        "tray_back": "Arayüze Dön",
        "tray_site": "Resmi Web Siteye Git",
        "tray_quit": "Çık",
        "cps_title": "Manuel CPS Girişi",
        "cps_prompt_left": "Sol CPS Değeri Girin (1-100)",
        "cps_prompt_right": "Sağ CPS Değeri Girin (1-100)",
        "ok": "Tamam",
        "cancel": "İptal",
        "settings_win": "Ayarlar",
        "settings_title": "AYARLAR",
        "lang_label": "DİL",
        "file_label": "AYAR DOSYASI",
        "reset_label": "VARSAYILAN AYARLAR",
        "reset_desc": "Basılı Tut · Sol F6 · Sağ F7 · 10 CPS",
        "reset_btn": "AYARLARI VARSAYILANA DÖNDÜR",
        "reset_done": "Varsayılan ayarlar uygulandı",
        "social_title": "Sosyal Medyalar",
        "social_sub": "Sosyal medya hesaplarımıza ulaş.",
        "donate": "♥ BAĞIŞ YAP",
    },
    "en": {
        "hold": "HOLD",
        "toggle": "TOGGLE",
        "left_click": "LEFT CLICK",
        "right_click": "RIGHT CLICK",
        "left_key_title": "LEFT CLICK KEY",
        "right_key_title": "RIGHT CLICK KEY",
        "left_cps": "LEFT CPS",
        "right_cps": "RIGHT CPS",
        "accel": "ACCELERATION",
        "unset": "NOT SET",
        "press_key": "PRESS A KEY...",
        "tray_back": "Show Window",
        "tray_site": "Visit Official Website",
        "tray_quit": "Exit",
        "cps_title": "Manual CPS Input",
        "cps_prompt_left": "Enter Left CPS Value (1-100)",
        "cps_prompt_right": "Enter Right CPS Value (1-100)",
        "ok": "OK",
        "cancel": "Cancel",
        "settings_win": "Settings",
        "settings_title": "SETTINGS",
        "lang_label": "LANGUAGE",
        "file_label": "SETTINGS FILE",
        "reset_label": "DEFAULT SETTINGS",
        "reset_desc": "Hold · Left F6 · Right F7 · 10 CPS",
        "reset_btn": "RESET SETTINGS TO DEFAULT",
        "reset_done": "Default settings applied",
        "social_title": "Social Media",
        "social_sub": "Reach our social media accounts.",
        "donate": "♥ DONATE",
    },
}


def _t(key):
    """Seçili dildeki metni verir (eksikse Türkçe, o da yoksa anahtarın kendisi)."""
    return _STRINGS[_LANG[0]].get(key) or _STRINGS["tr"].get(key, key)


def detect_system_language():
    """Windows görüntüleme dili Türkçe ise 'tr', aksi halde 'en' döndürür."""
    try:
        if IS_WINDOWS:
            k = _k32 if _k32 is not None else ctypes.windll.kernel32
            fn = k.GetUserDefaultUILanguage
            fn.restype = ctypes.c_ushort
            lang_id = fn() & 0xFFFF
            return "tr" if (lang_id & 0x3FF) == 0x1F else "en"  # 0x1F = LANG_TURKISH
    except Exception:
        pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = os.environ.get(var, "")
        if value:
            return "tr" if value.lower().startswith("tr") else "en"
    return "en"


def _parse_language(value, default="tr"):
    """Ayar dosyasındaki dil değerini 'tr' / 'en' koduna çevirir."""
    v = str(value or "").strip().lower()
    if v in ("en", "english", "ingilizce"):
        return "en"
    if v in ("tr", "turkce", "türkçe", "turkish"):
        return "tr"
    return default



# ---------------------------------------------------------------------------
# LOGOLAR  (kod içinde gömülü görsel YOKTUR, hepsi ayrı dosyadır)
# Logolar uygulamanın yanındaki Logos klasöründen okunur:
#   Logos/mouse.png  → arayüzün ortasındaki fare görseli. Şeffaf kenar boşlukları
#                      otomatik kırpılır, görsel EN/BOY ORANI BOZULMADAN ortaya sığdırılır.
#   Logos/mouse.ico  → pencere, Ayarlar penceresi ve tepsi ikonu
# base64 YOK: ayrı dosyalar, .py dosyası küçük kalır, açılışta çözme/yazma yok.
#
# AÇILIŞ SIRASI (hız için bilinçli): bu noktada yalnızca PIL yüklüdür. Görseller
# ve pynput HEMEN arka plan thread'lerinde hazırlanmaya başlar; ağır olan
# customtkinter/tkinter import'u ve pencere kurulumu bunlarla AYNI ANDA
# ilerler. Pencere kurulduğunda görsel çoktan çözülmüş olur: ilk karede yerinde,
# ana thread'de disk/PNG işi yok.
# ---------------------------------------------------------------------------
def resource_path(relative_path):
    """Kaynağın yolunu verir.

    DİKKAT: exe'nin içine gömülü (sys._MEIPASS) klasör KULLANILMAZ. Logolar
    exe'nin yanındaki `Logos` klasöründen okunur; klasör yoksa veya dosyalar
    uyumsuzsa logo görünmez (uygulama çökmez).
    """
    if getattr(sys, "frozen", False):
        base_path = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


_LOGO_CACHE = {}
_LOGO_EXISTS = {}

# Arayüzdeki fare görselinin sığdırma kutusu (en, boy) - MANTIKSAL px.
# Görsel bu kutuya en/boy oranı bozulmadan sığdırılır: uzun/dar bir fare için
# BOY sınırı belirler (genişlik orana göre kendiliğinden hesaplanır) ve pencerenin
# ortasında durur. Kutuyu büyütmek/küçültmek için yalnızca bu değer değişir.
MOUSE_IMAGE_MAX_SIZE = (300, 220)
# Küçük ekranda pencere ekrana sığmazsa görselin inebileceği en küçük boy
MOUSE_IMAGE_MIN_HEIGHT = 150
# Hazır kaynak, %250'ye kadar ekran ölçeğini keskin karşılar (yüksek DPI)
_MOUSE_DPI_HEADROOM = 2.5
_MOUSE_SOURCE_CAP = (int(MOUSE_IMAGE_MAX_SIZE[0] * _MOUSE_DPI_HEADROOM + 0.999),
                     int(MOUSE_IMAGE_MAX_SIZE[1] * _MOUSE_DPI_HEADROOM + 0.999))
# Hazır kopya (önbellek) biçimi değişirse bu sayı artırılır
_MOUSE_CACHE_VERSION = 1
# Tepsi ikonu için yeterli boyut (Windows tepside 16-32 px çizer)
TRAY_IMAGE_SIZE = (64, 64)

# Arka planda çözülen hazır PIL nesneleri + "hazır" işaretleri
_MOUSE_IMAGE = [None]
_MOUSE_IMAGE_READY = threading.Event()
_TRAY_IMAGE = [None]
_TRAY_IMAGE_READY = threading.Event()


def logo_path(filename):
    """Logo dosyasının yolunu verir (Logos klasöründen)."""
    cached = _LOGO_CACHE.get(filename)
    if cached is not None:
        return cached
    path = resource_path(os.path.join("Logos", filename))
    _LOGO_CACHE[filename] = path
    return path


def logo_file(filename):
    """Dosya gerçekten varsa yolunu, yoksa None döner.

    Varlık kontrolü de önbelleklenir: ikon her pencere açılışında tekrar
    diskten sorgulanmaz (Ayarlar penceresi, CPS penceresi, tepsi).
    """
    hit = _LOGO_EXISTS.get(filename)
    if hit is not None:
        return hit or None
    path = logo_path(filename)
    exists = os.path.exists(path)
    _LOGO_EXISTS[filename] = path if exists else ""
    return path if exists else None


def _open_rgba(path, max_size=None):
    """Görseli tamamen çözüp RGBA'ya çevirir; max_size'tan büyükse küçültür."""
    img = Image.open(path)
    img.load()
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    if max_size is not None and (img.width > max_size[0] or img.height > max_size[1]):
        img = img.resize(max_size, Image.LANCZOS)
    return img


def _resize(img, size, fast=False):
    """LANCZOS ile yeniden boyutlandırır. fast=True: büyük görsellerde önce
    hızlı bir ön küçültme yapılır (görsel fark yok, birkaç kat hızlı)."""
    if fast:
        try:
            return img.resize(size, Image.LANCZOS, reducing_gap=2.0)
        except TypeError:  # çok eski Pillow
            pass
    return img.resize(size, Image.LANCZOS)


# alfa > 6 olan pikseller "içerik" sayılır (neredeyse görünmez parlama kırpılır)
_ALPHA_CONTENT_LUT = [0] * 7 + [255] * 249


def _crop_transparent(img):
    """Şeffaf kenar boşluklarını kırpar (kenarda 1% pay bırakır).

    Böylece görsel dosyanın etrafındaki boş tuval, arayüzde boşuna yer kaplamaz
    ve fare istenen boyda, ortada, boşluksuz görünür.
    """
    try:
        box = img.getchannel("A").point(_ALPHA_CONTENT_LUT).getbbox()
    except Exception:
        return img
    if not box:
        return img
    pad = max(2, int(round(max(img.size) * 0.01)))
    box = (max(0, box[0] - pad), max(0, box[1] - pad),
           min(img.width, box[2] + pad), min(img.height, box[3] + pad))
    if box == (0, 0, img.width, img.height):
        return img
    return img.crop(box)


# Hazır kopya dosyası: [başlık][ham RGBA]. PNG çözmek yerine doğrudan okunur.
_MOUSE_CACHE_HEADER = struct.Struct("<4sIqqIIII")  # imza, sürüm, mtime_ns, boyut, kapak_en, kapak_boy, en, boy
_MOUSE_CACHE_MAGIC = b"TMC1"


def _mouse_cache_file():
    return os.path.join(APP_DATA_DIR, "mouse_cache.bin")


def _read_mouse_cache(src_path):
    """Kaynak PNG değişmediyse önceden hazırlanmış küçük kopyayı döndürür."""
    st = os.stat(src_path)
    with open(_mouse_cache_file(), "rb") as f:
        raw = f.read()
    hs = _MOUSE_CACHE_HEADER.size
    magic, ver, mtime, size, cw, ch, w, h = _MOUSE_CACHE_HEADER.unpack_from(raw, 0)
    if (magic != _MOUSE_CACHE_MAGIC or ver != _MOUSE_CACHE_VERSION
            or mtime != st.st_mtime_ns or size != st.st_size
            or (cw, ch) != _MOUSE_SOURCE_CAP
            or w <= 0 or h <= 0 or len(raw) != hs + w * h * 4):
        return None
    return Image.frombytes("RGBA", (w, h), raw[hs:])


def _write_mouse_cache(src_path, img):
    """Hazırlanan küçük kopyayı yazar (bir sonraki açılış için). Hata sessizdir."""
    try:
        st = os.stat(src_path)
        header = _MOUSE_CACHE_HEADER.pack(
            _MOUSE_CACHE_MAGIC, _MOUSE_CACHE_VERSION, st.st_mtime_ns, st.st_size,
            _MOUSE_SOURCE_CAP[0], _MOUSE_SOURCE_CAP[1], img.width, img.height)
        target = _mouse_cache_file()
        tmp = target + ".tmp"
        with open(tmp, "wb") as f:
            f.write(header)
            f.write(img.tobytes())
        os.replace(tmp, target)
    except Exception:
        pass


def _prepare_mouse_source(path):
    """Fare görselini kullanıma hazırlar → (PIL görseli, yeni_mi).

    1) Kaynak PNG değişmediyse küçük hazır kopya okunur (milisaniye).
    2) Yoksa PNG çözülür, şeffaf kenarlar kırpılır, gereğinden büyükse
       (en fazla %250 DPI'ya yetecek boyuta) küçültülür. yeni_mi=True ise
       çağıran bunu önbelleğe yazabilir.
    """
    try:
        cached = _read_mouse_cache(path)
        if cached is not None:
            return cached, False
    except Exception:
        pass
    img = _crop_transparent(_open_rgba(path))
    f = min(_MOUSE_SOURCE_CAP[0] / img.width, _MOUSE_SOURCE_CAP[1] / img.height)
    if f < 1:
        img = _resize(img, (max(1, int(round(img.width * f))), max(1, int(round(img.height * f)))), fast=True)
    return img, True


def preload_images():
    """Fare logosunu ve tepsi ikonunu arka planda hazırlar (uygulama açılırken).

    Fare logosu, ekranın gerçek ölçeğine (DPI) göre kesin boyuta pencere
    kurulurken indirilir (bkz. _make_mouse_image). Tepsi ikonu baştan küçük
    hazırlanır: tepsiye inerken diskten okuma yok.
    """
    mouse_img = None
    fresh = False
    path = None
    try:
        path = logo_file("mouse.png")
        if path is not None:
            mouse_img, fresh = _prepare_mouse_source(path)
        _MOUSE_IMAGE[0] = mouse_img
    except Exception:
        _MOUSE_IMAGE[0] = None
        mouse_img = None
    finally:
        _MOUSE_IMAGE_READY.set()

    # Görsel zaten gösterime hazır: önbelleği, arayüzü geciktirmeden sonra yaz
    if fresh and mouse_img is not None:
        _write_mouse_cache(path, mouse_img)

    try:
        path = logo_file("mouse.ico")
        if path is not None:
            _TRAY_IMAGE[0] = _open_rgba(path, TRAY_IMAGE_SIZE)
    except Exception:
        _TRAY_IMAGE[0] = None
    finally:
        _TRAY_IMAGE_READY.set()


# Açılış hızı: pynput / pystray / webbrowser / shutil / tempfile burada
# yüklenmiyor (pynput hariç: arka planda önceden yüklenir). Her biri yalnızca
# ilk kullanıldığı yerde import ediliyor.
_KEY_CLASSES = {}


def _preload_input_modules():
    """pynput'u arka planda yükler: dinleyiciler pencere görünmeden hazır olur."""
    try:
        from pynput.keyboard import Listener as _KeyboardListener  # noqa: F401
        from pynput.mouse import Listener as _MouseListener  # noqa: F401
    except Exception:
        pass


def _key_types():
    """pynput.keyboard sınıflarını ilk ihtiyaçta yükler."""
    if not _KEY_CLASSES:
        from pynput.keyboard import Key, KeyCode
        _KEY_CLASSES["Key"] = Key
        _KEY_CLASSES["KeyCode"] = KeyCode
    return _KEY_CLASSES["Key"], _KEY_CLASSES["KeyCode"]


threading.Thread(target=preload_images, daemon=True, name="PreloadImages").start()
threading.Thread(target=_preload_input_modules, daemon=True, name="PreloadInput").start()

# --- Ağır import'lar (yukarıdaki thread'ler bunlarla paralel çalışır) --------
import configparser
import queue
import tkinter as tk

# AÇILIŞ HIZI: customtkinter import edilirken darkdetect Windows kayıt defterini
# okuyup ~70-140 ms harcıyor. Tema aşağıda sabit "Dark" seçildiği için bu sorgu
# gereksiz; sahte modül ile atlanır (customtkinter yalnızca theme() çağırıyor).
if "darkdetect" not in sys.modules:
    try:
        import types as _types
        _darkdetect = _types.ModuleType("darkdetect")
        _darkdetect.theme = lambda: "Dark"
        _darkdetect.isDark = lambda: True
        _darkdetect.isLight = lambda: False
        sys.modules["darkdetect"] = _darkdetect
    except Exception:
        pass

import customtkinter as ctk

# Performans ve Tema Optimizasyonu
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("dark-blue")


# Önceki sürümlerin ayar klasörü adı. YALNIZCA eski ayarları yeni klasöre
# kopyalamak için kullanılır; arayüzde hiçbir yerde gösterilmez.
_LEGACY_FOLDER_NAMES = ("turkomen auto clicker",)


def migrate_old_config():
    """Eski konumlardaki ayarlar.ini dosyasını yeni konuma kopyalar (ilk açılışta bir kez).

    Sırayla bakılır: önceki sürümlerin %APPDATA% klasörü, sonra en eski sürümlerin
    kullandığı uygulama klasörü. Yeni konumda ayar dosyası zaten varsa hiçbir şey yapılmaz.
    Eski dosyalar silinmez (kullanıcı isterse klasörü kendisi silebilir).
    """
    if os.path.exists(CONFIG_FILE):
        return
    import shutil

    adaylar = []
    try:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        for ad in _LEGACY_FOLDER_NAMES:
            adaylar.append(os.path.join(base, ad, "ayarlar.ini"))
        if getattr(sys, "frozen", False):
            adaylar.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "ayarlar.ini"))
        else:
            adaylar.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ayarlar.ini"))
    except Exception:
        return
    for eski_yol in adaylar:
        try:
            if os.path.exists(eski_yol):
                shutil.copyfile(eski_yol, CONFIG_FILE)
                return
        except Exception:
            continue


# ---------------------------------------------------------------------------
# TIKLAMA MOTORU
# ---------------------------------------------------------------------------

# Tepsi (tray) ikonu: pystray'ın Windows ikonu menüsüz halde sol tıklamayı hiç bildirmiyor
# (taban sınıfta __call__ menü yoksa hiçbir şey yapmıyor), sağ tık ve çift tık da
# bildirilmiyor. Bu yüzden Windows tepsi bildirim mesajlarını doğrudan yakalıyoruz.
WMN_LBUTTONUP = 0x0202
WMN_LBUTTONDBLCLK = 0x0203
WMN_RBUTTONUP = 0x0205

_TRAY_ICON_CLASS = None


def tray_icon_class():
    """Tepsi ikonu sınıfı; pystray yalnızca ilk tepsi kullanımında yüklenir."""
    global _TRAY_ICON_CLASS
    if _TRAY_ICON_CLASS is not None:
        return _TRAY_ICON_CLASS

    import pystray

    if IS_WINDOWS:
        from pystray._win32 import Icon as _PystrayWin32Icon

        class TrayIcon(_PystrayWin32Icon):
            """Sol tık, çift tık ve sağ tıkı ayrı ayrı bildiren tepsi ikonu."""

            def __init__(self, *args, on_single_click=None, on_double_click=None,
                         on_right_click=None, **kwargs):
                self._tray_on_single = on_single_click
                self._tray_on_double = on_double_click
                self._tray_on_right = on_right_click
                super().__init__(*args, **kwargs)

            def _on_notify(self, wparam, lparam):
                if lparam == WMN_LBUTTONDBLCLK:
                    handler = self._tray_on_double
                elif lparam == WMN_LBUTTONUP:
                    handler = self._tray_on_single
                elif lparam == WMN_RBUTTONUP:
                    handler = self._tray_on_right
                else:
                    handler = None
                if handler is not None:
                    try:
                        handler()
                    except Exception:
                        pass

        _TRAY_ICON_CLASS = TrayIcon
    else:
        _TRAY_ICON_CLASS = pystray.Icon

    return _TRAY_ICON_CLASS

INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

CREATE_WAITABLE_TIMER_HIGH_RESOLUTION = 0x00000002
TIMER_ALL_ACCESS = 0x1F0003

if IS_WINDOWS:
    ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("pt", ctypes.wintypes.POINT),
            ("mouseData", ctypes.c_ulong),
            ("flags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("message", ctypes.c_uint),
            ("wParam", ctypes.c_size_t),
            ("lParam", ctypes.c_ssize_t),
            ("time", ctypes.c_ulong),
            ("pt", ctypes.wintypes.POINT),
            ("lPrivate", ctypes.c_ulong),
        ]

    # LRESULT CALLBACK LowLevelMouseProc(int, WPARAM, LPARAM)
    _HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
    _user32.SendInput.restype = ctypes.c_uint
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
else:
    INPUT = None
    _user32 = None

# Fare düğmelerinin sanal tuş kodları (GetAsyncKeyState için)
_MOUSE_VK = {"left": 0x01, "right": 0x02, "middle": 0x04, "x1": 0x05, "x2": 0x06}


def key_vk(key):
    """pynput tuş nesnesinden Windows sanal tuş kodu (bulunamazsa None)."""
    vk = getattr(key, "vk", None)
    if vk is None:
        vk = getattr(getattr(key, "value", None), "vk", None)
    try:
        return int(vk) if vk is not None else None
    except Exception:
        return None


def is_key_down(vk):
    """Tuş hâlâ fiziksel olarak basılı mı? Kod bilinmiyorsa True döner."""
    if vk is None or not IS_WINDOWS or _user32 is None:
        return True
    try:
        return bool(_user32.GetAsyncKeyState(int(vk)) & 0x8000)
    except Exception:
        return True


# ---------------------------------------------------------------------------
# FARE KANCASI (Windows)
# 1) Uygulamanın SendInput ile ürettiği tıklamalar kancada elenir. Aksi halde
#    sol tuşu tetik olarak bağlayınca motorun ürettiği "bırakıldı" olayı geri
#    geliyor ve basılı tut modu ilk tıklamada duruyordu.
# 2) Fare HAREKETİ olayları Python'a hiç uğramaz, yalnızca tuş olayları
#    iletilir; gezinirken oluşan takılmanın kaynağı buydu.
# ---------------------------------------------------------------------------
WH_MOUSE_LL = 14
LLMHF_INJECTED = 0x00000001
WM_QUIT = 0x0012
INJECT_MARK = 0x54554B4D  # "TUKM": kendi ürettiğimiz girişlerin imzası

_MOUSE_EVENTS = {
    0x0201: ("left", True),     # WM_LBUTTONDOWN
    0x0202: ("left", False),    # WM_LBUTTONUP
    0x0204: ("right", True),    # WM_RBUTTONDOWN
    0x0205: ("right", False),   # WM_RBUTTONUP
    0x0207: ("middle", True),   # WM_MBUTTONDOWN
    0x0208: ("middle", False),  # WM_MBUTTONUP
    0x020B: ("x1", True),       # WM_XBUTTONDOWN
    0x020C: ("x1", False),      # WM_XBUTTONUP
}


class MouseHook(threading.Thread):
    """Düşük seviyeli fare kancası; geri çağrı yalnızca gerçek tuş olaylarında."""

    def __init__(self, on_event):
        super().__init__(daemon=True, name="MouseHook")
        self._on_event = on_event
        self._thread_id = 0
        self._proc_ref = None
        self.ready = threading.Event()
        self.ok = False

    def run(self):
        if not IS_WINDOWS or _user32 is None:
            self.ready.set()
            return
        try:
            # Yoğun sistemde kanca geri çağrısı gecikirse Windows kancayı
            # sessizce kaldırabilir; öncelikli thread bunu önler.
            boost_current_thread()
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentThreadId.restype = ctypes.c_ulong

            _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, ctypes.c_void_p, ctypes.c_ulong]
            _user32.SetWindowsHookExW.restype = ctypes.c_void_p
            _user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
            _user32.CallNextHookEx.restype = ctypes.c_ssize_t
            _user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            _user32.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
            _user32.GetMessageW.restype = ctypes.c_int
            _user32.PostThreadMessageW.argtypes = [ctypes.c_ulong, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]

            on_event = self._on_event
            mouse_events = _MOUSE_EVENTS
            call_next = _user32.CallNextHookEx
            cast = ctypes.cast
            void_p = ctypes.c_void_p
            ptr_type = ctypes.POINTER(MSLLHOOKSTRUCT)

            def _proc(ncode, wparam, lparam):
                # Fare hareketi/tekerlek: Python tarafını hiç yormadan geç
                if ncode >= 0 and wparam in mouse_events:
                    try:
                        info = cast(void_p(lparam), ptr_type).contents
                        if not (info.flags & LLMHF_INJECTED) and info.dwExtraInfo != INJECT_MARK:
                            name, pressed = mouse_events[wparam]
                            if name == "x1" and (info.mouseData >> 16) == 2:
                                name = "x2"
                            on_event(name, pressed)
                    except Exception:
                        pass
                return call_next(None, ncode, wparam, lparam)

            self._proc_ref = _HOOKPROC(_proc)
            self._thread_id = kernel32.GetCurrentThreadId()
            hook = _user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc_ref, None, 0)
            self.ok = bool(hook)
            self.ready.set()
            if not hook:
                return

            msg = MSG()
            get_message = _user32.GetMessageW
            while get_message(ctypes.byref(msg), None, 0, 0) > 0:
                pass
            _user32.UnhookWindowsHookEx(hook)
        except Exception:
            pass
        finally:
            self.ready.set()

    def stop(self):
        if not self.ok or not self._thread_id:
            return
        try:
            _user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass


class HoldGuard(threading.Thread):
    """Basılı tut nöbetçisi: tetik tuşu bırakıldıysa tıklamayı durdurur.

    Bırakma olayı herhangi bir sebeple kaybolursa (odak değişimi, kanca zaman
    aşımı, uyku/uyanma, başka bir programın olayı yutması) tıklamanın sonsuza
    kadar sürmesini engeller.

    Kendi thread'inde çalışır ve Tk'ya HİÇ dokunmaz: kanca thread'inden Tk
    çağırmak (after/configure) arayüz kilitliyken olay dağıtımını bekletip
    tuş bırakılmasının kaybolmasına yol açıyordu.
    """

    def __init__(self, app):
        super().__init__(daemon=True, name="HoldGuard")
        self._app = app
        self._wake = threading.Event()

    def notify(self):
        """Tıklama başladığında nöbetçiyi uyandırır (her thread'den güvenli)."""
        self._wake.set()

    def run(self):
        app = self._app
        while True:
            if not (app.left_clicking or app.right_clicking):
                # Zaman aşımı yok: tıklama yokken thread HİÇ uyanmaz.
                # notify() (tıklama başlayınca) bu beklemeyi bitirir.
                self._wake.wait()
                self._wake.clear()
                continue
            time.sleep(0.08)
            if app.mode != "HOLD":
                continue
            # Yalnızca klavye tetikleri izlenir: motorun ürettiği fare
            # olayları GetAsyncKeyState durumunu anlık değiştirebildiği için
            # fare tetiğinde yanlış durdurma riski var (orada bırakma zaten
            # kendi fare kancamızdan geliyor).
            if app.left_clicking and app._watchable_vk(app._left_vk):
                if not is_key_down(app._left_vk):
                    app.set_left_clicking(False)
            if app.right_clicking and app._watchable_vk(app._right_vk):
                if not is_key_down(app._right_vk):
                    app.set_right_clicking(False)


class PreciseWaiter:
    """Bekleme; CPU'yu meşgul etmez (spin yok).

    Windows'un varsayılan zamanlayıcı yuvarlaması (15,6 ms) tıklama hızını
    bozuyordu; yüksek çözünürlüklü uyandırılabilir zamanlayıcı ~0,5 ms
    hassasiyet veriyor, bu da tıklama için fazlasıyla yeterli.

    Eski sürüm son 0,3 ms'yi `while ...: pass` döngüsüyle CPU'da döndürüyordu.
    Bu döngü GIL'i tuttuğu için fare/klavye kancaları gecikiyor ve imleç
    takılıyordu; artık bekleme tamamen çekirdekte, CPU kullanımı sıfır.
    """

    def __init__(self):
        self._handle = None
        self._kernel32 = None
        if IS_WINDOWS:
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.CreateWaitableTimerExW.restype = ctypes.c_void_p
                k32.CreateWaitableTimerExW.argtypes = [
                    ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong
                ]
                handle = k32.CreateWaitableTimerExW(
                    None, None, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS
                )
                if handle:
                    k32.SetWaitableTimer.argtypes = [
                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64), ctypes.c_long,
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int
                    ]
                    k32.SetWaitableTimer.restype = ctypes.c_int
                    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                    k32.WaitForSingleObject.restype = ctypes.c_ulong
                    self._handle = handle
                    self._kernel32 = k32
            except Exception:
                self._handle = None

        if IS_WINDOWS and self._handle is None:
            # Yüksek çözünürlüklü nesne kurulamazsa sistem zamanlayıcısını 1 ms'ye indir
            try:
                ctypes.WinDLL("winmm").timeBeginPeriod(1)
            except Exception:
                pass

    def wait(self, seconds):
        """En az `seconds` kadar bekler (hedef an mutlak olarak korunur)."""
        if seconds <= 0:
            return

        if self._handle is not None:
            ticks = int(seconds * 10_000_000)
            if ticks < 1:
                return
            # Negatif değer = göreli süre (100 ns birimi)
            due = ctypes.c_int64(-ticks)
            self._kernel32.SetWaitableTimer(self._handle, ctypes.byref(due), 0, None, None, False)
            timeout_ms = int(seconds * 1000) + 2
            self._kernel32.WaitForSingleObject(self._handle, timeout_ms if timeout_ms > 1 else 1)
        else:
            time.sleep(seconds)


class ClickEngine(threading.Thread):
    """Tek bir tuş için tıklama motoru.

    Tıklamalar mutlak bir zaman çizelgesine (next_due += interval) oturtulur;
    böylece tıklamanın kendi süresi ve uyku gecikmeleri birikmez. 30 CPS
    seçildiğinde saniyede tam 30 tıklama gider.

    HIZLANMA (ramp): tıklama başladığında hız 1 CPS'ten hedefe doğru yükselir.
    Yükselme süresi hızlanma çubuğuna bağlıdır: 100 = bekleme yok (anında
    hedef hız), 50 = ~2,5 saniye, 1 = ~5 saniye. Tıklama durup yeniden
    başlatılırsa yükselme baştan başlar.
    """

    RAMP_MAX_SECONDS = 5.0
    RAMP_MIN_CPS = 1.0
    # Bu süreden uzun beklemeler bu uzunlukta dilimlere bölünür: durdurma ve
    # yeni basış anında kesilir, dilim içinde CPU harcanmaz.
    COARSE_WAIT = 0.05

    def __init__(self, cps_getter, accel_getter, send_click):
        super().__init__(daemon=True)
        self._cps_getter = cps_getter
        self._accel_getter = accel_getter
        self._send_click = send_click
        self.active = threading.Event()
        self.stopped = threading.Event()
        self._ramp_reset = threading.Event()
        # Uzun beklemeyi anında kesen sinyal (durdurma / yeni basış)
        self._wake = threading.Event()
        self._waiter = PreciseWaiter()

    def restart_ramp(self):
        """Tetik yeniden basıldı: hızlanma kaldığı yerden değil, baştan başlar."""
        self._ramp_reset.set()
        self._wake.set()

    def deactivate(self):
        """Tıklamayı durdurur; thread uzun uykuda olsa bile anında kesilir."""
        self.active.clear()
        self._wake.set()

    def _ramp_seconds(self):
        """Hızlanma değerini (1-100) yükselme süresine çevirir."""
        try:
            accel = int(self._accel_getter())
        except Exception:
            accel = 100
        if accel >= 100:
            return 0.0
        if accel < 1:
            accel = 1
        return (100 - accel) / 99.0 * self.RAMP_MAX_SECONDS

    def _current_cps(self, target, elapsed, ramp_seconds):
        """Hedefe doğru yükselen anlık hız (CPS)."""
        if ramp_seconds <= 0.0 or elapsed >= ramp_seconds:
            return target
        start = self.RAMP_MIN_CPS
        if target <= start:
            return target
        return start + (target - start) * (elapsed / ramp_seconds)

    def _boost_priority(self):
        """Motor thread'ini yükseltir: yoğun sistem yükünde tıklama zamanlaması
        kaymasın (ek CPU maliyeti yok, sadece zamanlama önceliği)."""
        if not IS_WINDOWS:
            return
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentThread.restype = ctypes.c_void_p
            k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            k32.SetThreadPriority.restype = ctypes.c_int
            k32.SetThreadPriority(k32.GetCurrentThread(), 2)  # THREAD_PRIORITY_HIGHEST
        except Exception:
            pass

    def run(self):
        self._boost_priority()
        waiter = self._waiter
        send = self._send_click
        active = self.active
        wake = self._wake
        coarse = self.COARSE_WAIT
        last_interval = 0.0
        next_due = 0.0
        ramp_start = 0.0
        ramping = False

        while not self.stopped.is_set():
            if not active.is_set():
                ramping = False
                last_interval = 0.0
                # Zaman aşımı yok: boştayken thread HİÇ uyanmaz (CPU/güç tüketimi
                # sıfır). Event.set() bu beklemeyi anında bitirir: basılı tut
                # anında tepki verir. Süreç os._exit ile kapandığı için kapanışta
                # uyandırmaya gerek yok.
                active.wait()
                wake.clear()
                continue

            # Tek bir hata (SendInput başarısız, beklenmeyen bir durum) motoru
            # kalıcı olarak öldürmesin: tıklama her koşulda çalışmaya devam eder.
            try:
                if self._ramp_reset.is_set():
                    self._ramp_reset.clear()
                    ramping = False
                    # Yeni basışta ilk tıklama yine hemen gitsin
                    last_interval = 0.0

                target = max(1.0, float(self._cps_getter()))
                now = time.perf_counter()
                if not ramping:
                    # Tetik yeni basıldı: hızlanma buradan başlar, ilk tıklama gecikmesin
                    ramping = True
                    ramp_start = now
                    last_interval = 0.0

                interval = 1.0 / self._current_cps(target, now - ramp_start, self._ramp_seconds())
                if interval != last_interval:
                    if last_interval == 0.0:
                        # Tetik yeni basıldı: ilk tıklama gecikmesin
                        next_due = now
                    elif next_due - now > interval:
                        # Hız artırıldıysa çizelgeyi sıkıştır (tıklama patlaması olmasın)
                        next_due = now + interval
                    last_interval = interval

                remaining = next_due - time.perf_counter()
                if remaining > 0:
                    if remaining > coarse:
                        # Uzun beklemeler 50 ms'lik dilimlere bölünür; her dilim
                        # hassas (yüksek çözünürlüklü) zamanlayıcıyla beklenir.
                        # threading.Event.wait Windows'ta 15,6 ms'lik sistem
                        # yuvarlamasına takılıp düşük CPS'te tıklamayı ~13 ms
                        # kaydırıyordu; bu yol CPU yakmadan aynı işi yapar.
                        waiter.wait(coarse)
                        if wake.is_set() or not active.is_set():
                            wake.clear()
                    else:
                        waiter.wait(remaining)
                    continue

                send()
                next_due += interval

                # Sistem kısa süre takıldıysa (uyku/askıya alma) çizelgeyi yeniden kur
                now = time.perf_counter()
                if now - next_due > interval:
                    next_due = now
            except Exception:
                time.sleep(0.05)


def build_click_sender(button):
    if IS_WINDOWS and _user32 is not None:
        if button == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        else:
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

        events = (INPUT * 2)()
        events[0].type = INPUT_MOUSE
        events[0].mi.dwFlags = down_flag
        events[0].mi.dwExtraInfo = INJECT_MARK
        events[1].type = INPUT_MOUSE
        events[1].mi.dwFlags = up_flag
        events[1].mi.dwExtraInfo = INJECT_MARK
        send_input = _user32.SendInput
        size = ctypes.sizeof(INPUT)
        byref = ctypes.byref

        def send():
            # SendInput 0 dönerse giriş kuyruğu o an olayı almadı demektir; tek
            # seferlik tekrar deneme tıklamanın kaybolmasını engeller.
            if send_input(2, byref(events), size) == 0:
                send_input(2, byref(events), size)

        return send

    from pynput.mouse import Button, Controller as MouseController

    controller = MouseController()
    pynput_button = Button.right if button == "right" else Button.left

    def send():
        controller.click(pynput_button)

    return send


class SnapSlider(ctk.CTkSlider):
    """Tam sayı adımlı slider; tıklanan nokta tüm çubuğa yayılır.

    CTkSlider tıklamayı `x / genişlik` oranına çevirir ve en sağdaki piksel
    bile 1.0 vermez; bu yüzden çubuğun en sağına tıklayınca değer 100 yerine
    99'a yuvarlanıyordu (sol uçta da 1 yerine 2 verebiliyordu). Burada iki uç
    tam değerine oturur, aradaki davranış birebir aynı kalır.
    """

    def _clicked(self, event=None):
        if self._state != "normal":
            return
        width = self._current_width
        if not width or width <= 1:
            return
        x = event.x
        if x <= 0:
            ratio = 0.0
        elif x >= width - 1:
            ratio = 1.0
        else:
            ratio = x / width
        self._update_value(self._reverse_widget_scaling(ratio))


# Hızlı Manuel CPS Giriş Penceresi
class CustomCPSDialog(ctk.CTkToplevel):
    def __init__(self, parent, title_text, current_value):
        super().__init__(parent)
        self.result = None

        self.title(_t("cps_title"))
        self.geometry("340x200")
        self.resizable(False, False)
        self.configure(fg_color="#080808")

        self.transient(parent)
        self.grab_set()

        ico_path = logo_file("mouse.ico")
        if ico_path is not None:
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        label = ctk.CTkLabel(self, text=title_text, font=("Segoe UI", 13, "bold"), text_color="#ffffff")
        label.pack(pady=(22, 12))

        self.entry = ctk.CTkEntry(
            self, width=220, height=40,
            font=("Segoe UI Semibold", 15),
            border_color=ACCENT, fg_color="#121212", text_color="#ffffff",
            corner_radius=6
        )
        self.entry.insert(0, str(current_value))
        self.entry.pack(pady=5)
        self.entry.focus()

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(pady=15)

        btn_ok = ctk.CTkButton(
            btn_frame, text=_t("ok"), width=100, height=35,
            fg_color=ACCENT, hover_color=ACCENT_HOVER_SOFT, text_color="#ffffff",
            font=("Segoe UI", 12, "bold"), corner_radius=6,
            command=self.on_ok
        )
        btn_ok.pack(side="left", padx=8)

        btn_cancel = ctk.CTkButton(
            btn_frame, text=_t("cancel"), width=100, height=35,
            fg_color="#181818", hover_color="#222222", text_color="#aaaaaa",
            font=("Segoe UI", 12, "bold"), corner_radius=6,
            command=self.on_cancel
        )
        btn_cancel.pack(side="right", padx=8)

        self.bind("<Return>", lambda e: self.on_ok())
        self.bind("<Escape>", lambda e: self.on_cancel())

        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() // 2) - (self.winfo_width() // 2)
        y = parent.winfo_y() + (parent.winfo_height() // 2) - (self.winfo_height() // 2)
        self.geometry(f"+{x}+{y}")

    def on_ok(self):
        self.result = self.entry.get()
        self.destroy()

    def on_cancel(self):
        self.result = None
        self.destroy()

    def get_input(self):
        self.master.wait_window(self)
        return self.result


# Sosyal medya bağlantıları: (simge, ad, kullanıcı adı, adres)
SOCIAL_LINKS = (
    ("tiktok", "TikTok", "@scalettatr74", "https://www.tiktok.com/@scalettatr74"),
    ("instagram", "Instagram", "@scalettatr", "https://www.instagram.com/scalettatr/"),
    ("youtube", "YouTube", "@scalettatr74", "https://www.youtube.com/@scalettatr74"),
    ("diagram", "Diagram", "vitoscalettatr", "https://diagramm.lovable.app/u/vitoscalettatr"),
)

_SOCIAL_ICONS = {}


def _draw_social_icon(kind):
    """Sosyal medya simgesini (ince beyaz çizgi) PIL ile çizer.

    Gömülü görsel/base64 yoktur: simgeler kodla çizilir, yalnızca Ayarlar ilk
    açıldığında (milisaniyeler) ve bir kez; sonra bellekte hazır tutulur.
    192 px'te çizilip 66 px'e küçültülür (kenarlar yumuşak, DPI'da net).
    """
    from PIL import ImageDraw

    size = 192
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = (244, 244, 244, 255)

    if kind == "tiktok":      # müzik notası
        d.ellipse((44, 112, 104, 166), fill=c)
        d.rounded_rectangle((92, 30, 107, 140), 7, fill=c)
        d.line([(100, 36), (122, 38), (141, 50), (152, 70), (147, 94)], fill=c, width=15, joint="curve")
        d.ellipse((140, 86, 155, 101), fill=c)
    elif kind == "instagram":  # kamera
        d.rounded_rectangle((24, 24, 168, 168), 44, outline=c, width=14)
        d.ellipse((64, 64, 128, 128), outline=c, width=14)
        d.ellipse((124, 46, 146, 68), fill=c)
    elif kind == "youtube":    # oynat düğmeli ekran
        d.rounded_rectangle((14, 38, 178, 154), 36, outline=c, width=14)
        d.polygon([(78, 68), (78, 124), (128, 96)], fill=c)
    else:                      # diagram: iki kutu + dirsek bağlantı
        d.rounded_rectangle((22, 22, 90, 90), 16, outline=c, width=13)
        d.rounded_rectangle((102, 102, 170, 170), 16, outline=c, width=13)
        d.line([(56, 90), (56, 136), (102, 136)], fill=c, width=13, joint="curve")
    return img.resize((66, 66), Image.LANCZOS)


def _social_icon(kind):
    """Simgenin CTkImage'ını döndürür (ilk kullanımda çizilir, sonra önbellekten)."""
    icon = _SOCIAL_ICONS.get(kind)
    if icon is None:
        try:
            pil = _draw_social_icon(kind)
            icon = ctk.CTkImage(light_image=pil, dark_image=pil, size=(22, 22))
        except Exception:
            icon = False  # çizilemezse simgesiz devam (çökme yok)
        _SOCIAL_ICONS[kind] = icon
    return icon or None


def open_url_async(url):
    """Adresi varsayılan tarayıcıda YENİ SEKMEDE açar.

    Ayrı thread'de çalışır: tarayıcı yavaş açılsa bile arayüz donmaz (webbrowser
    modülü de ancak ilk tıklamada yüklenir, açılışa maliyeti yok).
    """
    def _go():
        try:
            import webbrowser
            webbrowser.open_new_tab(url)
        except Exception:
            pass

    threading.Thread(target=_go, daemon=True, name="OpenURL").start()


# Ayarlar Paneli (uygulamanın koyu temasıyla açılan ayrı pencere)
class SettingsPanel(ctk.CTkToplevel):
    WIDTH = 480

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._i18n = []            # (widget, metin anahtarı): dil değişince güncellenir
        self._status_key = None
        self._last_link_click = 0.0

        self.title(_t("settings_win"))
        self.geometry(f"{self.WIDTH}x640")  # tahmin; içerik ölçülünce düzeltilir
        self.resizable(False, False)
        self.configure(fg_color="#080808")

        self.transient(app)
        self.grab_set()

        ico_path = logo_file("mouse.ico")
        if ico_path is not None:
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=22, pady=(20, 0))
        self._reg(ctk.CTkLabel(header, text=_t("settings_title"), font=("Segoe UI Semibold", 18, "bold"), text_color="#ffffff"),
                  "settings_title").pack(side="left")
        sub_row = ctk.CTkFrame(self, fg_color="transparent")
        sub_row.pack(pady=(3, 14))
        ctk.CTkLabel(sub_row, text="Quick Clicker", font=("Segoe UI", 10), text_color="#8a8a8a").pack(side="left")
        ctk.CTkLabel(sub_row, text=f" {APP_VERSION}", font=("Segoe UI", 12, "bold"), text_color=ACCENT_TEXT).pack(side="left")

        # Dil seçimi (Türkçe / English): anında uygulanır
        lang_box = ctk.CTkFrame(self, fg_color="#121212", corner_radius=8)
        lang_box.pack(fill="x", padx=22)
        self._reg(ctk.CTkLabel(lang_box, text=_t("lang_label"), font=("Segoe UI", 10, "bold"), text_color="#666666"),
                  "lang_label").pack(anchor="w", padx=14, pady=(10, 6))
        seg = ctk.CTkFrame(lang_box, fg_color="#0d0d0d", corner_radius=8)
        seg.pack(fill="x", padx=14, pady=(0, 12))
        self.btn_lang_tr = ctk.CTkButton(
            seg, text="Türkçe", height=34, corner_radius=6, font=("Segoe UI", 12, "bold"),
            command=lambda: self._pick_language("tr")
        )
        self.btn_lang_tr.pack(side="left", expand=True, fill="x", padx=(3, 1), pady=3)
        self.btn_lang_en = ctk.CTkButton(
            seg, text="English", height=34, corner_radius=6, font=("Segoe UI", 12, "bold"),
            command=lambda: self._pick_language("en")
        )
        self.btn_lang_en.pack(side="left", expand=True, fill="x", padx=(1, 3), pady=3)
        self._paint_language_buttons()

        # Ayar dosyasının konumu
        file_box = ctk.CTkFrame(self, fg_color="#121212", corner_radius=8)
        file_box.pack(fill="x", padx=22, pady=(14, 0))
        self._reg(ctk.CTkLabel(file_box, text=_t("file_label"), font=("Segoe UI", 10, "bold"), text_color="#666666"),
                  "file_label").pack(anchor="w", padx=14, pady=(10, 0))
        ctk.CTkLabel(
            file_box, text=CONFIG_FILE, font=("Segoe UI", 10), text_color="#8a8a8a",
            wraplength=400, justify="left"
        ).pack(anchor="w", padx=14, pady=(2, 12))

        # Sıfırlama bölümü
        reset_box = ctk.CTkFrame(self, fg_color="#121212", corner_radius=8)
        reset_box.pack(fill="x", padx=22, pady=(14, 0))
        self._reg(ctk.CTkLabel(reset_box, text=_t("reset_label"), font=("Segoe UI", 10, "bold"), text_color="#666666"),
                  "reset_label").pack(anchor="w", padx=14, pady=(10, 2))
        self._reg(ctk.CTkLabel(reset_box, text=_t("reset_desc"), font=("Segoe UI", 11), text_color="#9a9a9a"),
                  "reset_desc").pack(anchor="w", padx=14, pady=(0, 10))

        self.btn_reset = ctk.CTkButton(
            reset_box, text=_t("reset_btn"),
            fg_color="#141414", hover_color=ACCENT_DARK_HOVER,
            border_width=1, border_color=ACCENT, text_color=ACCENT_TEXT,
            font=("Segoe UI", 12, "bold"), height=40, corner_radius=6,
            command=self.on_reset
        )
        self.btn_reset.pack(fill="x", padx=14, pady=(0, 8))
        self._reg(self.btn_reset, "reset_btn")

        self.lbl_status = ctk.CTkLabel(reset_box, text="", font=("Segoe UI", 10, "bold"), text_color="#ffffff", height=16)
        self.lbl_status.pack(pady=(0, 8))

        self._build_social()

        # Kapatma: sağ üstteki X (veya Esc) yeterli, ayrı "KAPAT" butonu yok
        self.bind("<Escape>", lambda e: self.destroy())

        # Yükseklik içeriğe göre (CTk geometry mantıksal px ister: ölçeğe bölünür)
        self.update_idletasks()
        try:
            scale = float(self._get_window_scaling())
        except Exception:
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        req_h = self.winfo_reqheight()
        if req_h > 1:
            self.geometry(f"{self.WIDTH}x{int(round(req_h / scale))}")
        w_px = int(round(self.WIDTH * scale))
        h_px = req_h if req_h > 1 else int(round(640 * scale))
        try:
            x = app.winfo_x() + (app.winfo_width() // 2) - (w_px // 2)
            y = app.winfo_y() + (app.winfo_height() // 2) - (h_px // 2)
            x = max(0, min(x, self.winfo_screenwidth() - w_px))
            y = max(0, min(y, self.winfo_screenheight() - h_px - 40))
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass
        self.focus_force()

    def _reg(self, widget, key):
        """Dil değişince metni güncellenecek öğeyi kaydeder (öğeyi geri verir)."""
        self._i18n.append((widget, key))
        return widget

    # -- Sosyal medya -------------------------------------------------------
    def _build_social(self):
        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(fill="x", padx=22, pady=(18, 20))
        self._reg(ctk.CTkLabel(wrap, text=_t("social_title"), font=("Segoe UI Semibold", 17, "bold"), text_color="#ffffff"),
                  "social_title").pack(anchor="w")
        self._reg(ctk.CTkLabel(wrap, text=_t("social_sub"), font=("Segoe UI", 10), text_color="#8a8a8a"),
                  "social_sub").pack(anchor="w", pady=(1, 10))

        grid = ctk.CTkFrame(wrap, fg_color="transparent")
        grid.pack(fill="x")
        grid.grid_columnconfigure(0, weight=1, uniform="sosyal")
        grid.grid_columnconfigure(1, weight=1, uniform="sosyal")
        for i, (kind, name, handle, url) in enumerate(SOCIAL_LINKS):
            row, col = divmod(i, 2)
            card = self._make_social_card(grid, kind, name, handle, url)
            card.grid(row=row, column=col, sticky="nsew",
                      padx=(0, 5) if col == 0 else (5, 0),
                      pady=(0, 10) if row == 0 else 0)

    def _make_social_card(self, parent, kind, name, handle, url):
        """Tek bir kart: simge kutusu + ad + kullanıcı adı; tıklayınca bağlantı açılır."""
        card_bg, card_border = "#0b0b0b", "#1e1e1e"
        card = ctk.CTkFrame(parent, fg_color=card_bg, border_width=1, border_color=card_border, corner_radius=14)
        card.grid_columnconfigure(1, weight=1)

        icon = ctk.CTkLabel(
            card, text="", image=_social_icon(kind), width=38, height=38,
            fg_color="#141414", corner_radius=10, cursor="hand2"
        )
        icon.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=11)
        name_lbl = ctk.CTkLabel(card, text=name, font=("Segoe UI Semibold", 12, "bold"),
                                text_color="#ffffff", height=18, anchor="w", cursor="hand2")
        name_lbl.grid(row=0, column=1, sticky="sw", padx=(0, 8), pady=(11, 0))
        handle_lbl = ctk.CTkLabel(card, text=handle, font=("Segoe UI", 10),
                                  text_color="#7a7a7a", height=16, anchor="w", cursor="hand2")
        handle_lbl.grid(row=1, column=1, sticky="nw", padx=(0, 8), pady=(0, 11))

        state = {"on": False}

        def set_hover(on):
            if state["on"] == on:
                return
            state["on"] = on
            try:
                card.configure(fg_color="#101010" if on else card_bg,
                               border_color=ACCENT if on else card_border)
            except Exception:
                pass

        def pointer_inside():
            try:
                px, py = card.winfo_pointerxy()
                x0, y0 = card.winfo_rootx(), card.winfo_rooty()
                return x0 <= px < x0 + card.winfo_width() and y0 <= py < y0 + card.winfo_height()
            except Exception:
                return False

        def on_enter(_e=None):
            set_hover(True)

        def on_leave(_e=None):
            # Fare karttan kartın içindeki bir öğeye geçtiyse hover kapanmaz (titreme yok)
            if not pointer_inside():
                set_hover(False)

        def on_click(_e=None):
            self._open_link(url)

        for w in (card, icon, name_lbl, handle_lbl):
            w.bind("<Enter>", on_enter)
            w.bind("<Leave>", on_leave)
            w.bind("<Button-1>", on_click)
        return card

    def _open_link(self, url):
        # Art arda hızlı tıklamada birden fazla sekme açılmasın
        now = time.monotonic()
        if now - self._last_link_click < 0.8:
            return
        self._last_link_click = now
        open_url_async(url)

    # -- Dil ----------------------------------------------------------------
    def _paint_language_buttons(self):
        is_tr = getattr(self.app, "language", "tr") != "en"
        on = dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff")
        off = dict(fg_color="transparent", hover_color="#1a1a1a", text_color="#777777")
        self.btn_lang_tr.configure(**(on if is_tr else off))
        self.btn_lang_en.configure(**(off if is_tr else on))

    def _pick_language(self, code):
        self.app.set_language(code)  # ana pencereyi günceller, bu paneli de çağırır
        self._paint_language_buttons()

    def apply_language(self):
        """Ana uygulama dili değiştirdiğinde bu panelin metinlerini günceller."""
        for widget, key in self._i18n:
            try:
                widget.configure(text=_t(key))
            except Exception:
                pass
        if self._status_key:
            try:
                self.lbl_status.configure(text=_t(self._status_key))
            except Exception:
                pass
        try:
            self.title(_t("settings_win"))
        except Exception:
            pass
        self._paint_language_buttons()

    def on_reset(self):
        self.app.reset_settings_to_defaults()
        self._status_key = "reset_done"
        self.lbl_status.configure(text=_t("reset_done"))


# Ana Uygulama (Maksimum Akıcılık ve Sıfır Donma)
class QuickClicker(ctk.CTk):
    def __init__(self):
        super().__init__()

        # pynput ve görseller dosyanın en başında (customtkinter import'undan
        # önce) arka planda hazırlanmaya başladı; burada yeniden başlatılmaz.

        self.load_settings()

        self.title("Quick Clicker")
        # DİKKAT: "480 x 860" (boşluklu) geçersiz bir geometry metnidir; Tk bunu
        # sessizce yok sayıyordu. Yükseklik, arayüz kurulduktan sonra içeriğe
        # göre (aşağıda) ayarlanır.
        # Başlangıç yüksekliği içeriğin gerçek yüksekliğidir; 860 verilince
        # pencere önce yanlış boyutta yerleşiyor, sonra yeniden düzenleniyordu
        # (bir tam yerleşim turu fazladan ~100 ms). Aşağıdaki son ölçüm yine
        # içeriğe göre düzeltir.
        self.geometry("480x738")
        self.resizable(False, False)
        self.configure(fg_color="#080808")

        self.set_window_icon()

        self.left_clicking = False
        self.right_clicking = False
        self.listening_for_left = False
        self.listening_for_right = False
        self.tray_icon = None
        self.tray_menu = None
        self._tray_last_click = 0.0
        self._tray_menu_pending = False
        # Tepsi thread'inden Tk'ya doğrudan dokunmak yasak (RuntimeError:
        # "main thread is not in main loop"); tıklamalar kuyruğa bırakılır.
        self._tray_queue = queue.Queue()
        # Kanca/dinleyici thread'lerinden gelen arayüz işleri (tuş atama) da
        # kuyruğa bırakılır; widget'lar yalnızca ana thread'de güncellenir.
        self._ui_queue = queue.Queue()
        self._polling = False
        # Tuş auto-repeat'ini ayırt etmek için son basılma zamanları
        self._key_repeat = {}
        self.mouse_hook = None
        # Basılı tut güvencesi: tetiğin sanal tuş kodu ve nöbetçi zamanlayıcısı.
        # Bırakma olayı herhangi bir sebeple kaçarsa (odak kaybı, kanca zaman
        # aşımı, uyku/uyanma) tıklama tuş bırakılınca yine de durur.
        self._left_vk = None
        self._right_vk = None
        self._hold_guard = None

        # Ayar yazımı: slider sürüklenirken disk yorulmasın diye debounce
        self._settings_lock = threading.Lock()
        self._settings_dirty = False
        self._settings_wakeup = threading.Event()
        threading.Thread(target=self._settings_writer, daemon=True).start()

        # Eski ayar dosyasındaki sürüm damgası güncellensin (diğer ayarlar korunur)
        if self.config.get("Ayarlar", "surum", fallback="") != APP_VERSION:
            self.save_settings()

        self.load_images()
        self.setup_ui()

        # Pencere yüksekliği içeriğe göre verilir: altta boş siyah alan kalmasın.
        # (Sabit 860 px yükseklik, içerik 668 px olduğu için altta ~190 px boş
        #  siyah alan bırakıyordu.)
        self.update_idletasks()
        # Küçük ekranda pencere taşmasın: gerekirse fare görseli biraz küçülür
        self._fit_mouse_to_screen()
        self._mouse_src = None  # hazır kaynak artık gerekmiyor (RAM)
        icerik_h = self.winfo_reqheight()
        self.geometry(f"480x{icerik_h}")
        # Son kapatıldığı yerde; kayıt yoksa ekranın tam ortasında aç
        self._place_window(icerik_h)

        # Anında Kapanma ve Küçültme Protokolü
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.bind("<Unmap>", self.check_minimize)

        # Motorlar/dinleyiciler pencere görünmeden başlar: açılış anında basılan
        # tuş kaçmaz (pynput arka planda önceden yüklendiği için ek gecikme yok).
        # Tıklama zamanlaması: Python çöp toplayıcısının (GC) duraklamaları
        # düşük CPS'te bile tek tıklamayı ~10 ms kaydırabiliyordu. Açılışta
        # mevcut nesneler kalıcı nesle taşınır; toplayıcı bunları bir daha
        # taramaz, duraklamalar kısalır (bellek etkisi yok, nesneler zaten canlı).
        try:
            import gc
            gc.freeze()
        except Exception:
            pass

        self.left_engine = None
        self.right_engine = None
        self._start_backend()

        # Çok yoğun sistemde görsel henüz çözülmediyse pencere beklemedi: hazır
        # olunca yerine konur (normalde hiç gerekmez).
        if self._mouse_swap_pending:
            self.after(30, self._swap_mouse_image_when_ready)
        # Açılış bittikten sonra RAM bir kez kırpılır
        self._trim_memory_later(2000)

    # -- Pencere konumu -----------------------------------------------------
    def _virtual_screen(self):
        """Tüm ekranların sanal dikdörtgenini verir (çoklu monitör desteği)."""
        if IS_WINDOWS:
            try:
                u = ctypes.windll.user32
                vx = u.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
                vy = u.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
                vw = u.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
                vh = u.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
                if vw > 0 and vh > 0:
                    return vx, vy, vw, vh
            except Exception:
                pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()

    def _place_window(self, height=None):
        """Pencereyi en son kapatıldığı yere koyar; kayıt yoksa ekranın ortasına."""
        try:
            # Pencere sabit boyutludur (480 x içerik yüksekliği). winfo_height
            # yerleşim tamamlanmadan önceki değeri verebildiği için hedef boyut
            # çağırandan alınır; aksi halde ortalama yukarı kayıyordu.
            w = 480
            h = height if height and height > 1 else self.winfo_reqheight()
            if h <= 1:
                h = 668
            vx, vy, vw, vh = self._virtual_screen()
            x = getattr(self, "_win_x", None)
            y = getattr(self, "_win_y", None)
            if x is not None and y is not None:
                # Pencere büyük ölçüde ekran dışında kaldıysa (monitör değişti)
                # konumu yok say ve ortala; başlık çubuğu erişilemez kalmasın.
                if (x + w > vx + 40 and x < vx + vw - 40 and
                        y + 30 >= vy and y < vy + vh - 30):
                    self.geometry(f"+{x}+{y}")
                    return
            self.geometry(f"+{vx + max(0, (vw - w) // 2)}+{vy + max(0, (vh - h) // 2)}")
        except Exception:
            pass

    def _remember_position(self):
        """Kapanmadan önceki pencere konumunu ayarlara yazılacak şekilde saklar."""
        try:
            if self.state() == "withdrawn":
                return
            self._win_x = int(self.winfo_x())
            self._win_y = int(self.winfo_y())
        except Exception:
            pass

    def _save_on_close(self):
        """Kapanışta konum dahil ayarları hemen diske yazar.

        flush_settings() yalnızca "değişiklik var" işareti konmuşsa yazıyor;
        kapanışta bu işaret konmadığı için konum kaydedilmiyordu.
        """
        self._remember_position()
        try:
            with self._settings_lock:
                self._settings_dirty = True
        except Exception:
            pass
        self.flush_settings()

    def _trim_memory_later(self, delay_ms):
        """Belirtilen süre sonra çalışma kümesini kırpar (ayrı thread'de)."""
        def _go():
            threading.Thread(target=trim_memory, daemon=True, name="TrimMemory").start()

        try:
            self.after(delay_ms, _go)
        except Exception:
            pass

    # -- Ayar dosyası -------------------------------------------------------
    def _saved_coord(self, sec, key):
        """Ayar dosyasındaki pencere koordinatını okur (yok/geçersizse None)."""
        try:
            raw = (self.config.get(sec, key, fallback="") or "").strip()
            return int(raw) if raw else None
        except Exception:
            return None

    def load_settings(self):
        migrate_old_config()
        try:
            os.makedirs(APP_DATA_DIR, exist_ok=True)
        except Exception:
            pass

        self.config = configparser.ConfigParser()
        loaded = False
        if os.path.exists(CONFIG_FILE):
            try:
                self.config.read(CONFIG_FILE, encoding="utf-8")
                loaded = True
            except Exception:
                # Bozuk / yarım kalmış ayar dosyası açılışı çökertmesin:
                # varsayılanlarla devam edilir ve dosya yeniden yazılır.
                self.config = configparser.ConfigParser()
        if not loaded:
            self.config["Ayarlar"] = {
                "surum": APP_VERSION,
                # İlk açılış (ayarlar.ini yok): Windows dili Türkçe ise Türkçe, değilse English
                "dil": "turkce" if detect_system_language() == "tr" else "ingilizce",
                "mod": "basili_tut",
                "sol_aktif": "aktif",
                "sag_aktif": "aktif",
                "sol_tus": "f6",
                "sag_tus": "f7",
                "sol_cps": "10",
                "sag_cps": "10",
                "sol_hizlanma": "100",
                "sag_hizlanma": "100"
            }
            try:
                self._atomic_write_config()
            except Exception:
                pass

        # Dil: kayıtlı değer geçerlidir (eski sürümler "turkce" yazıyordu); yeni
        # dosyada yukarıda Windows diline göre yazıldı.
        try:
            sec_dil = "Ayarlar" if "Ayarlar" in self.config else "Settings"
            self.language = _parse_language(self.config.get(sec_dil, "dil", fallback=""), "tr")
        except Exception:
            self.language = detect_system_language()
        _LANG[0] = self.language

        try:
            sec = "Ayarlar" if "Ayarlar" in self.config else "Settings"
            mode_val = self.config.get(sec, "mod", fallback="basili_tut")
            self.mode = "HOLD" if mode_val in ["basili_tut", "HOLD"] else "TOGGLE"

            left_en_val = self.config.get(sec, "sol_aktif", fallback="aktif")
            self.left_enabled = True if left_en_val in ["aktif", "True", "true"] else False

            right_en_val = self.config.get(sec, "sag_aktif", fallback="aktif")
            self.right_enabled = True if right_en_val in ["aktif", "True", "true"] else False

            # Tuş boş kalmışsa (atanmamış görünüyorsa) varsayılana dön: aksi halde uygulama hiç tıklamaz
            self.left_key = (self.config.get(sec, "sol_tus", fallback="f6") or "f6").strip() or "f6"
            self.right_key = (self.config.get(sec, "sag_tus", fallback="f7") or "f7").strip() or "f7"
            self.left_cps = min(100, max(1, self.config.getint(sec, "sol_cps", fallback=10)))
            self.right_cps = min(100, max(1, self.config.getint(sec, "sag_cps", fallback=10)))
            self.left_accel = min(100, max(1, self.config.getint(sec, "sol_hizlanma", fallback=100)))
            self.right_accel = min(100, max(1, self.config.getint(sec, "sag_hizlanma", fallback=100)))

            # Pencere konumu: yalnızca daha önce kaydedilmişse kullanılır
            self._win_x = self._saved_coord(sec, "pencere_x")
            self._win_y = self._saved_coord(sec, "pencere_y")
        except Exception:
            self.mode = "HOLD"
            self.left_enabled = True
            self.right_enabled = True
            self.left_key = "f6"
            self.right_key = "f7"
            self.left_cps = 10
            self.right_cps = 10
            self.left_accel = 100
            self.right_accel = 100
            self._win_x = None
            self._win_y = None

    def _settings_snapshot(self):
        mode_val = "basili_tut" if self.mode == "HOLD" else "bas_birak"
        left_val = "aktif" if self.left_enabled else "devre_disi"
        right_val = "aktif" if self.right_enabled else "devre_disi"
        return {
            "surum": APP_VERSION,
            "dil": "ingilizce" if getattr(self, "language", "tr") == "en" else "turkce",
            "mod": mode_val,
            "sol_aktif": left_val,
            "sag_aktif": right_val,
            "sol_tus": str(self.left_key),
            "sag_tus": str(self.right_key),
            "sol_cps": str(self.left_cps),
            "sag_cps": str(self.right_cps),
            "sol_hizlanma": str(self.left_accel),
            "sag_hizlanma": str(self.right_accel),
            "pencere_x": "" if getattr(self, "_win_x", None) is None else str(self._win_x),
            "pencere_y": "" if getattr(self, "_win_y", None) is None else str(self._win_y),
        }

    def _atomic_write_config(self):
        """Ayarları önce geçici dosyaya yazıp yerine koyar.

        Yazım sırasında süreç kapansa (os._exit), elektrik kesilse ya da disk
        dolsa ayarlar.ini yarım/boş kalmaz: eski dosya ya olduğu gibi durur ya
        da yenisi tam olarak yerine geçer.
        """
        tmp = CONFIG_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                self.config.write(f)
            os.replace(tmp, CONFIG_FILE)
        except Exception:
            # Geçici dosya/yer değiştirme olmadı (kilitli dosya vb.): doğrudan yaz
            try:
                os.remove(tmp)
            except Exception:
                pass
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                self.config.write(f)

    def _write_settings(self):
        try:
            data = self._settings_snapshot()
            self.config["Ayarlar"] = data
            os.makedirs(APP_DATA_DIR, exist_ok=True)
            # Aynı anda iki thread yazarsa dosya bozulmasın
            with self._settings_lock:
                self._atomic_write_config()
        except Exception:
            pass

    def save_settings(self):
        with self._settings_lock:
            self._settings_dirty = True
        self._settings_wakeup.set()

    def flush_settings(self):
        with self._settings_lock:
            dirty = self._settings_dirty
            self._settings_dirty = False
        if dirty:
            self._write_settings()

    def _settings_writer(self):
        while True:
            self._settings_wakeup.wait()
            # Hızlı değişimler tek yazımda birleşsin
            while self._settings_wakeup.is_set():
                self._settings_wakeup.clear()
                time.sleep(0.15)
            self.flush_settings()

    # -- Arka plan (pencere göründükten sonra) ------------------------------
    def _start_backend(self):
        """Motorlar, kanca ve dinleyiciler.

        ANA THREAD'DE PYNPUT IMPORT'U YOK: pynput'un yüklenmesi (~100-200 ms)
        pencere çizilmeden önce beklenmiyordu; klavye dinleyicisi kendi
        thread'inde kurulur, pencere anında görünür.
        """
        # Tam zamanlamalı tıklama motorları (tuş başına bir thread)
        self.left_engine = ClickEngine(lambda: self.left_cps, lambda: self.left_accel, build_click_sender("left"))
        self.right_engine = ClickEngine(lambda: self.right_cps, lambda: self.right_accel, build_click_sender("right"))
        self.left_engine.start()
        self.right_engine.start()

        # Basılı tut güvencesi (kendi thread'i; Tk'ya dokunmaz)
        self._hold_guard = HoldGuard(self)
        self._hold_guard.start()

        # Dinleyiciler hazır olmadan basılmış tuş varsa durumu hemen uygula
        if self.left_clicking:
            self.left_engine.restart_ramp()
            self.left_engine.active.set()
        if self.right_clicking:
            self.right_engine.restart_ramp()
            self.right_engine.active.set()

        # Klavye dinleyicisi arka planda kurulur (ana thread bloklanmaz)
        self.kb_listener = None
        threading.Thread(target=self._start_keyboard_listener, daemon=True, name="KeyListener").start()

        # Fare: Windows'ta doğrudan Win32 kancası kullanılır. Böylece motorun
        # ürettiği tıklamalar geri besleme yapmaz ve fare hareketi Python'a
        # uğramaz (pynput'un fare kancası bu yüzden kurulmuyor).
        self.mouse_listener = None
        if IS_WINDOWS:
            self.mouse_hook = MouseHook(self._on_mouse_event)
            self.mouse_hook.start()
            self.mouse_hook.ready.wait(0.5)
            if not self.mouse_hook.ok:
                self.mouse_hook = None
        if self.mouse_hook is None:
            from pynput.mouse import Listener as MouseListener
            self.mouse_listener = MouseListener(on_click=self.on_mouse_click)
            self.mouse_listener.start()

        # Tepsi/arayüz kuyruğunu ana thread'de boşaltan hafif döngü
        self._ensure_poller()

    def _start_keyboard_listener(self):
        """Klavye dinleyicisini kurar (pynput yalnızca burada yüklenir).

        DİKKAT: pynput'un parametresi `on_release`, `on_key_release` değil.
        Yanlış ad sessizce yok sayılıyor ve tuş bırakılması hiç
        bildirilmiyordu; bu yüzden Basılı Tut modu, tuşu bıraktıktan sonra da
        tıklamaya devam ediyordu (Bas Bırak gibi).
        """
        try:
            from pynput.keyboard import Listener as KeyboardListener
            listener = KeyboardListener(on_press=self.on_key_press, on_release=self.on_key_release)
            listener.start()
            self.kb_listener = listener
            # Yoğun sistemde tuş olayı geç işlenirse Windows kancayı kaldırabilir
            boost_thread_by_id(getattr(listener, "native_id", None))
        except Exception:
            self.kb_listener = None

    # -- Görseller ----------------------------------------------------------
    def set_window_icon(self):
        """Pencere ikonu: Logos/mouse.ico (çok boyutlu; başlık çubuğu + görev çubuğu)."""
        ico_path = logo_file("mouse.ico")
        if ico_path is not None:
            try:
                self.iconbitmap(ico_path)
                return
            except Exception:
                pass
        # ICO yüklenemezse PNG ile dene (Tk 8.6 PhotoImage PNG okur)
        png_path = logo_file("mouse.png")
        if png_path is not None:
            try:
                self._icon_photo = tk.PhotoImage(file=png_path)
                self.iconphoto(True, self._icon_photo)
            except Exception:
                pass

    def load_image_from_path(self, filename, size):
        img_path = logo_path(filename)
        try:
            img = Image.open(img_path)
            img.load()
            return ctk.CTkImage(light_image=img, dark_image=img, size=size)
        except Exception:
            # Dosya yok ya da uyumsuz/bozuk: boş görsel (uygulama açılmaya devam eder)
            blank = Image.new("RGBA", size, (0, 0, 0, 0))
            return ctk.CTkImage(light_image=blank, dark_image=blank, size=size)

    def _mouse_display_size(self, src):
        """Görselin en/boy oranını koruyarak sığdırma kutusundaki boyutu (mantıksal px)."""
        max_w = MOUSE_IMAGE_MAX_SIZE[0]
        max_h = getattr(self, "_mouse_max_h", MOUSE_IMAGE_MAX_SIZE[1])
        f = min(max_w / src.width, max_h / src.height)
        return max(1, int(round(src.width * f))), max(1, int(round(src.height * f)))

    def _make_mouse_image(self, src):
        """Fare görselini, oranını koruyarak ve ekranın GERÇEK ölçeğinde hazırlar.

        CTkImage kaynak boyutu çizim boyutuna eşitse çizimde yeniden ölçekleme
        yapmaz; ayrıca yüksek DPI'da (%125/%150) küçültülmüş görseli büyütüp
        bulanıklaştırmak yerine hazır kaynaktan tek seferde küçültülür.
        """
        try:
            scale = float(self._get_window_scaling())
        except Exception:
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        w, h = self._mouse_display_size(src)
        px = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
        if src.size != px:
            src = _resize(src, px)
        self._mouse_disp_h = h
        return ctk.CTkImage(light_image=src, dark_image=src, size=(w, h))

    def _placeholder_image(self):
        """Görsel yokken/hazır değilken şeffaf yer tutucu (yükseklik aynı kalır)."""
        h = getattr(self, "_mouse_max_h", MOUSE_IMAGE_MAX_SIZE[1])
        w = max(1, int(round(h * 0.58)))
        blank = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
        self._mouse_disp_h = h
        return ctk.CTkImage(light_image=blank, dark_image=blank, size=(w, h))

    def load_images(self):
        # Görsel dosyanın başından beri arka planda hazırlanıyor: burada disk
        # okuma/PNG çözme yok; pencere kurulana kadar çoktan hazırdır.
        self._mouse_swap_pending = False
        self._mouse_src = None
        self._mouse_max_h = MOUSE_IMAGE_MAX_SIZE[1]
        img = _MOUSE_IMAGE[0]
        if img is None and not _MOUSE_IMAGE_READY.is_set():
            # Çok yoğun sistemde bile kopya çözme yapılmaz; hazır olunca gelir
            _MOUSE_IMAGE_READY.wait(1.0)
            img = _MOUSE_IMAGE[0]
        if img is None and _MOUSE_IMAGE_READY.is_set():
            # Arka plan hazırlığı başarısız olduysa bir kez doğrudan dene
            # (dosya yoksa/bozuksa uygulama yine açılır, görsel boş kalır)
            try:
                path = logo_file("mouse.png")
                if path is not None:
                    img, _ = _prepare_mouse_source(path)
            except Exception:
                img = None
        if img is not None:
            self._mouse_src = img
            self.mouse_img = self._make_mouse_image(img)
            _MOUSE_IMAGE[0] = None  # genel kopya artık gerekmiyor
            return
        # Görsel yok ya da hâlâ hazırlanıyor: şeffaf yer tutucu, yerleşim değişmez
        self.mouse_img = self._placeholder_image()
        self._mouse_swap_pending = not _MOUSE_IMAGE_READY.is_set()

    def _fit_mouse_to_screen(self):
        """Küçük ekranda pencere ekrandan taşmasın: gerekirse görsel küçülür.

        Normalde (1080p vb.) hiçbir şey yapmaz. Görsel en fazla
        MOUSE_IMAGE_MIN_HEIGHT'a (eski boyuna) kadar küçülür.
        """
        try:
            scale = float(self._get_window_scaling())
        except Exception:
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        try:
            # 84 px: başlık çubuğu + görev çubuğu payı (DPI ile büyür)
            limit = self.winfo_screenheight() - int(84 * max(scale, 1.0))
            excess = self.winfo_reqheight() - limit
        except Exception:
            return
        if excess <= 0:
            return
        cur_h = getattr(self, "_mouse_disp_h", None) or MOUSE_IMAGE_MAX_SIZE[1]
        new_h = max(MOUSE_IMAGE_MIN_HEIGHT, cur_h - (int(excess / scale) + 1))
        if new_h >= cur_h:
            return
        self._mouse_max_h = new_h
        try:
            if self._mouse_src is not None:
                self.mouse_img = self._make_mouse_image(self._mouse_src)
            else:
                self.mouse_img = self._placeholder_image()
            self.mouse_label.configure(image=self.mouse_img)
            self.update_idletasks()
        except Exception:
            pass

    def _swap_mouse_image_when_ready(self):
        """Yer tutucuyu, arka planda çözülen gerçek görselle değiştirir."""
        if not self._mouse_swap_pending:
            return
        if not _MOUSE_IMAGE_READY.is_set():
            self.after(30, self._swap_mouse_image_when_ready)
            return
        self._mouse_swap_pending = False
        img = _MOUSE_IMAGE[0]
        if img is None:
            return
        try:
            self.mouse_img = self._make_mouse_image(img)
            self.mouse_label.configure(image=self.mouse_img)
        except Exception:
            pass
        _MOUSE_IMAGE[0] = None

    def setup_ui(self):
        header_container = ctk.CTkFrame(self, fg_color="transparent")
        header_container.pack(fill="x", padx=25, pady=(25, 2))
        # Başlığı TAM ortalamak için üç sütun: iki yan sütun EŞİT genişlikte
        # (uniform), ortadaki sütun başlığın kendi genişliğinde. Sağdaki ayarlar
        # düğmesi yer kaplasa bile başlık pencerenin tam ortasında kalır
        # (eskiden düğmenin payı kadar sola kayıyordu).
        header_container.grid_columnconfigure(0, weight=1, uniform="baslik")
        header_container.grid_columnconfigure(1, weight=0)
        header_container.grid_columnconfigure(2, weight=1, uniform="baslik")

        header_frame = ctk.CTkFrame(header_container, fg_color="transparent")
        header_frame.grid(row=0, column=1)

        title_label = ctk.CTkLabel(header_frame, text="QUICK ", font=("Segoe UI Semibold", 22, "bold"), text_color=ACCENT)
        title_label.pack(side="left")

        title_sub = ctk.CTkLabel(header_frame, text="CLICKER", font=("Segoe UI Semibold", 22, "bold"), text_color="#ffffff")
        title_sub.pack(side="left")

        # Sağ üst köşe: bağış butonu (solda) + ayarlar tuşu (sağda) yan yana.
        # İkisi tek çerçevede, başlığın sağındaki sütunda durur; sütun genişliği
        # yine sol sütunla eşit (uniform) olduğu için başlık TAM ortada kalır.
        right_group = ctk.CTkFrame(header_container, fg_color="transparent")
        right_group.grid(row=0, column=2, sticky="e", pady=(2, 0))

        # Bağış butonu: tıklanınca adres varsayılan tarayıcıda YENİ SEKMEDE açılır
        # (open_url_async ayrı thread'de çalışır, arayüz donmaz; webbrowser modülü
        # ancak ilk tıklamada yüklenir, açılışa maliyeti yok). Renk: ACCENT (#3a3aff).
        self.btn_donate = ctk.CTkButton(
            right_group, text=_t("donate"), width=76, height=34,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            text_color="#ffffff", font=("Segoe UI", 10, "bold"),
            corner_radius=8, command=lambda: open_url_async(DONATE_URL)
        )
        self.btn_donate.pack(side="left", padx=(0, 6))

        # Sağ üstteki ayarlar tuşu (sadece dişli simgesi): ayrı ayarlar panelini açar
        self.btn_settings = ctk.CTkButton(
            right_group, text="⚙", width=34, height=34,
            fg_color="#121212", hover_color="#1f1f1f",
            border_width=1, border_color="#2a2a2a",
            text_color=ACCENT, font=("Segoe UI", 17),
            corner_radius=8, command=self.open_settings_panel
        )
        self.btn_settings.pack(side="left")

        # Sürüm Etiketi
        self.version_label = ctk.CTkLabel(self, text=APP_VERSION, font=("Segoe UI", 13, "bold"), text_color="#c9c9c9")
        self.version_label.pack(pady=(0, 15))

        # Mod Seçimi
        mode_frame = ctk.CTkFrame(self, fg_color="#121212", corner_radius=8, border_width=0)
        mode_frame.pack(padx=30, fill="x", pady=6)

        is_hold = (self.mode == "HOLD")
        self.btn_hold = ctk.CTkButton(
            mode_frame, text=_t("hold"),
            fg_color=ACCENT if is_hold else "transparent",
            hover_color=ACCENT_HOVER if is_hold else "#1a1a1a",
            text_color="#ffffff" if is_hold else "#777777",
            font=("Segoe UI", 12, "bold"), height=42, corner_radius=6,
            command=lambda: self.set_mode("HOLD")
        )
        self.btn_hold.pack(side="left", expand=True, fill="both", padx=3, pady=3)

        self.btn_toggle = ctk.CTkButton(
            mode_frame, text=_t("toggle"),
            fg_color=ACCENT if not is_hold else "transparent",
            hover_color=ACCENT_HOVER if not is_hold else "#1a1a1a",
            text_color="#ffffff" if not is_hold else "#777777",
            font=("Segoe UI", 12, "bold"), height=42, corner_radius=6,
            command=lambda: self.set_mode("TOGGLE")
        )
        self.btn_toggle.pack(side="right", expand=True, fill="both", padx=3, pady=3)

        # Switch Paneli
        switch_frame = ctk.CTkFrame(self, fg_color="transparent")
        switch_frame.pack(fill="x", padx=45, pady=18)

        self.sw_left = ctk.CTkSwitch(
            switch_frame, text=_t("left_click"), progress_color=ACCENT,
            button_color="#ffffff", button_hover_color="#dddddd",
            font=("Segoe UI", 12, "bold"), command=self.update_switches
        )
        self.sw_left.pack(side="left")
        if self.left_enabled: self.sw_left.select()
        else: self.sw_left.deselect()

        self.sw_right = ctk.CTkSwitch(
            switch_frame, text=_t("right_click"), progress_color=ACCENT,
            button_color="#ffffff", button_hover_color="#dddddd",
            font=("Segoe UI", 12, "bold"), command=self.update_switches
        )
        self.sw_right.pack(side="right")
        if self.right_enabled: self.sw_right.select()
        else: self.sw_right.deselect()

        self.mouse_label = ctk.CTkLabel(self, text="", image=self.mouse_img)
        self.mouse_label.pack(pady=10)

        # Tuş Atama Paneli
        # NOT: İki sütun pack ile değil grid ile kurulur. Pack, sığmayan
        # genişlikte kutuları sırayla küçülttüğü için sol kart sağdan geniş
        # kalıyordu (yamuk görünüm). uniform="kart" iki sütunu birebir eşit yapar.
        keys_frame = ctk.CTkFrame(self, fg_color="transparent")
        keys_frame.pack(fill="x", padx=30, pady=10)
        keys_frame.grid_columnconfigure(0, weight=1, uniform="kart")
        keys_frame.grid_columnconfigure(1, weight=1, uniform="kart")

        left_key_box = ctk.CTkFrame(keys_frame, fg_color="#121212", corner_radius=8, border_width=0)
        left_key_box.grid(row=0, column=0, sticky="nsew", padx=6, pady=0)
        self.lbl_left_key_title = ctk.CTkLabel(left_key_box, text=_t("left_key_title"), font=("Segoe UI", 11, "bold"), text_color="#666666")
        self.lbl_left_key_title.pack(pady=(10, 2))

        display_left_key = self._key_text(self.left_key)
        self.btn_left_key = ctk.CTkButton(
            left_key_box, text=display_left_key, fg_color="#1a1a1a", hover_color="#252525",
            font=("Segoe UI Semibold", 13), height=40, corner_radius=6, command=self.listen_left_key
        )
        self.btn_left_key.pack(padx=12, pady=(0, 10), fill="x")

        right_key_box = ctk.CTkFrame(keys_frame, fg_color="#121212", corner_radius=8, border_width=0)
        right_key_box.grid(row=0, column=1, sticky="nsew", padx=6, pady=0)
        self.lbl_right_key_title = ctk.CTkLabel(right_key_box, text=_t("right_key_title"), font=("Segoe UI", 11, "bold"), text_color="#666666")
        self.lbl_right_key_title.pack(pady=(10, 2))

        display_right_key = self._key_text(self.right_key)
        self.btn_right_key = ctk.CTkButton(
            right_key_box, text=display_right_key, fg_color="#1a1a1a", hover_color="#252525",
            font=("Segoe UI Semibold", 13), height=40, corner_radius=6, command=self.listen_right_key
        )
        self.btn_right_key.pack(padx=12, pady=(0, 10), fill="x")

        # CPS Paneli (100 CPS Sınırı)
        cps_frame = ctk.CTkFrame(self, fg_color="transparent")
        cps_frame.pack(fill="x", padx=30, pady=10)
        cps_frame.grid_columnconfigure(0, weight=1, uniform="kart")
        cps_frame.grid_columnconfigure(1, weight=1, uniform="kart")

        left_cps_box = ctk.CTkFrame(cps_frame, fg_color="#121212", corner_radius=8, border_width=0)
        left_cps_box.grid(row=0, column=0, sticky="nsew", padx=6, pady=0)
        self.lbl_left_cps_title = ctk.CTkLabel(left_cps_box, text=_t("left_cps"), font=("Segoe UI", 11, "bold"), text_color="#666666")
        self.lbl_left_cps_title.pack(pady=(8, 0))

        self.lbl_left_cps = ctk.CTkLabel(left_cps_box, text=str(self.left_cps), font=("Segoe UI Semibold", 22, "bold"), text_color=ACCENT, cursor="hand2")
        self.lbl_left_cps.pack(pady=0)
        self.lbl_left_cps.bind("<Button-1>", lambda e: self.open_cps_input_dialog("left"))

        # width=150: istenen genişlik 480 px'lik pencereye sığsın, iki sütun
        # eşit bölüşsün (slider yine fill="x" ile kartın tamamını kaplar)
        self.slider_left_cps = SnapSlider(
            left_cps_box, from_=1, to=100, number_of_steps=99, width=150,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER_SOFT, progress_color=ACCENT,
            command=self.update_left_cps
        )
        self.slider_left_cps.set(self.left_cps)
        self.slider_left_cps.pack(padx=14, pady=(0, 6), fill="x")

        # Hızlanma çubuğu: tıklama başladığında hedef CPS'e ne kadar sürede ulaşılacağı
        accel_row_left = ctk.CTkFrame(left_cps_box, fg_color="transparent")
        accel_row_left.pack(fill="x", padx=14)
        self.lbl_left_accel_title = ctk.CTkLabel(accel_row_left, text=_t("accel"), font=("Segoe UI", 10, "bold"), text_color="#666666")
        self.lbl_left_accel_title.pack(side="left")
        self.lbl_left_accel = ctk.CTkLabel(accel_row_left, text=f"%{self.left_accel}", font=("Segoe UI", 10, "bold"), text_color=ACCENT)
        self.lbl_left_accel.pack(side="right")

        # Renkler CPS barıyla birebir aynı olmalı (eski barların kırmızısı)
        self.slider_left_accel = SnapSlider(
            left_cps_box, from_=1, to=100, number_of_steps=99, width=150,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER_SOFT, progress_color=ACCENT,
            command=self.update_left_accel
        )
        self.slider_left_accel.set(self.left_accel)
        self.slider_left_accel.pack(padx=14, pady=(0, 10), fill="x")

        right_cps_box = ctk.CTkFrame(cps_frame, fg_color="#121212", corner_radius=8, border_width=0)
        right_cps_box.grid(row=0, column=1, sticky="nsew", padx=6, pady=0)
        self.lbl_right_cps_title = ctk.CTkLabel(right_cps_box, text=_t("right_cps"), font=("Segoe UI", 11, "bold"), text_color="#666666")
        self.lbl_right_cps_title.pack(pady=(8, 0))

        self.lbl_right_cps = ctk.CTkLabel(right_cps_box, text=str(self.right_cps), font=("Segoe UI Semibold", 22, "bold"), text_color=ACCENT, cursor="hand2")
        self.lbl_right_cps.pack(pady=0)
        self.lbl_right_cps.bind("<Button-1>", lambda e: self.open_cps_input_dialog("right"))

        self.slider_right_cps = SnapSlider(
            right_cps_box, from_=1, to=100, number_of_steps=99, width=150,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER_SOFT, progress_color=ACCENT,
            command=self.update_right_cps
        )
        self.slider_right_cps.set(self.right_cps)
        self.slider_right_cps.pack(padx=14, pady=(0, 6), fill="x")

        # Hızlanma çubuğu (sağ): düşük değer = yavaş yükselme, 100 = anında hedef hız
        accel_row_right = ctk.CTkFrame(right_cps_box, fg_color="transparent")
        accel_row_right.pack(fill="x", padx=14)
        self.lbl_right_accel_title = ctk.CTkLabel(accel_row_right, text=_t("accel"), font=("Segoe UI", 10, "bold"), text_color="#666666")
        self.lbl_right_accel_title.pack(side="left")
        self.lbl_right_accel = ctk.CTkLabel(accel_row_right, text=f"%{self.right_accel}", font=("Segoe UI", 10, "bold"), text_color=ACCENT)
        self.lbl_right_accel.pack(side="right")

        self.slider_right_accel = SnapSlider(
            right_cps_box, from_=1, to=100, number_of_steps=99, width=150,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER_SOFT, progress_color=ACCENT,
            command=self.update_right_accel
        )
        self.slider_right_accel.set(self.right_accel)
        self.slider_right_accel.pack(padx=14, pady=(0, 10), fill="x")

        # Dil değişince metni güncellenecek öğeler (yeniden kurulum gerekmez)
        self._i18n = [
            (self.btn_hold, "hold"), (self.btn_toggle, "toggle"),
            (self.sw_left, "left_click"), (self.sw_right, "right_click"),
            (self.lbl_left_key_title, "left_key_title"), (self.lbl_right_key_title, "right_key_title"),
            (self.lbl_left_cps_title, "left_cps"), (self.lbl_right_cps_title, "right_cps"),
            (self.lbl_left_accel_title, "accel"), (self.lbl_right_accel_title, "accel"),
            (self.btn_donate, "donate"),
        ]

    def check_minimize(self, event):
        if self.state() != 'iconic':
            return
        # Sıra önemli: önce tepsi ikonu kurulur, sonra pencere gizlenir. Tersi
        # durumda ikon kurulamazsa (pystray yok/bozuk) pencere görünmez kalıyor
        # ve uygulamaya ulaşmanın hiçbir yolu olmuyordu.
        if self.show_tray_icon():
            self._remember_position()
            self.save_settings()
            self.withdraw()
            # Pencere gizlendi: arayüze ait bellek sisteme geri verilir
            self._trim_memory_later(400)
        else:
            self.deiconify()

    def open_official_website(self, icon=None, item=None):
        import webbrowser
        webbrowser.open("https://quick-clicker.turkomen74.workers.dev/")

    def show_tray_icon(self):
        """Tepsi ikonunu kurar. Kurulamazsa False döner (pencere gizlenmez)."""
        if self.tray_icon is not None:
            return True

        self._ensure_poller()
        try:
            TrayIcon = tray_icon_class()
            # Tepsi ikonu açılışta arka planda hazırlandı: diskten okuma yok
            image = _TRAY_IMAGE[0]
            if image is None:
                try:
                    image = _open_rgba(logo_path("mouse.ico"), TRAY_IMAGE_SIZE)
                except Exception:
                    # Logo yok/uyumsuz: tepsi ikonu için düz kırmızı kare (çökme yok)
                    image = Image.new("RGB", (64, 64), ACCENT)

            # Menü artık işletim sistemi değil, uygulamanın kendi koyu temasıyla çiziliyor.
            if IS_WINDOWS:
                icon = TrayIcon(
                    "QuickClicker",
                    image,
                    f"Quick Clicker {APP_VERSION}",
                    None,
                    on_single_click=self._tray_single_click,
                    on_double_click=self._tray_double_click,
                    on_right_click=self._tray_right_click
                )
            else:
                import pystray
                icon = TrayIcon(
                    "QuickClicker",
                    image,
                    f"Quick Clicker {APP_VERSION}",
                    pystray.Menu(
                        pystray.MenuItem(_t("tray_back"), self.restore_from_tray),
                        pystray.MenuItem(_t("tray_site"), self.open_official_website),
                        pystray.MenuItem(_t("tray_quit"), self.quit_app_completely)
                    )
                )
        except Exception:
            # pystray kurulamadı/eksik: sessizce vazgeç, pencere görünür kalsın
            self.tray_icon = None
            return False

        self.tray_icon = icon
        try:
            threading.Thread(target=icon.run, daemon=True).start()
        except Exception:
            self.tray_icon = None
            return False
        return True

    # -- Tepsi tıklaması: tek tık menü, çift tık arayüz ---------------------
    def _tray_click(self, kind):
        # Tepsi thread'inden çağrılır: sadece kuyruğa yaz, Tk'ya dokunma.
        try:
            self._tray_queue.put(kind)
        except Exception:
            pass

    def _ensure_poller(self):
        """Kuyruk döngüsünü (yeniden) başlatır; boştayken kendini durdurur."""
        if self._polling:
            return
        self._polling = True
        self.after(50, self._poll_events)

    def _poll_events(self):
        try:
            while True:
                kind = self._tray_queue.get_nowait()
                if kind == "single":
                    self._handle_tray_single()
                elif kind == "double":
                    self._handle_tray_double()
                elif kind == "right":
                    self._handle_tray_right()
        except queue.Empty:
            pass
        except Exception:
            pass

        try:
            while True:
                self._apply_ui_message(self._ui_queue.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            pass

        # Sadece gerektiğinde dön: pencere görünürken hiç uyanmaz. Tuş atama
        # sırasında hızlı (50 ms); yalnızca tepsideyken seyrek (100 ms): saniyede
        # uyanma sayısı yarıya iner, tepsi tıklaması yine anlık hissedilir.
        if self.listening_for_left or self.listening_for_right:
            self.after(50, self._poll_events)
        elif self.tray_icon is not None:
            self.after(100, self._poll_events)
        else:
            self._polling = False

    def _apply_ui_message(self, msg):
        """Dinleyici thread'inden gelen tuş atamasını ana thread'de uygular."""
        try:
            kind = msg[0]
        except Exception:
            return
        if kind != "bind":
            return
        side, name = msg[1], msg[2]
        text = name.upper() if name else _t("unset")
        if side == "left":
            self.left_key = name
            self._left_vk = _MOUSE_VK.get(name)
            self.btn_left_key.configure(text=text, fg_color="#1a1a1a")
            # Tetik değişti: eski tuşun bırakılması artık gelmeyeceği için durdur
            self.set_left_clicking(False)
        else:
            self.right_key = name
            self._right_vk = _MOUSE_VK.get(name)
            self.btn_right_key.configure(text=text, fg_color="#1a1a1a")
            self.set_right_clicking(False)
        self.save_settings()

    def _tray_single_click(self, icon=None, item=None):
        self._tray_click("single")

    def _tray_double_click(self, icon=None, item=None):
        self._tray_click("double")

    def _tray_right_click(self, icon=None, item=None):
        self._tray_click("right")

    def _handle_tray_single(self):
        now = time.monotonic()
        # İki tık arası süre kısaysa çift tık say (bazı sistemler ayrı olay göndermez)
        if now - self._tray_last_click < 0.35:
            self._handle_tray_double()
            return
        self._tray_last_click = now
        self._tray_menu_pending = True
        self.after(230, self._open_tray_menu_if_pending)

    def _handle_tray_double(self):
        self._tray_last_click = 0.0
        self._tray_menu_pending = False
        self.close_tray_menu()
        self.restore_from_tray()

    def _handle_tray_right(self):
        self._tray_last_click = 0.0
        self._tray_menu_pending = False
        self.show_tray_menu()

    def _open_tray_menu_if_pending(self):
        if self._tray_menu_pending:
            self._tray_menu_pending = False
            self.show_tray_menu()

    def show_tray_menu(self):
        self.close_tray_menu()

        cx, cy = self.winfo_pointerxy()

        menu = tk.Toplevel(self)
        menu.overrideredirect(True)
        menu.attributes("-topmost", True)
        menu.configure(bg="#2a2a2a")  # 1px ince kenarlık
        self.tray_menu = menu

        body = tk.Frame(menu, bg="#0d0d0d")
        body.pack(fill="both", expand=True, padx=1, pady=1)

        def add_item(text, command, danger=False):
            row = tk.Frame(body, bg="#0d0d0d", cursor="hand2")
            row.pack(fill="x")
            lbl = tk.Label(
                row, text=text, bg="#0d0d0d",
                fg=ACCENT_TEXT if danger else "#e8e8e8",
                font=("Segoe UI", 10), anchor="w", padx=16, pady=9
            )
            lbl.pack(fill="x")

            def on_enter(_e=None):
                hover = ACCENT_DARK_HOVER if danger else "#1c1c1c"
                row.configure(bg=hover)
                lbl.configure(bg=hover)

            def on_leave(_e=None):
                row.configure(bg="#0d0d0d")
                lbl.configure(bg="#0d0d0d")

            def on_click(_e=None):
                self.close_tray_menu()
                command()

            for w in (row, lbl):
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)
                w.bind("<ButtonPress-1>", lambda e: "break")
                w.bind("<ButtonRelease-1>", on_click)

        add_item(_t("tray_back"), self.restore_from_tray)
        add_item(_t("tray_site"), self.open_official_website)
        tk.Frame(body, bg="#242424", height=1).pack(fill="x", padx=10, pady=4)
        add_item(_t("tray_quit"), self.quit_app_completely, danger=True)

        menu.update_idletasks()
        genislik = max(menu.winfo_reqwidth(), 210)
        yukseklik = menu.winfo_reqheight()

        x = cx - genislik
        y = cy - yukseklik - 10
        ekran_w = menu.winfo_screenwidth()
        ekran_h = menu.winfo_screenheight()
        x = max(0, min(x, ekran_w - genislik))
        y = max(0, min(y, ekran_h - yukseklik))
        menu.geometry(f"{genislik}x{yukseklik}+{x}+{y}")

        menu.bind("<Escape>", lambda e: self.close_tray_menu())
        # Boş alana (gövdeye) tıklamak menüyü kapatır. Bu binding Toplevel'e
        # bağlanırsa satırlardan gelen basışlar da buraya düşüyor ve menü
        # satırın kendi tıklaması çalışmadan basış anında yok oluyordu.
        body.bind("<Button-1>", lambda e: self.close_tray_menu())
        # Menü, uygulamanın kendi penceresine/başka bir pencereye geçilince kapanır.
        menu.bind("<FocusOut>", lambda e: self.close_tray_menu())
        try:
            menu.grab_set()
            menu.focus_force()
        except Exception:
            pass

    def close_tray_menu(self):
        menu = self.tray_menu
        if menu is None:
            return
        self.tray_menu = None
        try:
            menu.grab_release()
        except Exception:
            pass
        try:
            menu.destroy()
        except Exception:
            pass

    def restore_from_tray(self, icon=None, item=None):
        self.close_tray_menu()
        if self.tray_icon:
            self.tray_icon.stop()
            self.tray_icon = None
        self.after(0, self.deiconify)
        self.after(0, lambda: self.state('normal'))
        self.after(0, self.lift)

    def quit_app_completely(self, icon=None, item=None):
        self.close_tray_menu()
        if self.tray_icon:
            self.tray_icon.stop()
        if self.mouse_hook is not None:
            self.mouse_hook.stop()
        self._save_on_close()
        os._exit(0)

    def quit_app(self):
        self._save_on_close()
        self.close_tray_menu()
        if self.tray_icon:
            self.tray_icon.stop()
        if self.mouse_hook is not None:
            self.mouse_hook.stop()
        self.destroy()
        os._exit(0)

    def open_cps_input_dialog(self, side):
        title_text = _t("cps_prompt_left") if side == "left" else _t("cps_prompt_right")
        current_val = self.left_cps if side == "left" else self.right_cps

        dialog = CustomCPSDialog(self, title_text, current_val)
        val_str = dialog.get_input()

        if val_str is not None:
            try:
                val = int(val_str)
                if val < 1: val = 1
                elif val > 100: val = 100

                if side == "left":
                    self.left_cps = val
                    self.slider_left_cps.set(val)
                    self.lbl_left_cps.configure(text=str(val))
                else:
                    self.right_cps = val
                    self.slider_right_cps.set(val)
                    self.lbl_right_cps.configure(text=str(val))
                self.save_settings()
            except ValueError:
                pass

    def open_settings_panel(self):
        panel = getattr(self, "_settings_panel", None)
        if panel is not None:
            try:
                if panel.winfo_exists():
                    panel.deiconify()
                    panel.lift()
                    panel.focus_force()
                    return
            except Exception:
                pass
        self._settings_panel = SettingsPanel(self)

    def reset_settings_to_defaults(self):
        """Varsayılanlara döndür: anında uygulanır ve hemen diske yazılır."""
        self.listening_for_left = False
        self.listening_for_right = False

        self.left_key = "f6"
        self.right_key = "f7"
        self.left_cps = 10
        self.right_cps = 10
        self.left_accel = 100
        self.right_accel = 100

        # Arayüzü anında güncelle
        self.btn_left_key.configure(text="F6", fg_color="#1a1a1a")
        self.btn_right_key.configure(text="F7", fg_color="#1a1a1a")
        self.slider_left_cps.set(self.left_cps)
        self.lbl_left_cps.configure(text=str(self.left_cps))
        self.slider_right_cps.set(self.right_cps)
        self.lbl_right_cps.configure(text=str(self.right_cps))
        self.slider_left_accel.set(self.left_accel)
        self.lbl_left_accel.configure(text=f"%{self.left_accel}")
        self.slider_right_accel.set(self.right_accel)
        self.lbl_right_accel.configure(text=f"%{self.right_accel}")
        self.set_mode("HOLD")

        # Çalışan tıklamayı durdur (mod "Basılı Tut" olduğu için tuş bırakılmasını bekleme)
        self.set_left_clicking(False)
        self.set_right_clicking(False)

        # Beklemeden hemen kaydet
        self.flush_settings()

    # -- Dil ----------------------------------------------------------------
    def _key_text(self, key_name, listening=False):
        """Tuş düğmesinde görünen metin (dinleme / atanmadı / tuş adı)."""
        if listening:
            return _t("press_key")
        return str(key_name).upper() if key_name else _t("unset")

    def set_language(self, code):
        """Dili anında değiştirir: arayüz yeniden kurulmaz, yalnızca metinler güncellenir."""
        code = "en" if code == "en" else "tr"
        if code == getattr(self, "language", "tr"):
            return
        self.language = code
        _LANG[0] = code
        self.apply_language()
        self.save_settings()

    def apply_language(self):
        for widget, key in getattr(self, "_i18n", ()):
            try:
                widget.configure(text=_t(key))
            except Exception:
                pass
        try:
            self.btn_left_key.configure(text=self._key_text(self.left_key, self.listening_for_left))
            self.btn_right_key.configure(text=self._key_text(self.right_key, self.listening_for_right))
        except Exception:
            pass
        panel = getattr(self, "_settings_panel", None)
        if panel is not None:
            try:
                if panel.winfo_exists():
                    panel.apply_language()
            except Exception:
                pass

    def set_mode(self, mode):
        self.mode = mode
        if mode == "HOLD":
            self.btn_hold.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff")
            self.btn_toggle.configure(fg_color="transparent", hover_color="#1a1a1a", text_color="#777777")
        else:
            self.btn_toggle.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff")
            self.btn_hold.configure(fg_color="transparent", hover_color="#1a1a1a", text_color="#777777")
        # Mod değişirken çalışan tıklama durdurulur: HOLD'dan çıkınca tuş
        # bırakılması artık beklenmediği için tıklama sonsuza kadar sürerdi.
        self.set_left_clicking(False)
        self.set_right_clicking(False)
        self.save_settings()

    def update_switches(self):
        self.left_enabled = bool(self.sw_left.get())
        self.right_enabled = bool(self.sw_right.get())
        if not self.left_enabled:
            self.set_left_clicking(False)
        if not self.right_enabled:
            self.set_right_clicking(False)
        self.save_settings()

    # Slider sürüklenirken gelen ondalık değer yuvarlanır (int() 9.99'u 9
    # yapıyordu: çubuk 10'dayken etiket ve tıklama hızı 9 kalıyordu). Ayrıca
    # değer değişmediyse etiket/kayıt boşuna elden geçirilmez.
    def update_left_cps(self, val):
        value = max(1, min(100, int(round(val))))
        if value == self.left_cps:
            return
        self.left_cps = value
        self.lbl_left_cps.configure(text=str(value))
        self.save_settings()

    def update_right_cps(self, val):
        value = max(1, min(100, int(round(val))))
        if value == self.right_cps:
            return
        self.right_cps = value
        self.lbl_right_cps.configure(text=str(value))
        self.save_settings()

    def update_left_accel(self, val):
        value = max(1, min(100, int(round(val))))
        if value == self.left_accel:
            return
        self.left_accel = value
        self.lbl_left_accel.configure(text=f"%{value}")
        self.save_settings()

    def update_right_accel(self, val):
        value = max(1, min(100, int(round(val))))
        if value == self.right_accel:
            return
        self.right_accel = value
        self.lbl_right_accel.configure(text=f"%{value}")
        self.save_settings()

    def listen_left_key(self):
        self.listening_for_left = True
        self.btn_left_key.configure(text=_t("press_key"), fg_color=ACCENT)
        self._ensure_poller()

    def listen_right_key(self):
        self.listening_for_right = True
        self.btn_right_key.configure(text=_t("press_key"), fg_color=ACCENT)
        self._ensure_poller()

    def _parse_key(self, key):
        Key, KeyCode = _key_types()
        if isinstance(key, KeyCode):
            return str(key.char).lower() if key.char else str(key)
        elif isinstance(key, Key):
            return key.name.lower()
        return str(key).lower()

    def _parse_mouse_button(self, button):
        return str(button).replace("Button.", "").lower()

    # Tıklama durumunu motorla senkron tutan tek nokta
    def set_left_clicking(self, value):
        value = bool(value) and self.left_enabled
        if value == self.left_clicking:
            # Durum zaten aynı: kanca thread'i boşuna motor uyandırmasın
            return
        self.left_clicking = value
        engine = self.left_engine
        if engine is not None:
            if value:
                engine.restart_ramp()
                engine.active.set()
            else:
                engine.deactivate()
        if value:
            self._ensure_hold_watch()

    def set_right_clicking(self, value):
        value = bool(value) and self.right_enabled
        if value == self.right_clicking:
            # Durum zaten aynı: kanca thread'i boşuna motor uyandırmasın
            return
        self.right_clicking = value
        engine = self.right_engine
        if engine is not None:
            if value:
                engine.restart_ramp()
                engine.active.set()
            else:
                engine.deactivate()
        if value:
            self._ensure_hold_watch()

    # -- Basılı tut güvencesi ----------------------------------------------
    def _ensure_hold_watch(self):
        """Nöbetçiyi uyandırır (Tk'ya dokunmaz; her thread'den güvenli)."""
        guard = self._hold_guard
        if guard is not None:
            guard.notify()

    @staticmethod
    def _watchable_vk(vk):
        return vk is not None and vk not in (0x01, 0x02, 0x04, 0x05, 0x06)

    def on_key_press(self, key):
        key_str = self._parse_key(key)

        if self.listening_for_left or self.listening_for_right:
            side = "left" if self.listening_for_left else "right"
            self.listening_for_left = False
            self.listening_for_right = False
            # Widget'lar ana thread'de güncellenir (kanca thread'inden Tk'ya dokunmak yasak)
            self._ui_queue.put(("bind", side, "" if key_str == "esc" else key_str))
            return

        if not key_str or self._is_repeat(key_str):
            return

        if key_str == self.left_key and self.left_enabled:
            self._left_vk = key_vk(key)
            if self.mode == "HOLD":
                self.set_left_clicking(True)
            else:
                self.set_left_clicking(not self.left_clicking)

        if key_str == self.right_key and self.right_enabled:
            self._right_vk = key_vk(key)
            if self.mode == "HOLD":
                self.set_right_clicking(True)
            else:
                self.set_right_clicking(not self.right_clicking)

    def on_key_release(self, key):
        key_str = self._parse_key(key)
        self._key_repeat.pop(key_str, None)
        if self.mode == "HOLD":
            if key_str and key_str == self.left_key:
                self.set_left_clicking(False)
            if key_str and key_str == self.right_key:
                self.set_right_clicking(False)

    def _is_repeat(self, key_str, hold=0.30):
        """Tuşu basılı tutunca gelen auto-repeat olaylarını ayırt eder.

        Aksi halde "bas bırak" modunda tuşu basılı tutmak tıklamayı saniyede
        onlarca kez açıp kapatıyordu. Bırakılması kaçarsa 0,3 sn sonra kendini
        toparlar (tuş kilitli kalmaz).
        """
        now = time.monotonic()
        last = self._key_repeat.get(key_str)
        self._key_repeat[key_str] = now
        return last is not None and (now - last) < hold

    def on_mouse_click(self, x, y, button, pressed):
        """pynput fare dinleyicisi (yalnızca Windows dışında kullanılır)."""
        self._on_mouse_event(self._parse_mouse_button(button), pressed)

    def _on_mouse_event(self, name, pressed):
        """Gerçek fare tuşu olayı (kanca thread'inden çağrılır).

        Buraya yalnızca kullanıcının kendi tıklamaları gelir; motorun
        SendInput ile ürettiği olaylar kancada elenir.
        """
        if self.listening_for_left or self.listening_for_right:
            if not pressed:
                return
            side = "left" if self.listening_for_left else "right"
            self.listening_for_left = False
            self.listening_for_right = False
            self._ui_queue.put(("bind", side, name))
            return

        if self.mode == "HOLD":
            if name == self.left_key and self.left_enabled:
                self._left_vk = _MOUSE_VK.get(name)
                self.set_left_clicking(pressed)
            if name == self.right_key and self.right_enabled:
                self._right_vk = _MOUSE_VK.get(name)
                self.set_right_clicking(pressed)
        elif pressed:
            if name == self.left_key and self.left_enabled:
                self._left_vk = _MOUSE_VK.get(name)
                self.set_left_clicking(not self.left_clicking)
            if name == self.right_key and self.right_enabled:
                self._right_vk = _MOUSE_VK.get(name)
                self.set_right_clicking(not self.right_clicking)


if __name__ == "__main__":
    app = QuickClicker()
    app.mainloop()
