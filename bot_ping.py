# هر ~۶۵ دقیقه، هر حساب تلگرام (TG_SESSION، TG_SESSION_2 ...) یه پیام برای ربات می‌فرسته، منتظر پیام حاوی
# لینک اشتراک (یا کانفیگ) می‌مونه، کانفیگ‌ها رو درمیاره، اسمشون رو عوض می‌کنه و تو Iwana.txt می‌ذاره.
# تنظیمات از Secret ها: BOT_USERNAME, BOT_TEXT (اختیاری: BOT_INTERVAL, NEW_NAME, OUTPUT_FILE, BOT_WAIT).
# BOT_PAUSE        : مقدار true/1/yes => روند گرفتن کانفیگ از ربات متوقف می‌شود (پاک‌سازی و پایش حذف ادامه دارد).
# BOT_DELETE_TEXT  : هر خط یک متن؛ اگر تا BOT_DELETE_MINUTES (پیش‌فرض ۳۰) دقیقه بعد از پیامِ درخواست، پیامی از ربات
#                    شامل یکی از این متن‌ها برسد، کانفیگ‌های همان درخواست از Iwana.txt حذف می‌شوند.
# هر کانفیگ Iwana.txt ۱۸ ساعت بعد از اضافه‌شدن پاک می‌شود.
# زمان‌بندی هر حساب جدا تو KV کلادفلر می‌مونه.
import os, re, sys, json, time, base64, asyncio, random, pathlib, ipaddress, hashlib, urllib.request, urllib.error
from urllib.parse import quote, urlsplit

from lib import api, describe, env, accounts

ROOT = pathlib.Path(__file__).parent

BOT = env("BOT_USERNAME").lstrip("@")
TEXT = env("BOT_TEXT", "/start")
NAME = env("NEW_NAME", "@I_w_a_n_a")
try:
    INTERVAL = max(15, int(env("BOT_INTERVAL", "65"))) * 60
except ValueError:
    INTERVAL = 65 * 60
try:
    WAIT = min(240, max(15, int(env("BOT_WAIT", "60"))))      # حداکثر چند ثانیه منتظر پیام‌های ربات بمونه
except ValueError:
    WAIT = 60
_of = env("OUTPUT_FILE", "Iwana.txt")
if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}\.txt", _of):
    sys.exit("output_file نامعتبره (فقط اسم ساده با پسوند .txt)")
OUTFILE = ROOT / _of
FORCE = env("FORCE") == "true"      # اجرای دستی با تیک force: بدون چک زمان
CAP = 500
IWANA_TTL = 18 * 3600                 # هر کانفیگی که از ربات می‌گیریم ۱۸ ساعت می‌ماند


def truthy(v):
    return str(v).strip().lower() in {"1", "true", "yes", "y", "on", "pause", "paused", "stop", "stopped"}


MAX_JOINS = 5            # حداکثر تعداد جوین خودکار تو هر اجرا برای هر حساب
TME_RE = re.compile(r'(?:https?://)?(?:t|telegram)\.me/(\+[\w-]+|joinchat/[\w-]+|[A-Za-z][\w]{3,31})(?![\w/])', re.I)
NOT_CHANNELS = {"proxy", "socks", "addstickers", "addemoji", "share", "setlanguage", "boost", "iv"}
CHECK_RE = re.compile(r"عضو|بررسی|چک|تایید|تأیید|ادامه|دریافت|join|check|verify|confirm|done|continue|✅|✔", re.I)


def join_targets(text):
    """کانال/گروه‌هایی که ربات برای جوین خواسته (لینک دعوت خصوصی یا یوزرنیم عمومی، تو متن یا دکمه‌ی شیشه‌ای). ربات‌ها رد می‌شن."""
    out = []
    for m in TME_RE.findall(text):
        low = m.lower()
        if low in NOT_CHANNELS or low.endswith("bot") or low == BOT.lower():
            continue
        out.append(m)
    return list(dict.fromkeys(out))


PAUSED = truthy(env("BOT_PAUSE"))      # Secret: BOT_PAUSE=true => گرفتن کانفیگ از ربات متوقف


def norm_text(x):
    return re.sub(r"\s+", " ", x or "").strip().casefold()


DELETE_PHRASES = [norm_text(x) for x in env("BOT_DELETE_TEXT").splitlines() if x.strip()]   # Secret: BOT_DELETE_TEXT
try:
    DELETE_WINDOW = max(1, int(env("BOT_DELETE_MINUTES", "30"))) * 60
except ValueError:
    DELETE_WINDOW = 30 * 60


