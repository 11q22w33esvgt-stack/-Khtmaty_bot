"""
بوت قناة "ختمة" — ينشر جزءًا من القرآن يوميًا (صور صفحات مصحف المدينة)
مقسّمًا على 5 مرات، بعد كل أذان بـ 5 دقائق بتوقيت القاهرة.

البوت بيصحى كل شوية (من GitHub Actions)، ويشوف:
  - إيه الصلوات اللي دخل وقتها النهارده + 5 دقائق
  - إيه اللي اتنشر فعلًا (من state.json)
  - وينشر اللي فاته بس، فمفيش تكرار ومفيش نسيان.
"""

import calendar
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

# ───────────── الإعدادات ─────────────
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
CHANNEL_ID = os.environ.get("CHANNEL_ID", "")  # مثال: @khatma أو -100xxxxxxxxxx

TZ = ZoneInfo("Africa/Cairo")
CITY, COUNTRY = "Cairo", "Egypt"
CALC_METHOD = 5          # الهيئة المصرية العامة للمساحة
DELAY_MIN = 5            # النشر بعد الأذان بكام دقيقة
CHUNK = 5                # عدد الصور في الألبوم الواحد

# مصدر صور الصفحات: لو فولدر pages/ فيه الصور (001.png ... 604.png) هياخد منه،
# وإلا هينزّلها من الرابط ده ({n} = رقم الصفحة).
PAGES_DIR = Path(__file__).parent / "pages"
PAGE_URL = os.environ.get("PAGE_URL") or "https://quran.ksu.edu.sa/png_big/{n}.png"

STATE_FILE = Path(__file__).parent / "state.json"

PRAYERS = [
    ("Fajr", "الفجر"),
    ("Dhuhr", "الظهر"),
    ("Asr", "العصر"),
    ("Maghrib", "المغرب"),
    ("Isha", "العشاء"),
]

# أول صفحة في كل جزء (مصحف المدينة 604 صفحة)
JUZ_START = [1, 22, 42, 62, 82, 102, 122, 142, 162, 182,
             201, 222, 242, 262, 282, 302, 322, 342, 362, 382,
             402, 422, 442, 462, 482, 502, 522, 542, 562, 582]
TOTAL_PAGES = 604

JUZ_NAMES = ["الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع",
             "الثامن", "التاسع", "العاشر", "الحادي عشر", "الثاني عشر", "الثالث عشر",
             "الرابع عشر", "الخامس عشر", "السادس عشر", "السابع عشر", "الثامن عشر",
             "التاسع عشر", "العشرون", "الحادي والعشرون", "الثاني والعشرون",
             "الثالث والعشرون", "الرابع والعشرون", "الخامس والعشرون",
             "السادس والعشرون", "السابع والعشرون", "الثامن والعشرون",
             "التاسع والعشرون", "الثلاثون"]


# ───────────── خطة الشهر ─────────────
def juz_pages(j: int) -> list[int]:
    """صفحات الجزء رقم j (من 1 لـ 30)."""
    start = JUZ_START[j - 1]
    end = JUZ_START[j] - 1 if j < 30 else TOTAL_PAGES
    return list(range(start, end + 1))


def month_plan(year: int, month: int) -> list[list[int]]:
    """
    ترجع لكل يوم في الشهر قائمة الأجزاء بتاعته.
    - 30 يوم: كل يوم جزء.
    - 31 يوم: آخر يوم إجازة (ختمة خلصت يوم 30).
    - 28/29 يوم: آخر يوم أو يومين ياخدوا جزأين عشان الختمة تكمل.
    """
    days = calendar.monthrange(year, month)[1]
    if days >= 30:
        sizes = [1] * 30 + [0] * (days - 30)
    else:
        extra = 30 - days
        sizes = [1] * (days - extra) + [2] * extra
    out, k = [], 1
    for s in sizes:
        out.append(list(range(k, k + s)))
        k += s
    return out


def split_five(pages: list[int]) -> list[list[int]]:
    """يقسم الصفحات على 5 صلوات بالتساوي؛ الزيادة تروح لأول الصلوات."""
    base, extra = divmod(len(pages), 5)
    out, k = [], 0
    for i in range(5):
        n = base + (1 if i < extra else 0)
        out.append(pages[k:k + n])
        k += n
    return out


# ───────────── مواعيد الصلاة ─────────────
def prayer_times(day: datetime) -> dict[str, datetime]:
    url = "https://api.aladhan.com/v1/timingsByCity/" + day.strftime("%d-%m-%Y")
    params = {"city": CITY, "country": COUNTRY, "method": CALC_METHOD}
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, timeout=20)
            r.raise_for_status()
            t = r.json()["data"]["timings"]
            out = {}
            for key, _ in PRAYERS:
                hh, mm = t[key].split(" ")[0].split(":")
                out[key] = day.replace(hour=int(hh), minute=int(mm),
                                       second=0, microsecond=0)
            return out
        except Exception as e:
            print(f"محاولة {attempt + 1} لجلب المواعيد فشلت: {e}")
            time.sleep(5)
    raise RuntimeError("مقدرتش أجيب مواعيد الصلاة")


