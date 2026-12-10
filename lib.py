"""کدهای مشترک collect.py و bot_ping.py: ارتباط با Worker، لاگ امن و فهرست حساب‌های تلگرام."""
import os, re, json, base64, hashlib, ipaddress, urllib.request, urllib.error
from urllib.parse import urlsplit

WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
WORKER_KEY = os.environ["WORKER_KEY"]
MAX_ACCOUNTS = 10          # TG_SESSION, TG_SESSION_2 ... TG_SESSION_10


class WorkerError(Exception):
    pass


def describe(e):
    """پیام خطای Worker (امن برای لاگ public) یا فقط نوع خطا."""
    return str(e) if isinstance(e, WorkerError) else type(e).__name__


def env(name, default=""):
    return (os.environ.get(name) or "").strip() or default


def tag(s):
    """شناسه‌ی کوتاه برای لاگ (اسم کانال تو لاگ public چاپ نمی‌شه)."""
    return "#" + hashlib.sha1(s.lower().encode()).hexdigest()[:6]


def api(path, payload, timeout=90):
    req = urllib.request.Request(
        WORKER_URL + path, data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "x-api-key": WORKER_KEY, "user-agent": "iwana-collector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise WorkerError(f"HTTP {e.code} {e.read(200).decode('utf-8', 'ignore').strip()}") from None
    except urllib.error.URLError as e:
        raise WorkerError(f"اتصال به Worker ممکن نیست: {str(e.reason)[:80]}") from None


def accounts():
    """[(شماره, session)] از Secret های TG_SESSION و TG_SESSION_2 تا TG_SESSION_10 (تکراری‌ها حذف می‌شن)."""
    out, seen = [], set()
    for i in range(1, MAX_ACCOUNTS + 1):
        v = env("TG_SESSION" if i == 1 else f"TG_SESSION_{i}")
        if v and v not in seen:
            seen.add(v)
            out.append((i, v))
    return out


# ---------- لینک اشتراک (subscription) ----------
CFG_RE = re.compile(r'(?:vless|vmess|trojan|ss|hysteria2|hy2|tuic)://[^\s<>"\'`]+', re.I)
URL_RE = re.compile(r'https?://[^\s<>"\'`]+', re.I)
# سایت‌هایی که اشتراک نیستند (شبکه‌های اجتماعی، فروشگاه‌ها، خود تلگرام)؛ دانلود نمی‌شوند
SKIP_SUB_HOSTS = ("t.me", "telegram.me", "telegram.org", "telegram.dog", "telegra.ph", "instagram.com", "youtube.com", "youtu.be",
                  "twitter.com", "x.com", "facebook.com", "fb.com", "tiktok.com", "linkedin.com", "wa.me", "whatsapp.com",
                  "discord.com", "discord.gg", "reddit.com", "medium.com", "github.com", "play.google.com", "apps.apple.com",
                  "google.com", "wikipedia.org", "aparat.com", "eitaa.com", "rubika.ir", "bale.ai", "ble.ir")
SKIP_SUB_EXT = (".apk", ".ipa", ".exe", ".zip", ".rar", ".7z", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mp3", ".pdf", ".mkv")
MAX_SUB_BYTES = 2_000_000


def sub_urls(text):
    """لینک‌های احتمالاً-اشتراک از متن/دکمه (لینک‌های شبکه‌های اجتماعی، IP خصوصی و فایل‌های دانلودی رد می‌شوند)."""
    out = []
    for u in URL_RE.findall(text or ""):
        u = u.rstrip(".,;)]}»،")
        sp = urlsplit(u)
        host = (sp.hostname or "").lower()
        if not host or any(host == x or host.endswith("." + x) for x in SKIP_SUB_HOSTS):
            continue
        if sp.path.lower().endswith(SKIP_SUB_EXT):
            continue
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                continue
        except ValueError:
            if host == "localhost" or host.endswith((".local", ".internal")):
                continue
        out.append(u)
    return list(dict.fromkeys(out))


def fetch_sub(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "v2rayNG/1.8.5", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(MAX_SUB_BYTES + 1)
    if len(raw) > MAX_SUB_BYTES:
        raise ValueError("too_large")
    return raw.decode("utf-8", errors="ignore")


def links_from_body(body):
    """اشتراک یا متن ساده‌ست یا base64 (استاندارد/urlsafe)."""
    found = CFG_RE.findall(body)
    if found:
        return found
    compact = re.sub(r"\s+", "", body)
    for fn in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            dec = fn(compact + "=" * (-len(compact) % 4)).decode("utf-8", errors="ignore")
        except Exception:
            continue
        found = CFG_RE.findall(dec)
        if found:
            return found
    return []