def revoke_match(text):
    n = norm_text(text)
    return bool(DELETE_PHRASES) and any(p in n for p in DELETE_PHRASES)


def lh(line):
    return hashlib.sha1(line.encode("utf-8")).hexdigest()[:12]

CFG_RE = re.compile(r'(?:vless|vmess|trojan|ss|hysteria2|hy2|tuic)://[^\s<>"\'`]+', re.I)
URL_RE = re.compile(r'https?://[^\s<>"\'`]+', re.I)
SKIP_HOSTS = ("t.me", "telegram.me", "telegram.org", "telegra.ph")
MAX_SUB_URLS = 5
MAX_SUB_BYTES = 2_000_000


def sub_urls(text):
    """لینک‌های اشتراک احتمالی از متن/دکمه‌ی جواب ربات (لینک‌های تلگرام و IP خصوصی رد می‌شن)."""
    out = []
    for u in URL_RE.findall(text):
        u = u.rstrip(".,;)]}»،")
        host = (urlsplit(u).hostname or "").lower()
        if not host or any(host == s or host.endswith("." + s) for s in SKIP_HOSTS):
            continue
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                continue
        except ValueError:
            pass
        out.append(u)
    return list(dict.fromkeys(out))


def fetch_sub(url):
    req = urllib.request.Request(url, headers={"User-Agent": "v2rayNG/1.8.5", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=20) as r:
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


def is_junk(link):
    """ورودی‌های اطلاعاتی پنل‌ها (مثل «حجم باقی‌مانده») که سرور واقعی ندارن."""
    try:
        if link.lower().startswith("vmess://"):
            body = link[8:].split("#")[0]
            host = json.loads(base64.b64decode(body + "=" * (-len(body) % 4)))["add"]
        else:
            host = urlsplit(link).hostname or ""
    except Exception:
        return False
    return str(host).lower() in ("0.0.0.0", "127.0.0.1", "localhost", "::1")


def rename(link):
    link = link.strip().rstrip(".,;)]}»")
    if link.lower().startswith("vmess://"):
        body = link[8:].split("#")[0]
        try:
            j = json.loads(base64.b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
            j["ps"] = NAME
            raw = json.dumps(j, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            return "vmess://" + base64.b64encode(raw).decode()
        except Exception:
            return None
    return link.split("#")[0] + "#" + quote(NAME, safe="")


def due(acc):
    now = time.time()
    return (now - acc.get("last_ok", 0) >= INTERVAL - 90) and (now - acc.get("last_try", 0) >= 900)


def msg_blob(m, text_url_type, labels=False):
    """متن پیام + آدرس لینک‌های متنی + آدرس دکمه‌ها (و با labels=True متن دکمه‌ها)."""
    t = m.raw_text or ""
    for e in (m.entities or []):
        if isinstance(e, text_url_type):
            t += "\n" + e.url
    try:
        for row in (m.buttons or []):
            for b in row:
                if getattr(b, "url", None):
                    t += "\n" + b.url
                if labels and getattr(b, "text", None):
                    t += "\n" + b.text
    except Exception:
        pass
    return t


async def run_account(idx, session, delay):
    """یک حساب: پیام می‌فرسته و تا کانفیگ واقعی نیومده صبر می‌کنه. خطا فقط همین حساب رو متوقف می‌کنه."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.types import MessageEntityTextUrl
    from telethon.tl.functions.channels import JoinChannelRequest
    from telethon.tl.functions.messages import ImportChatInviteRequest
    from telethon.errors import UserAlreadyParticipantError, FloodWaitError

    await asyncio.sleep(delay)             # فاصله بین حساب‌ها تا همه با هم به ربات فشار نیارن
    found, seen, fetched = [], {}, {}      # fetched: لینک اشتراک -> نتیجه (آدرس هیچ‌جا چاپ نمی‌شه)
    joined, joins_done, clicked = set(), 0, set()   # joined: کانال‌های جوین‌شده؛ clicked: پیام‌هایی که دکمه‌ی «بررسی» شون زده شده
    revoked, sent_ts = False, time.time()
    try:
        async with TelegramClient(StringSession(session), int(env("TG_API_ID")), env("TG_API_HASH")) as c:
            peer = await c.get_input_entity(BOT)      # هر بار پیدا می‌شه؛ چیزی از ربات ذخیره نمی‌شه
            sent = await c.send_message(peer, TEXT)
            sent_ts = sent.date.timestamp()
            # پیام اول ممکنه فقط «صبر کن» باشه و لینک تو پیام دوم بیاد؛ پس تا کانفیگ واقعی نیومده صبر می‌کنیم
            for _ in range(max(1, WAIT // 3)):
                await asyncio.sleep(3)
                urls, want, btn_msgs = [], [], []
                async for m in c.iter_messages(peer, min_id=sent.id, limit=10):
                    if m.out:
                        continue
                    t = msg_blob(m, MessageEntityTextUrl)
                    if revoke_match(msg_blob(m, MessageEntityTextUrl, True)):
                        revoked = True                      # ربات خودش اعلام کرده این کانفیگ‌ها معتبر نیستند
                    found += CFG_RE.findall(t)
                    urls += sub_urls(t)
                    want += join_targets(t)
                    if m.buttons:
                        btn_msgs.append(m)
                    seen[m.id] = {"btn": m.reply_markup is not None, "media": m.media is not None,
                                  "schemes": set(s.lower() for s in re.findall(r"([A-Za-z][A-Za-z0-9+.-]{1,12})://", t))}
                for u in list(dict.fromkeys(urls))[:MAX_SUB_URLS]:
                    if u in fetched:
                        continue
                    try:
                        got = links_from_body(await asyncio.to_thread(fetch_sub, u))
                        fetched[u] = f"{len(got)} کانفیگ"
                        found += got
                    except urllib.error.HTTPError as e:
                        fetched[u] = f"HTTP {e.code}"
                    except Exception as e:
                        fetched[u] = f"خطا ({type(e).__name__})"
                if found:
                    break
                todo_join = [w for w in dict.fromkeys(want) if w not in joined][:max(0, MAX_JOINS - joins_done)]
                for w in todo_join:                # ربات جوین کانال خواسته (لینک تو متن یا دکمه‌ی شیشه‌ای)
                    joined.add(w)
                    try:
                        if w.startswith("+") or w.lower().startswith("joinchat/"):
                            await c(ImportChatInviteRequest(w.split("/")[-1].lstrip("+")))
                        else:
                            await c(JoinChannelRequest(await c.get_input_entity(w)))
                        joins_done += 1
                    except UserAlreadyParticipantError:
                        pass
                    except FloodWaitError as e:
                        if e.seconds > 60:
                            break
                        await asyncio.sleep(e.seconds + 1)
                    except Exception:
                        pass
                    await asyncio.sleep(random.uniform(2, 5))
                if todo_join:
                    clicked.clear()                # بعد از جوین، دکمه‌ی «بررسی» باید دوباره زده بشه
                    await asyncio.sleep(3)
                # دکمه‌ی شیشه‌ای callback مثل «✅ عضو شدم»: بعد از جوین (یا اگه از قبل عضو بوده) بزن
                pressed = False
                for bm in btn_msgs:
                    if bm.id in clicked:
                        continue
                    try:
                        rows = bm.buttons or []
                    except Exception:
                        rows = []
                    for row in rows:
                        for b in row:
                            if getattr(b, "data", None) and CHECK_RE.search(getattr(b, "text", "") or ""):
                                clicked.add(bm.id)
                                pressed = True
                                try:
                                    await b.click()
                                except Exception:
                                    pass          # جواب callback ممکنه تایم‌اوت بشه ولی پیام ربات می‌رسه
                                break
                        if bm.id in clicked:
                            break
                    if pressed:
                        break
                if pressed:
                    await asyncio.sleep(2)
                elif todo_join:
                    sent = await c.send_message(peer, TEXT)   # دکمه‌ای برای زدن نبود: دوباره درخواست
                    sent_ts = sent.date.timestamp()
    except Exception as e:
        return {"idx": idx, "error": type(e).__name__}
    return {"idx": idx, "found": [] if revoked else list(dict.fromkeys(found)), "seen": seen, "fetched": list(fetched.values()),
            "revoked": revoked, "sent_ts": sent_ts, "joins": joins_done, "clicks": len(clicked), "mid": max([sent.id, *seen]) if seen else sent.id}


async def run_all(todo):
    jobs = [run_account(i, s, k * random.uniform(5, 15)) for k, (i, s) in enumerate(todo)]
    return await asyncio.gather(*jobs)


def read_out():
    return [l for l in (OUTFILE.read_text(encoding="utf-8").splitlines() if OUTFILE.exists() else []) if l.strip()]


def prune_iwana(state, now=None):
    """کانفیگی که ۱۸ ساعت از اضافه‌شدنش گذشته پاک می‌شود. ساعت هر خط اولین باری که دیده می‌شود شروع می‌شود."""
    now = now or time.time()
    added = state.get("added") or {}
    lines, keep, fresh, removed = read_out(), [], {}, 0
    for l in lines:
        k = lh(l)
        t = added.get(k, now)
        if now - t >= IWANA_TTL:
            removed += 1
            continue
        keep.append(l)
        fresh[k] = t
    changed = removed > 0 or fresh != added
    state["added"] = fresh
    if removed:
        OUTFILE.write_text(("\n".join(keep) + "\n") if keep else "", encoding="utf-8")
        print(f"{removed} کانفیگ قدیمی‌تر از ۱۸ ساعت پاک شد")
    return changed


def remove_hashes(state, hs):
    keep = [l for l in read_out() if lh(l) not in hs]
    n = len(read_out()) - len(keep)
    if n:
        OUTFILE.write_text(("\n".join(keep) + "\n") if keep else "", encoding="utf-8")
    for h in hs:
        (state.get("added") or {}).pop(h, None)
    return n


async def check_account(idx, session, pend, delay):
    """پیام‌های تازهٔ ربات بعد از درخواست ما را می‌خواند؛ اگر متنِ حذف (BOT_DELETE_TEXT) در بازهٔ مجاز آمده باشد hit=True."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.types import MessageEntityTextUrl

    await asyncio.sleep(delay)
    try:
        async with TelegramClient(StringSession(session), int(env("TG_API_ID")), env("TG_API_HASH")) as c:
            peer = await c.get_input_entity(BOT)
            hit, mid, deadline = False, int(pend.get("mid", 0)), pend["t"] + DELETE_WINDOW
            async for m in c.iter_messages(peer, min_id=mid, limit=50):
                if m.out:
                    continue
                mid = max(mid, m.id)
                if m.date.timestamp() > deadline:                       # بعد از ۳۰ دقیقه: دیگر شامل حذف نیست
                    continue
                if revoke_match(msg_blob(m, MessageEntityTextUrl, True)):
                    hit = True
            return {"idx": idx, "hit": hit, "mid": mid}
    except Exception as e:
        return {"idx": idx, "error": type(e).__name__}


async def check_all(items):
    return await asyncio.gather(*[check_account(i, s, p, k * random.uniform(3, 8)) for k, (i, s, p) in enumerate(items)])


def check_pending(state, accs):
    """درخواست‌هایی که هنوز در پنجرهٔ ۳۰ دقیقه‌اند پایش می‌شوند؛ پیام حذف رسید => کانفیگ‌های همان درخواست پاک می‌شوند."""
    now, changed, sess, items = time.time(), False, dict(accs), []
    pend = state.setdefault("pending", {})
    for k, p in list(pend.items()):
        if now > p["t"] + DELETE_WINDOW + 600:                          # پنجره + ۱۰ دقیقه مهلت cron تمام شد
            pend.pop(k)
            changed = True
        elif DELETE_PHRASES and int(k) in sess:
            items.append((int(k), sess[int(k)], p))
    if not items:
        return changed
    for res in asyncio.run(check_all(items)):
        k = str(res["idx"])
        p = pend.get(k)
        if p is None:
            continue
        if "error" in res:
            print(f"حساب {res['idx']}: پایش پیام حذف خطا داد ({res['error']})")
        elif res["hit"]:
            n = remove_hashes(state, set(p.get("h", [])))
            pend.pop(k)
            changed = True
            print(f"حساب {res['idx']}: پیام حذف از ربات رسید؛ {n} کانفیگ همان درخواست حذف شد")
        elif res["mid"] != p.get("mid"):
            p["mid"] = res["mid"]
            changed = True
    return changed


def save_state(state):
    try:
        api("/state", {"name": "bot", "data": state}, 60)
        return True
    except Exception as e:
        print(f"ذخیره‌ی وضعیت شکست خورد: {describe(e)}")
        return False


def main():
    if not BOT:
        print("Secret به اسم BOT_USERNAME تنظیم نشده")
        return
    accs = accounts()
    if not accs:
        print("هیچ Secret ای به اسم TG_SESSION تنظیم نشده")
        return
    try:
        state = api("/state", {"name": "bot"}, 60).get("data") or {}
    except Exception as e:
        print(f"خوندن وضعیت از Worker شکست خورد: {describe(e)}")
        return                                    # بدون وضعیت چیزی نمی‌فرستیم
    if "acc" not in state:                        # مهاجرت از نسخه‌ی تک‌حسابه
        state = {"acc": {"1": {k: state[k] for k in ("last_ok", "last_try") if k in state}}}
    state["acc"] = {k: v for k, v in state["acc"].items() if k in {str(i) for i, _ in accs}}
    state.setdefault("added", {})
    state.setdefault("pending", {})

    changed = prune_iwana(state)                  # ۱۸ ساعت
    changed |= check_pending(state, accs)         # پیام حذف ربات (تا ۳۰ دقیقه بعد از درخواست)
    if PAUSED:
        print("گرفتن کانفیگ از ربات متوقف است (Secret: BOT_PAUSE)؛ فقط پاک‌سازی و پایش حذف انجام شد")
        if changed:
            save_state(state)
        return

    todo = [(i, s) for i, s in accs if FORCE or due(state["acc"].get(str(i), {}))]
    if not todo:
        print(f"هنوز وقت هیچ‌کدوم از {len(accs)} حساب نشده")
        if changed:
            save_state(state)
        return
    now = time.time()
    for i, _ in todo:
        state["acc"].setdefault(str(i), {})["last_try"] = now
    try:
        api("/state", {"name": "bot", "data": state}, 60)
    except Exception as e:
        print(f"ذخیره‌ی وضعیت شکست خورد: {describe(e)}")
        return
    print(f"{len(todo)} حساب از {len(accs)} حساب فعال")

    all_found, got_any, acc_found, acc_meta = [], set(), {}, {}
    for res in asyncio.run(run_all(todo)):
        n = res["idx"]
        if "error" in res:
            print(f"حساب {n}: خطا ({res['error']}) — سشن یا دسترسی رو چک کن")
            continue
        seen = res["seen"]
        if res.get("revoked"):
            print(f"حساب {n}: ربات پیام «حذف» فرستاد؛ کانفیگ‌های این درخواست ذخیره نشد")
        # گزارش بدون افشای محتوا: فقط شمارش و نوع لینک‌ها
        if not seen:
            print(f"حساب {n}: ربات تا {WAIT} ثانیه جواب نداد (ربات رو با این حساب Start کردی؟)")
        else:
            schemes = sorted(set().union(*[v["schemes"] for v in seen.values()]))
            print(f"حساب {n}: {len(seen)} پیام، {sum(v['btn'] for v in seen.values())} با دکمه، "
                  f"{sum(v['media'] for v in seen.values())} با فایل/عکس، نوع لینک‌ها: {schemes or 'هیچ'}")
        if res.get("joins"):
            print(f"حساب {n}: {res['joins']} کانال/گروه به‌خواست ربات جوین شد")
        if res.get("clicks"):
            print(f"حساب {n}: دکمه‌ی تایید عضویت ربات زده شد")
        for k, r in enumerate(res["fetched"], 1):
            print(f"حساب {n}، اشتراک {k}: {r}")
        good = [x for x in res["found"] if not is_junk(x)]
        if len(good) != len(res["found"]):
            print(f"حساب {n}: {len(res['found']) - len(good)} مورد اطلاعاتی (بدون سرور واقعی) حذف شد")
        if good:
            got_any.add(str(n))
            all_found += good
            acc_found[str(n)] = good
            acc_meta[str(n)] = (res["sent_ts"], res["mid"])

    new = [r for r in (rename(x) for x in dict.fromkeys(all_found)) if r]
    if not new:
        print("کانفیگی از هیچ حسابی پیدا نشد")
        if changed:
            save_state(state)
        return
    old = read_out()
    old_set = set(old)
    merged = []
    for l in new + old:                           # تازه‌ترین‌ها بالا
        if l and l not in merged:
            merged.append(l)
    merged = merged[:CAP]
    OUTFILE.write_text("\n".join(merged) + "\n", encoding="utf-8")
    now = time.time()
    for l in merged:                              # ساعت ۱۸ساعته از اولین باری که اضافه می‌شود؛ تکراری‌ها ساعت قبلی‌شان را نگه می‌دارند
        if l not in old_set:
            state["added"][lh(l)] = now
    for k, good in acc_found.items():             # پایش پیام «حذف» ربات تا ۳۰ دقیقه بعد از درخواست
        hs = [lh(r) for r in (rename(x) for x in dict.fromkeys(good)) if r]
        state["pending"][k] = {"t": acc_meta[k][0], "mid": acc_meta[k][1], "h": hs}
    for k in got_any:                             # حساب‌هایی که چیزی نگرفتن، بعد از ۱۵ دقیقه دوباره امتحان می‌شن
        state["acc"][k]["last_ok"] = now
    save_state(state)
    print(f"{len(new)} کانفیگ ذخیره شد (از {len(got_any)} حساب)")


main()