# ───────────── تيليجرام ─────────────
def get_page_image(n: int) -> bytes:
    local = PAGES_DIR / f"{n:03d}.png"
    if local.exists():
        return local.read_bytes()
    last = None
    for attempt in range(3):
        try:
            r = requests.get(PAGE_URL.format(n=n), timeout=60)
            r.raise_for_status()
            return r.content
        except Exception as e:
            last = e
            print(f"تنزيل صفحة {n} محاولة {attempt + 1} فشلت: {e}")
            time.sleep(3)
    raise RuntimeError(f"مقدرتش أنزّل صفحة {n}: {last}")


def tg(method: str, retries: int = 4, **kwargs):
    for attempt in range(retries):
        try:
            r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
                              timeout=(30, 180), **kwargs)
            data = r.json()
            if data.get("ok"):
                return data
            if data.get("error_code") == 429:
                wait = data.get("parameters", {}).get("retry_after", 5)
                print(f"تيليجرام طلب ننتظر {wait} ثانية")
                time.sleep(wait + 1)
                continue
            raise RuntimeError(f"تيليجرام رفض: {data}")
        except (requests.ConnectionError, requests.Timeout) as e:
            print(f"محاولة {attempt + 1} فشلت: {e}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("تيليجرام مردش بعد كذا محاولة")


def post_pages(pages: list[int], caption: str, skip: int = 0, on_chunk=None):
    chunks = [pages[i:i + CHUNK] for i in range(0, len(pages), CHUNK)]
    for n, chunk in enumerate(chunks):
        if n < skip:          # الألبوم ده اتنشر قبل كده
            continue
        files, media = {}, []
        for idx, p in enumerate(chunk):
            name = f"p{p}"
            files[name] = (f"{p}.png", get_page_image(p), "image/png")
            item = {"type": "photo", "media": f"attach://{name}"}
            if n == 0 and idx == 0:
                item["caption"] = caption
            media.append(item)
        if len(media) == 1:
            data = {"chat_id": CHANNEL_ID}
            if n == 0:
                data["caption"] = caption
            tg("sendPhoto", data=data, files={"photo": files[f"p{chunk[0]}"]})
        else:
            tg("sendMediaGroup",
               data={"chat_id": CHANNEL_ID,
                     "media": json.dumps(media, ensure_ascii=False)},
               files=files)
        if on_chunk:
            on_chunk(n + 1)
        time.sleep(2)


# ───────────── الحالة ─────────────
def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"posted": {}}


def save_state(state: dict):
    # نحتفظ بآخر 7 أيام بس عشان الملف ميكبرش
    keys = sorted(state["posted"])[-7:]
    state["posted"] = {k: state["posted"][k] for k in keys}
    state["partial"] = {k: v for k, v in state.get("partial", {}).items()
                        if k in state["posted"]}
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                          encoding="utf-8")


# ───────────── التشغيل ─────────────
def run(now: datetime | None = None):
    if not BOT_TOKEN or not CHANNEL_ID:
        sys.exit("ناقص BOT_TOKEN أو CHANNEL_ID في الـ Secrets")

    now = now or datetime.now(TZ)
    today = now.date().isoformat()
    juz_today = month_plan(now.year, now.month)[now.day - 1]
    if not juz_today:
        print("النهارده يوم 31 — الختمة خلصت، مفيش نشر.")
        return

    pages = [p for j in juz_today for p in juz_pages(j)]
    portions = split_five(pages)
    times = prayer_times(now.replace(hour=0, minute=0, second=0, microsecond=0))

    state = load_state()
    done = state["posted"].setdefault(today, [])
    progress = state.setdefault("partial", {}).setdefault(today, {})
    juz_label = " و".join(JUZ_NAMES[j - 1] for j in juz_today)

    for (key, ar_name), portion in zip(PRAYERS, portions):
        if key in done or not portion:
            continue
        if now < times[key] + timedelta(minutes=DELAY_MIN):
            continue
        caption = (f"📖 ورد {ar_name}\n"
                   f"الجزء {juz_label}\n"
                   f"الصفحات {portion[0]} – {portion[-1]}")
        print(f"بنشر ورد {ar_name}: صفحات {portion[0]}-{portion[-1]}")
        post_pages(
            portion, caption,
            skip=progress.get(key, 0),
            on_chunk=lambda c, k=key: (progress.__setitem__(k, c), save_state(state)),
        )
        done.append(key)
        save_state(state)   # نحفظ بعد كل نشرة عشان لو حصل خطأ منكررش

    save_state(state)
    print("تمام ✅", done)


if __name__ == "__main__":
    run()
