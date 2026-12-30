"""Public edition: YouTube RSS and verified Islamic text/quiz/dua automation.
No hardcoded account identifiers, private image queue, runtime LLM,
or raw publication identifiers in public state. Live activation is explicit.
"""

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

try:
    from . import source_content, public_state, meta_mirror, engagement, media_groups
except ImportError:  # direct script entry point
    import source_content
    import public_state
    import meta_mirror
    import engagement
    import media_groups

# ---------------------------------------------------------------------------
# Configuration (strictly from env / GitHub Secrets — never printed!)
# ---------------------------------------------------------------------------
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
CHANNEL_ID = os.environ.get("YOUTUBE_CHANNEL_ID", "").strip()
HASH_KEY = os.environ.get("STATE_HASH_KEY", "").strip()
BOT_ENABLED = os.environ.get("BOT_ENABLED", "0") == "1"
BOOTSTRAP_ALLOWED = os.environ.get("BOOTSTRAP_ALLOWED", "0") == "1"
CUTOVER_UTC = os.environ.get("CUTOVER_UTC", "").strip()
YOUTUBE_RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id="+CHANNEL_ID
YOUTUBE_CHANNEL_URL = "https://www.youtube.com/channel/"+CHANNEL_ID
DRY_RUN = os.environ.get("DRY_RUN", "0").strip() == "1"
BOOTSTRAP_ONLY = os.environ.get("BOOTSTRAP_ONLY", "0").strip() == "1"
TEST_MODE = os.environ.get("TEST_MODE", "none").strip().lower()
AUTO_CONTENT_ENABLED = os.environ.get("AUTO_CONTENT_ENABLED", "1").strip() == "1"
RECENT_RSS_ENTRIES = []
RECENT_META_ENTRIES = []
MEDIA_BUDGET = None
GROUP_COLLECT = False
MAX_MEDIA_ANNOUNCEMENTS_PER_RUN = 3

YT_LEDGER_FILE = Path("state/youtube_processed.json")
CONTENT_LEDGER_FILE = Path("state/content_ledger.json")
IDENTITY_FILE = Path("state/identity.json")
META_LEDGER_FILE = Path("state/meta_processed.json")
META_COOLDOWN_FILE = Path("state/meta_cooldown.json")
ENGAGEMENT_LEDGER_FILE = Path("state/engagement_ledger.json")
MEDIA_GROUP_LEDGER_FILE = Path("state/media_groups.json")

REMINDERS_FILE = Path("content/reminders.json")
QUIZZES_FILE = Path("content/quiz_questions.json")
NASIHAT_FILE = Path("content/daily_nasihat.json")

IST = timezone(timedelta(hours=5, minutes=30))
MAX_CAPTION_LEN = 1024
MAX_RETRIES = 3
TIMEOUT = 20
TERMINAL_STATUSES = {"PUBLISHED", "BOOTSTRAPPED", "UNCERTAIN", "FAILED"}
RUN_ERRORS = []
TELEGRAM_BLOCK = None
TELEGRAM_COOLDOWN_FILE = Path("state/telegram_cooldown.json")
SOURCE_COOLDOWN_FILE = Path("state/source_cooldown.json")
MAX_YT_ATTEMPTS_PER_RUN = 3

ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}

# Exact IST daily timetable (recovery-safe: posts if current IST >= slot time and not yet sent today)
DAILY_SLOTS = [
    ("rem_1", "reminder", 9, 0),
    ("quiz_1", "quiz", 11, 30),
    ("rem_2", "reminder", 14, 0),
    ("quiz_2", "quiz", 17, 30),
    ("dua", "dua", 19, 0),
    ("nasihat", "nasihat", 20, 0),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        # A damaged publication ledger must never silently become empty.
        raise ValueError(f"Could not safely read {path}: {type(exc).__name__}") from exc


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def truncate(text: str, limit: int = MAX_CAPTION_LEN) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


# Exact, reviewed references used by the curated banks. Adding a source requires
# reviewing its religious content first; a URL or approved flag alone is not proof.
REVIEWED_REFERENCES = frozenset({
    "https://quran.com/49/11", "https://quran.com/14/7", "https://quran.com/94/5-6",
    "https://quran.com/17/23-24", "https://quran.com/17/23", "https://quran.com/2/263",
    "https://quran.com/3/159", "https://quran.com/39/53", "https://sunnah.com/bukhari:2320",
    "https://sunnah.com/bukhari:6018", "https://sunnah.com/bukhari:6412",
    "https://sunnah.com/muslim:2586a", "https://quran.com/49/12", "https://quran.com/16/90",
    "https://quran.com/2/153", "https://quran.com/13/28", "https://quran.com/25/63",
    "https://sunnah.com/bukhari:13", "https://sunnah.com/muslim:2699a",
    "https://sunnah.com/muslim:2664",
})
SOURCE_PATTERN = re.compile(r'https://[^\s<>"\']+')

def reviewed_source(text: str) -> str:
    urls = SOURCE_PATTERN.findall(str(text))
    if len(urls) == 1 and urls[0] in REVIEWED_REFERENCES:
        return urls[0]
    return ""

def is_verified_record(rec: dict) -> bool:
    if not isinstance(rec, dict) or not public_state.valid_content_id(rec.get("id")):
        return False
    source = reviewed_source(rec.get("source_url") or rec.get("explanation", ""))
    if not source or rec.get("approved") is not True or rec.get("review_status") != "verified":
        return False
    # Confirm the visible reference is the same reviewed URL, rather than guessing.
    visible = rec.get("message") or rec.get("nasihat_html") or rec.get("explanation")
    if visible is not None and reviewed_source(visible) != source:
        return False
    return True

def note_failure(label: str, result: dict) -> None:
    RUN_ERRORS.append(label)
    status="uncertain delivery" if result.get("delivery_uncertain") else ("deferred" if result.get("deferred") else "failed")
    print(f"[ERROR] {label}: {status}")

def can_attempt(record: dict) -> bool:
    return (record.get("status") not in TERMINAL_STATUSES and record.get("retry_count", 0) < MAX_RETRIES
            and record.get("retry_at", 0) <= time.time())

def failed_record(previous: dict, result: dict) -> dict:
    deferred = result.get("deferred", False)
    attempts = previous.get("retry_count", 0) + (0 if deferred else 1)
    status = "UNCERTAIN" if result.get("delivery_uncertain") else ("FAILED" if result.get("permanent") or attempts >= MAX_RETRIES else "RETRY")
    entry = {"status": status, "retry_count": attempts}
    if deferred and result.get("retry_at"):
        entry["retry_at"] = result["retry_at"]
    return entry

def checkpoint(path: Path, ledger: dict) -> None:
    if path in (YT_LEDGER_FILE,META_LEDGER_FILE):
        ledger=public_state.youtube_ledger(ledger)
    elif path==CONTENT_LEDGER_FILE:
        ledger=public_state.content_ledger(ledger)
    elif path in (TELEGRAM_COOLDOWN_FILE,SOURCE_COOLDOWN_FILE):
        ledger=public_state.cooldown(ledger,source=(path==SOURCE_COOLDOWN_FILE))
    elif path==META_COOLDOWN_FILE:
        ledger=public_state.meta_cooldown(ledger)
    elif path==ENGAGEMENT_LEDGER_FILE:
        ledger=public_state.engagement_ledger(ledger)
    elif path==MEDIA_GROUP_LEDGER_FILE:
        ledger=public_state.media_group_ledger(ledger)
    elif path==IDENTITY_FILE:
        if ledger!=public_state.identity(HASH_KEY):
            raise ValueError("Invalid public state identity")
    else:
        raise ValueError("Unexpected public state file")
    if not DRY_RUN:
        save_json(path, ledger)


def telegram_request(method: str, body: bytes, headers: dict, timeout: int) -> dict:
    """Only retry explicit non-delivery (429); an ambiguous response may have posted."""
    global TELEGRAM_BLOCK
    if TELEGRAM_BLOCK:
        return dict(TELEGRAM_BLOCK)

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw=resp.read(512_001)
                if len(raw)>512_000:
                    return {"ok":False,"delivery_uncertain":True,"description":"Unexpected oversized Telegram response"}
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data,dict) and data.get("ok") is True and (isinstance(data.get("result"),dict) or (method=="pinChatMessage" and data.get("result") is True)):
                    return data
                # Unexpected success body cannot establish whether Telegram delivered.
                return {"ok": False, "delivery_uncertain": True, "description": "Unexpected Telegram response"}
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read().decode("utf-8", errors="ignore"))
            except (ValueError, OSError):
                data = {}
            if exc.code == 429:
                try:
                    wait_s = max(1, int(data.get("parameters", {}).get("retry_after", 5)), int(exc.headers.get("Retry-After", "0")))
                except (TypeError, ValueError, AttributeError):
                    wait_s = 60
                if wait_s <= 20 and attempt < MAX_RETRIES:
                    print(f"[WARN] Telegram rate limit; waiting {wait_s}s")
                    time.sleep(wait_s)
                    continue
                until = time.time() + wait_s
                TELEGRAM_BLOCK = {"ok": False, "deferred": True, "retry_at": until, "description": "Telegram rate limit; deferred"}
                # Shared across all stages and subsequent workflow runs.
                checkpoint(TELEGRAM_COOLDOWN_FILE, {"retry_at": until})
                return dict(TELEGRAM_BLOCK)
            if exc.code in (401, 403):
                TELEGRAM_BLOCK = {"ok": False, "deferred": True, "description": f"Telegram HTTP {exc.code}; check bot credentials/channel permissions"}
                return dict(TELEGRAM_BLOCK)
            if exc.code >= 500:
                return {"ok": False, "delivery_uncertain": True, "description": f"HTTP {exc.code}"}
            return {"ok": False, "error_code": exc.code, "permanent": 400 <= exc.code < 500,
                    "description": f"Telegram HTTP {exc.code}; definitive rejection"}
        except Exception as exc:
            return {"ok": False, "delivery_uncertain": True, "description": type(exc).__name__}
    return {"ok": False, "deferred": True, "description": "Telegram rate limit; retry next run"}


def telegram_json(method: str, payload: dict) -> dict:
    if DRY_RUN:
        print(f"[DRY_RUN] {method}: redacted payload preview")
        return {"ok": True, "result": {"message_id": 0}}
    return telegram_request(method, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"}, TIMEOUT)


def head_ok(url: str) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status == 200 and int(resp.headers.get("Content-Length", "0")) > 2000
    except Exception:
        return False


def pick_thumbnail(video_id: str) -> str:
    for variant in ("maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg"):
        url = f"https://i.ytimg.com/vi/{video_id}/{variant}"
        if head_ok(url):
            return url
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


# ---------------------------------------------------------------------------
# 1) YouTube RSS -> Telegram
# ---------------------------------------------------------------------------
class FeedError(ValueError):
    """Safe predefined diagnostic; no feed URL, channel ID or response content."""
    pass


def parse_youtube_feed(xml_bytes: bytes, expected: str) -> List[dict]:
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",expected):
        raise FeedError("channel ID format")
    if len(xml_bytes)>1_000_000:
        raise FeedError("response exceeded size limit")
    try:
        root=ET.fromstring(xml_bytes)
    except ET.ParseError:
        raise FeedError("response was not valid XML") from None
    if root.tag!="{"+ATOM_NS["atom"]+"}feed":
        raise FeedError("response was not an Atom feed")
    # Actual YouTube polling feeds can omit the UC prefix at the root while
    # every entry uses the complete channel ID. Official notification examples
    # may contain only entry-level IDs. Never infer identity from a title or URL.
    identities={expected,expected[2:]}
    root_identity=root.findtext("yt:channelId",default="",namespaces=ATOM_NS).strip()
    atom_id=root.findtext("atom:id",default="",namespaces=ATOM_NS).strip()
    root_verified=False
    if root_identity:
        if root_identity not in identities:
            raise FeedError("feed channel identity mismatch")
        root_verified=True
    if atom_id.startswith("yt:channel:"):
        if atom_id[len("yt:channel:"):] not in identities:
            raise FeedError("feed Atom identity mismatch")
        root_verified=True
    entries=[]
    verified_entries=0
    for entry in root.findall("atom:entry",ATOM_NS):
        vid_el=entry.find("yt:videoId",ATOM_NS)
        if vid_el is None or not vid_el.text:
            continue
        # Even with a verified root, refuse foreign video entries.
        entry_channel=entry.findtext("yt:channelId",default="",namespaces=ATOM_NS).strip()
        if entry_channel!=expected:
            raise FeedError("video entry channel identity missing or mismatched")
        verified_entries+=1
        vid=vid_el.text.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
            continue
        title_el=entry.find("atom:title",ATOM_NS)
        pub_el=entry.find("atom:published",ATOM_NS)
        link_el=entry.find("atom:link",ATOM_NS)
        media_desc=entry.find("media:group/media:description",ATOM_NS)
        title=(title_el.text or "New Video").strip() if title_el is not None else "New Video"
        pub=(pub_el.text or "").strip() if pub_el is not None else ""
        href=f"https://www.youtube.com/watch?v={vid}"
        if link_el is not None and link_el.attrib.get("href")==f"https://www.youtube.com/shorts/{vid}":
            href=f"https://www.youtube.com/shorts/{vid}"
        desc=(media_desc.text or "").strip() if media_desc is not None else ""
        entries.append({"video_id":vid,"title":title,"published_at":pub,"url":href,"description":desc})
    if not root_verified and not verified_entries:
        raise FeedError("no verifiable channel identity in feed")
    return entries


def fetch_youtube_entries(rss_url: str, timeout=TIMEOUT) -> List[dict]:
    parsed=urllib.parse.urlsplit(rss_url)
    expected=urllib.parse.parse_qs(parsed.query).get("channel_id",[""])[0]
    if parsed.scheme!="https" or parsed.hostname!="www.youtube.com" or parsed.path not in ("/feeds/videos.xml","/xml/feeds/videos.xml") or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",expected):
        raise FeedError("feed URL or channel ID format")
    req=urllib.request.Request(rss_url,headers={"User-Agent":"IslamicReminderBot/1.0"})
    with urllib.request.urlopen(req,timeout=timeout) as resp:
        xml_bytes=resp.read(1_000_001)
    return parse_youtube_feed(xml_bytes,expected)


def build_video_caption(item: dict) -> str:
    is_short = "/shorts/" in item["url"] or "#shorts" in item["title"].lower()
    badge = "🎬 <b>NEW SHORT PUBLISHED</b>" if is_short else "📺 <b>NEW VIDEO PUBLISHED</b>"
    safe_title = html.escape(truncate(item["title"], 150))
    lines = [
        ln.strip() for ln in item.get("description", "").splitlines()
        if ln.strip() and not ln.strip().startswith("http")
    ]
    preview = " ".join(lines[:2])
    if len(preview) > 220:
        preview = preview[:217].rstrip() + "..."
    parts = [badge, "", f"<b>{safe_title}</b>"]
    if preview:
        parts.extend(["", html.escape(preview)])
    parts.extend([
        "",
        "Watch on YouTube 👇",
        "",
        "#IslamicReminder #Quran #Hadith #IslamicReels #IslamicReminderBot",
    ])
    return truncate("\n".join(parts))


def reserve_media_attempt():
    global MEDIA_BUDGET
    if MEDIA_BUDGET is None:
        return True
    if MEDIA_BUDGET<=0:
        return False
    MEDIA_BUDGET-=1
    return True


def process_youtube_rss() -> bool:
    RECENT_RSS_ENTRIES.clear()
    if not CHANNEL_ID:
        print("[YT] No configured channel for offline preview")
        return False
    print("[YT] Checking configured YouTube RSS feed")
    try:
        entries = fetch_youtube_entries(YOUTUBE_RSS_URL)
        RECENT_RSS_ENTRIES.extend(entries)
    except Exception as exc:
        note_failure("YouTube RSS fetch", {"description": type(exc).__name__})
        return False
    if not entries:
        if BOOTSTRAP_ONLY:
            note_failure("YouTube bootstrap", {})
        return False
    ledger=public_state.youtube_ledger(load_json(YT_LEDGER_FILE,{}))
    if BOOTSTRAP_ONLY:
        for item in entries:
            ident=public_state.video_key(HASH_KEY,item["video_id"])
            # Never erase a previous delivery or uncertain state.
            ledger.setdefault(ident,{"status":"BOOTSTRAPPED","retry_count":0})
        checkpoint(YT_LEDGER_FILE,ledger)
        checkpoint(IDENTITY_FILE,public_state.identity(HASH_KEY))
        print(f"[YT] Bootstrapped {len(entries)} feed items; no messages sent")
        return True
    if GROUP_COLLECT:
        return False
    changed=False
    attempted=0
    for item in reversed(entries):
        vid=item["video_id"]
        ident=public_state.video_key(HASH_KEY if HASH_KEY else "0"*64,vid)
        old=ledger.get(ident,{})
        if not can_attempt(old):
            continue
        published=datetime.fromisoformat(item["published_at"].replace("Z","+00:00"))
        if published.tzinfo is None:
            raise ValueError("RSS publication timestamp missing timezone")
        if published < parse_cutover():
            ledger.setdefault(ident,{"status":"BOOTSTRAPPED","retry_count":0})
            changed=True
            checkpoint(YT_LEDGER_FILE,ledger)
            continue
        if attempted>=MAX_YT_ATTEMPTS_PER_RUN or TELEGRAM_BLOCK:
            break
        if not reserve_media_attempt():
            print("[MEDIA] Shared announcement limit reached; remaining items deferred")
            break
        attempted+=1
        caption=build_video_caption(item)
        markup={"inline_keyboard":[[{"text":"▶️ Watch on YouTube","url":item["url"]}]]}
        result=telegram_json("sendPhoto",{"chat_id":CHAT_ID,"photo":pick_thumbnail(vid),"caption":caption,"parse_mode":"HTML","reply_markup":markup})
        if not result.get("ok") and not result.get("delivery_uncertain") and result.get("error_code")==400:
            result=telegram_json("sendMessage",{"chat_id":CHAT_ID,"text":truncate(caption+"\n\n"+html.escape(item["url"]),4096),"parse_mode":"HTML","reply_markup":markup})
        if result.get("ok"):
            ledger[ident]={"status":"PUBLISHED","retry_count":old.get("retry_count",0)}
            print("[YT] Published a feed item")
        else:
            ledger[ident]=failed_record(old,result)
            note_failure("YouTube delivery",result)
        changed=True
        checkpoint(YT_LEDGER_FILE,ledger)
        time.sleep(1.5)
    return changed


# ---------------------------------------------------------------------------
# 3) Reviewed Trilingual Reminders, Quizzes & 8 PM Nasihat
# ---------------------------------------------------------------------------
def pick_next_item(items: List[dict], used_ids: List[str]) -> dict:
    verified = [x for x in items if is_verified_record(x)]
    if not verified:
        raise ValueError("No verified records available!")
    for item in verified:
        if item["id"] not in used_ids:
            return item
    # The used list is maintained oldest-to-newest. Rotate, never repeat the first forever.
    by_id = {item["id"]: item for item in verified}
    return next(by_id[item_id] for item_id in used_ids if item_id in by_id)


def format_reminder(rec: dict) -> str:
    if rec.get("message"):
        return truncate(
            rec["message"] + "\n\n💚 <i>Save &amp; share so others may benefit.</i>\n#IslamicReminder #Quran #Hadith #IslamicReminderBot",
            4096,
        )
    return truncate(
        "\n".join([
            "🌙 <b>ISLAMIC REMINDER</b>",
            f"<b>{html.escape(rec['title'])}</b>",
            "",
            "💭 <b>THE PROBLEM</b>",
            html.escape(rec["problem"]),
            "",
            "📖 <b>QURAN &amp; HADITH SOLUTION</b>",
            html.escape(rec["solution"]),
            "",
            "🌱 <b>TODAY'S ACTION</b>",
            html.escape(rec["action"]),
            "",
            "📚 <b>VERIFIED SOURCE</b>",
            f'{html.escape(rec["reference"])} — <a href="{html.escape(rec["source_url"])}">Read Verified Source</a>',
            "",
            "💚 <i>Save &amp; share this reminder so it may benefit someone else.</i>",
            "",
            "#IslamicReminder #Quran #Hadith #MuslimReminder #IslamicReminderBot",
        ]),
        4096,
    )


def format_nasihat(rec: dict) -> str:
    if rec.get("nasihat_html"):
        return truncate(
            rec["nasihat_html"] + "\n\n💚 <i>Share tonight with someone you care about.</i>\n#DailyNasihat #IslamicWisdom #Quran #SahihHadith #IslamicReminderBot",
            4096,
        )
    return truncate(
        "\n".join([
            "🕌 <b>DAILY NASIHAT · 8:00 PM</b>",
            f"<b>{html.escape(rec['title'])}</b>",
            "",
            html.escape(rec["message"]),
            "",
            "🤲 <b>DUA</b>",
            f"<i>{html.escape(rec['dua'])}</i>",
            "",
            "📚 <b>AUTHENTIC REFERENCE</b>",
            f'{html.escape(rec["reference"])} — <a href="{html.escape(rec["source_url"])}">Read on Source</a>',
            "",
            "💚 <i>Share this tonight with someone you care about.</i>",
            "",
            "#DailyNasihat #IslamicWisdom #Quran #SahihHadith #IslamicReminderBot",
        ]),
        4096,
    )


def send_reminder(rec: dict) -> dict:
    reply_markup = {
        "inline_keyboard": [[
            {"text": "▶️ YouTube", "url": YOUTUBE_CHANNEL_URL},
        ]]
    }
    return telegram_json(
        "sendMessage",
        {
            "chat_id": CHAT_ID,
            "text": format_reminder(rec),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": reply_markup,
        },
    )


def send_nasihat(rec: dict) -> dict:
    reply_markup = {
        "inline_keyboard": [[
            {"text": "▶️ YouTube", "url": YOUTUBE_CHANNEL_URL},
        ]]
    }
    return telegram_json(
        "sendMessage",
        {
            "chat_id": CHAT_ID,
            "text": format_nasihat(rec),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": reply_markup,
        },
    )


def send_quiz(rec: dict) -> dict:
    # Validate before posting; truncating can silently change an answer or strip its source.
    options, answer, question, explanation = rec.get("options"), rec.get("correct_option_id"), rec.get("question"), rec.get("explanation")
    if (not isinstance(options, list) or not 2 <= len(options) <= 4
            or any(not isinstance(opt, str) or not 1 <= len(opt) <= 100 for opt in options)
            or type(answer) is not int or not 0 <= answer < len(options)
            or not isinstance(question, str) or not 1 <= len(question) <= 300
            or not isinstance(explanation, str) or not 1 <= len(explanation) <= 200
            or explanation.count("\n") > 2 or not reviewed_source(explanation)):
        return {"ok": False, "description": "Invalid quiz record; no message sent"}
    url = reviewed_source(explanation)
    # Telegram message entity offsets are UTF-16 units, not Python code points.
    offset = len(explanation[:explanation.index(url)].encode("utf-16-le")) // 2
    return telegram_json(
        "sendPoll",
        {
            "chat_id": CHAT_ID,
            "question": rec["question"][:300],
            "options": [{"text": opt[:100]} for opt in rec["options"][:4]],
            "type": "quiz",
            "is_anonymous": True,
            "correct_option_ids": [int(rec["correct_option_id"])],
            "explanation": explanation,
            "explanation_entities": [{"type": "url", "offset": offset, "length": len(url)}],
        },
    )


def send_source_record(rec: dict) -> dict:
    """Send only records composed by the trusted deterministic source adapter."""
    source=rec.get("source_url","")
    ident=rec.get("id","")
    origin=rec.get("source_origin")
    if origin=="HadeethEnc.com":
        if not re.fullmatch(r"HADITH-[0-9]{1,10}",ident) or source!="https://hadeethenc.com/en/browse/hadith/"+ident[7:]:
            return {"ok":False,"description":"Invalid auto Hadith reference"}
    elif origin in ("QuranEnc.com","Reviewed Quran fallback"):
        match=re.fullmatch(r"QURAN-([0-9]{1,3})-([0-9]{1,3}|FULL)",ident)
        if not match:
            return {"ok":False,"description":"Invalid auto Quran reference"}
        a,b=match.groups()
        if source!=f"https://quran.com/{a}"+(f"/{b}" if b!="FULL" else ""):
            return {"ok":False,"description":"Mismatched auto Quran reference"}
    else:
        return {"ok":False,"description":"Unapproved source provider"}
    if rec.get("kind")=="quiz":
        explanation=rec.get("explanation","")
        question=rec.get("question","")
        options=rec.get("options",[])
        answer=rec.get("correct_option_id")
        if (source not in explanation or not 1<=len(explanation)<=200 or not 1<=len(question)<=300
                or len(options)!=3 or any(not 1<=len(x)<=100 for x in options)
                or type(answer) is not int or not 0<=answer<len(options)):
            return {"ok":False,"description":"Invalid sourced quiz payload"}
        offset=len(explanation[:explanation.index(source)].encode("utf-16-le"))//2
        return telegram_json("sendPoll",{"chat_id":CHAT_ID,"question":question,"options":[{"text":x} for x in options],
            "type":"quiz","is_anonymous":True,"correct_option_ids":[answer],"explanation":explanation,
            "explanation_entities":[{"type":"url","offset":offset,"length":len(source)}]})
    message=rec.get("message","")
    if not isinstance(message,str) or source not in message or not 1<=len(message)<=4096:
        return {"ok":False,"description":"Invalid sourced text payload"}
    return telegram_json("sendMessage",{"chat_id":CHAT_ID,"text":message,"parse_mode":"HTML",
        "link_preview_options":{"is_disabled":True}})


def recent_source_ids(ledger, now, kind):
    """Exclude fresh source IDs across all daily slots, with a shorter dua rotation."""
    days=9 if kind=="dua" else 90
    cutoff=(now.date()-timedelta(days=days)).isoformat()
    result=set()
    for slot_key, record in ledger["slots"].items():
        if (slot_key[:10]>=cutoff and record.get("content_id") and
            record.get("status") in ("PUBLISHED","UNCERTAIN","RETRY","FAILED")):
            if kind=="dua" and record.get("kind")!="dua":
                continue
            result.add(record["content_id"])
    return result

def process_scheduled_content() -> bool:
    now_ist = datetime.now(IST)
    today = now_ist.strftime("%Y-%m-%d")
    now_minutes = now_ist.hour * 60 + now_ist.minute
    ledger = load_json(CONTENT_LEDGER_FILE, {"slots": {}, "used": {"reminder": [], "quiz": [], "nasihat": []}})
    public_state.content_ledger(ledger)
    if not isinstance(ledger, dict):
        raise ValueError("Invalid content publication ledger")
    ledger.setdefault("slots", {})
    ledger.setdefault("used", {"reminder": [], "quiz": [], "nasihat": []})
    if not isinstance(ledger["slots"], dict) or any(not isinstance(v, dict) for v in ledger["slots"].values()):
        raise ValueError("Invalid content slots ledger")
    if not isinstance(ledger["used"], dict) or any(not isinstance(v, list) for v in ledger["used"].values()):
        raise ValueError("Invalid content history ledger")

    bank_map = {
        "reminder": (load_json(REMINDERS_FILE, []), send_reminder),
        "quiz": (load_json(QUIZZES_FILE, []), send_quiz),
        "nasihat": (load_json(NASIHAT_FILE, []), send_nasihat),
    }
    changed = False
    # Keep demo behavior unchanged. New 19:00 slot is only normal scheduled mode.
    engine = None
    if AUTO_CONTENT_ENABLED and TEST_MODE != "demo":
        cooldowns = load_json(SOURCE_COOLDOWN_FILE, {})
        if isinstance(cooldowns, dict) and all(host in ("quranenc.com","hadeethenc.com") and isinstance(until,(int,float)) for host,until in cooldowns.items()):
            engine = source_content.SourceEngine(cooldowns=cooldowns, save_cooldowns=lambda values: checkpoint(SOURCE_COOLDOWN_FILE,values))
        else:
            print("[SOURCE] Invalid provider cooldown state; reviewed offline content only")
    slots = [("demo_" + kind, kind, 0, 0) for kind in bank_map] if TEST_MODE == "demo" else DAILY_SLOTS
    for slot_name, kind, hour, minute in slots:
        if TELEGRAM_BLOCK:
            break
        slot_key = f"{today}:{slot_name}"
        previous = ledger["slots"].get(slot_key, {})
        slot_time=now_ist.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if slot_time < parse_cutover():
            continue
        if not can_attempt(previous) or now_minutes < hour * 60 + minute:
            continue
        bank, sender = bank_map.get(kind, ([], send_source_record))
        rec = None
        previous_id = previous.get("content_id")
        used_sources = recent_source_ids(ledger, now_ist, kind)
        try:
            if kind=="dua" and previous_id and previous.get("source_origin")=="Reviewed Quran fallback":
                excluded={f"QURAN-{r[0]}-{r[1]}" for r in source_content.DUA_FALLBACK if f"QURAN-{r[0]}-{r[1]}"!=previous_id}
                if not any(f"QURAN-{r[0]}-{r[1]}"==previous_id for r in source_content.DUA_FALLBACK):
                    raise ValueError("Previously selected fallback dua missing")
                rec=source_content.fallback_dua(slot_key,excluded)
            if rec is None and engine and (not previous_id or previous_id.startswith(("QURAN-","HADITH-"))):
                theme = source_content.choose_topic(RECENT_RSS_ENTRIES,now_ist,prefer_friday=(slot_name=="rem_1"))
                try:
                    rec=engine.choose(kind,slot_name,today,theme,used_sources,previous_id)
                    sender=send_source_record
                    print(f"[SOURCE] {slot_key} provider={rec['source_origin']}")
                except (source_content.SourceUnavailable, ValueError, TypeError, KeyError):
                    # Explicit source-backed fallback, never publish an invented claim.
                    if previous_id:
                        # A definite send rejection can retry its exact source only.
                        # Offline dua fallback is valid for exactly the same verse.
                        if kind=="dua" and previous.get("source_origin")=="Reviewed Quran fallback":
                            rec=source_content.fallback_dua(slot_key, set(f"QURAN-{r[0]}-{r[1]}" for r in source_content.DUA_FALLBACK if f"QURAN-{r[0]}-{r[1]}"!=previous_id))
                        else:
                            raise ValueError("Selected source unavailable for safe retry")
                    else:
                        print(f"[SOURCE] {slot_key}: live source unavailable or no eligible new source; reviewed fallback")
                        if kind=="dua":
                            rec=source_content.fallback_dua(slot_key,used_sources)
                    if rec:
                        sender=send_source_record
            if rec is None and kind=="dua":
                if previous_id:
                    raise ValueError("Previously selected source unavailable for retry")
                # No live source mode: rotate reviewed Quran supplications, no invented text.
                rec=source_content.fallback_dua(slot_key,used_sources)
            if rec is None:
                if not isinstance(bank,list) or not bank:
                    raise ValueError("Empty or invalid reviewed content bank")
                if previous_id:
                    rec=next((x for x in bank if isinstance(x,dict) and x.get("id")==previous_id and is_verified_record(x)),None)
                    if not rec:
                        raise ValueError("Previously selected record is no longer reviewed")
                else:
                    reserved = {v.get("content_id") for key,v in ledger["slots"].items()
                                if key.startswith(today+":") and key!=slot_key and v.get("kind")==kind
                                and v.get("status") in ("RETRY","UNCERTAIN","FAILED")}
                    rec=pick_next_item([x for x in bank if isinstance(x,dict) and x.get("id") not in reserved],ledger["used"].get(kind,[]))
        except (ValueError, TypeError, KeyError) as exc:
            note_failure(slot_key,{"description":str(exc)})
            continue
        print(f"[CONTENT] Publishing {slot_key} ({kind})")
        res=sender(rec)
        entry={"content_id":rec["id"],"kind":kind}
        if rec.get("auto_sourced"):
            entry["source_origin"]=rec.get("source_origin")
        if res.get("ok") or res.get("delivery_uncertain"):
            # Treat uncertain delivery as consumed for rotation; never silently resend it.
            used = ledger["used"].setdefault(kind, [])
            if rec["id"] in used:
                used.remove(rec["id"])
            used.append(rec["id"])
        if res.get("ok"):
            entry["status"]="PUBLISHED"
            print(f"[CONTENT] Sent {slot_key}")
        else:
            entry.update(failed_record(previous, res))
            note_failure(slot_key, res)
        ledger["slots"][slot_key] = entry
        changed = True
        checkpoint(CONTENT_LEDGER_FILE, ledger)
        time.sleep(1.5)
    return changed


def process_meta() -> bool:
    RECENT_META_ENTRIES.clear()
    # Optional independent read-only integrations, disabled until explicitly configured.
    if DRY_RUN or BOOTSTRAP_ONLY or TELEGRAM_BLOCK:
        return False
    enabled={
        "facebook_posts":os.environ.get("META_FACEBOOK_ENABLED")=="1",
        "facebook_reels":os.environ.get("META_FACEBOOK_REELS_ENABLED")=="1",
        "instagram":os.environ.get("META_INSTAGRAM_ENABLED")=="1",
    }
    if not any(enabled.values()):
        return False
    try:
        now=datetime.now(timezone.utc)
        ledger=public_state.youtube_ledger(load_json(META_LEDGER_FILE,{}))
        pauses=public_state.meta_cooldown(load_json(META_COOLDOWN_FILE,{}))
    except (ValueError,TypeError,OSError):
        note_failure("Meta configuration or state",{})
        return False
    page=os.environ.get("META_PAGE_ID","")
    page_token=os.environ.get("META_PAGE_ACCESS_TOKEN","")
    ig_id=os.environ.get("META_IG_USER_ID","")
    ig_token=os.environ.get("META_IG_USER_ACCESS_TOKEN","")
    api=meta_mirror.GraphClient()
    changed=False
    if not any(on and pauses.get(lane,0)<=time.time() for lane,on in enabled.items()):
        return False
    if pauses.get("page",0)>time.time():
        print("[META] Account access cooldown active")
        return False
    try:
        api.page_identity(page,page_token)
    except meta_mirror.GraphError as exc:
        pauses["page"]=time.time()+exc.delay
        checkpoint(META_COOLDOWN_FILE,pauses)
        note_failure("Meta Page access",{})
        return False
    for lane,on in enabled.items():
        if not on or TELEGRAM_BLOCK or pauses.get(lane,0)>time.time():
            continue
        env_name={"facebook_posts":"META_FB_CUTOVER_UTC","facebook_reels":"META_REELS_CUTOVER_UTC","instagram":"META_IG_CUTOVER_UTC"}[lane]
        try:
            cutoff=datetime.fromisoformat((os.environ.get(env_name) or os.environ.get("META_CUTOVER_UTC","")).replace("Z","+00:00"))
            if cutoff.tzinfo is None or cutoff.utcoffset()!=timedelta(0) or cutoff>now:
                raise ValueError("invalid cutoff")
        except (ValueError,TypeError):
            note_failure("Meta "+lane+" cutoff",{})
            continue
        try:
            if lane=="facebook_posts":
                rows=api.posts(page,page_token)
            elif lane=="facebook_reels":
                rows=api.reels(page,page_token)
            else:
                if api.page_identity(page,page_token,True)!=meta_mirror.id_value(ig_id):
                    raise meta_mirror.GraphError("linked profile mismatch",86400)
                rows=api.instagram(ig_id,ig_token)
        except meta_mirror.GraphError as exc:
            pauses[lane]=time.time()+exc.delay
            if exc.category=="rate limit":
                pauses["page"]=time.time()+exc.delay
            checkpoint(META_COOLDOWN_FILE,pauses)
            note_failure("Meta "+lane,{})
            if exc.category=="rate limit":
                break
            continue
        items=[meta_mirror.normalized(row,lane,page) for row in rows]
        RECENT_META_ENTRIES.extend(x for x in items if x and cutoff<=x["published"]<=now)
        if GROUP_COLLECT:
            continue
        eligible=sorted((x for x in items if x and cutoff<=x["published"]<=now),key=lambda x:x["published"])
        attempts=0
        for item in eligible:
            if attempts>=2 or TELEGRAM_BLOCK:
                break
            key=public_state.meta_key(HASH_KEY,item["platform"],item["id"])
            previous=ledger.get(key,{})
            if not can_attempt(previous):
                continue
            if not reserve_media_attempt():
                print("[MEDIA] Shared announcement limit reached; remaining items deferred")
                break
            attempts+=1
            result=meta_mirror.send_item(item,CHAT_ID,telegram_json)
            if result.get("ok"):
                ledger[key]={"status":"PUBLISHED","retry_count":previous.get("retry_count",0)}
                print("[META] Published one "+lane+" item")
            else:
                ledger[key]=failed_record(previous,result)
                note_failure("Meta "+lane+" delivery",result)
            checkpoint(META_LEDGER_FILE,ledger)
            changed=True
            time.sleep(1.5)
    return changed


def process_grouped_media() -> bool:
    """Live media stage: collect, confidently group, publish once, redact state."""
    if DRY_RUN or BOOTSTRAP_ONLY or TELEGRAM_BLOCK:
        return False
    now=datetime.now(timezone.utc)
    ledgers={
        "youtube":public_state.youtube_ledger(load_json(YT_LEDGER_FILE,{})),
        "meta":public_state.youtube_ledger(load_json(META_LEDGER_FILE,{})),
    }
    history=public_state.media_group_ledger(load_json(MEDIA_GROUP_LEDGER_FILE,{}))
    cutoff=parse_cutover()
    def hash_value(domain,value):
        return public_state.media_hash(HASH_KEY,domain,value)
    def source(item):
        return "youtube" if item["platform"]=="youtube" else "meta"
    def previous(item):
        return ledgers[source(item)].get(item["key"],{})
    def update(item,status,previous_record=None):
        value={"status":status,"retry_count":(previous_record or {}).get("retry_count",0)}
        ledgers[source(item)][item["key"]]=value
    def flush(items):
        kinds={source(item) for item in items}
        if "youtube" in kinds: checkpoint(YT_LEDGER_FILE,ledgers["youtube"])
        if "meta" in kinds: checkpoint(META_LEDGER_FILE,ledgers["meta"])
    def remember(group,members,status):
        key=hash_value("group","|".join(sorted(set(members))))
        history[key]=media_groups.group_record(group,members,status,hash_value)
        while len(history)>media_groups.MAX_GROUP_HISTORY:
            del history[next(iter(history))]
        # Persist the group receipt before individual source ledgers.
        checkpoint(MEDIA_GROUP_LEDGER_FILE,history)
    candidates={}
    for row in RECENT_RSS_ENTRIES:
        try:
            when=datetime.fromisoformat(row["published_at"].replace("Z","+00:00"))
            raw_id=row["video_id"]
            link=row["url"]
            if (when.tzinfo is None or not cutoff<=when<=now or
                link not in ("https://www.youtube.com/watch?v="+raw_id,"https://www.youtube.com/shorts/"+raw_id)):
                continue
            key=public_state.video_key(HASH_KEY,raw_id)
            candidate={"platform":"youtube","kind":"video","id":raw_id,"key":key,
                "published":when,"link":link,"title":row.get("title",""),"description":row.get("description","")}
            candidates[key]=media_groups.describe(candidate)
        except (KeyError,ValueError,TypeError):
            continue
    for row in RECENT_META_ENTRIES:
        try:
            when=row["published"]; platform=row["platform"]
            if when.tzinfo is None or not when<=now: continue
            link=meta_mirror.clean_url(row["link"],platform)
            if not link: continue
            key=public_state.meta_key(HASH_KEY,platform,row["id"])
            candidate={"platform":platform,"kind":"photo" if row.get("kind")=="Photo" else "video",
                "id":row["id"],"key":key,"published":when,"link":link,"caption":row.get("caption",""),
                "photo":row.get("photo","")}
            if key not in candidates: candidates[key]=media_groups.describe(candidate)
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    if not candidates:
        return False
    changed=False
    pending=[]
    prior_matches={}
    match_counts={}
    for item in candidates.values():
        if not can_attempt(previous(item)): continue
        receipt,exact=media_groups.previous_group(item,history,hash_value)
        if not receipt: continue
        prior_matches[item["key"]]=(receipt,exact)
        signature=(tuple(receipt["members"]),item["platform"])
        match_counts[signature]=match_counts.get(signature,0)+1
    for item in candidates.values():
        old=previous(item)
        if old.get("status") in ("BOOTSTRAPPED","FAILED"):
            continue
        if can_attempt(old):
            receipt,exact=prior_matches.get(item["key"],(None,False))
            if receipt and (exact or match_counts[(tuple(receipt["members"]),item["platform"])]==1):
                # Exact receipt members were actually in the sent message; late
                # matches were not. Never claim a late platform link published.
                update(item,receipt["status"] if exact else "BOOTSTRAPPED",old)
                flush([item]);changed=True
                print("[MEDIA] Existing group receipt prevented duplicate delivery")
                continue
        elif old.get("status") not in ("PUBLISHED","UNCERTAIN"):
            continue
        pending.append(item)
    for group in media_groups.group_candidates(pending):
        if TELEGRAM_BLOCK:
            break
        # Existing legacy individual sends are only evidence when the same
        # conservative group rules match them; never resend them.
        new=[x for x in group if can_attempt(previous(x))]
        prior=[x for x in group if previous(x).get("status") in ("PUBLISHED","UNCERTAIN")]
        if not new:
            continue
        if prior:
            outcome="UNCERTAIN" if any(previous(x).get("status")=="UNCERTAIN" for x in prior) else "PUBLISHED"
            remember(group,[x["key"] for x in prior],outcome)
            for item in new: update(item,"BOOTSTRAPPED",previous(item))
            flush(new);changed=True
            print("[MEDIA] Confident late cross-platform match suppressed")
            continue
        expected=set()
        if group[0]["kind"]=="video":
            expected.add("youtube")
            if os.environ.get("META_FACEBOOK_REELS_ENABLED")=="1" or os.environ.get("META_FACEBOOK_ENABLED")=="1":expected.add("facebook")
        elif os.environ.get("META_FACEBOOK_ENABLED")=="1":
            expected.add("facebook")
        if os.environ.get("META_INSTAGRAM_ENABLED")=="1":expected.add("instagram")
        if not media_groups.ready(group,expected,now):
            print("[MEDIA] Waiting within collection window for matching publications")
            continue
        if not reserve_media_attempt():
            print("[MEDIA] Shared announcement limit reached; remaining items deferred")
            break
        result=media_groups.send_group(new,CHAT_ID,telegram_json,pick_thumbnail)
        if result.get("ok") or result.get("delivery_uncertain"):
            status="PUBLISHED" if result.get("ok") else "UNCERTAIN"
            remember(group,[x["key"] for x in new],status)
            for item in new:
                if status=="PUBLISHED": update(item,status,previous(item))
                else: ledgers[source(item)][item["key"]]=failed_record(previous(item),result)
            if status=="PUBLISHED":
                print("[MEDIA] Published one announcement with "+str(len(new))+" original platform link(s)")
            else: note_failure("Grouped media delivery",result)
        else:
            for item in new: ledgers[source(item)][item["key"]]=failed_record(previous(item),result)
            note_failure("Grouped media delivery",result)
        flush(new)
        changed=True
        time.sleep(1.5)
    return changed


def roundup_links(now):
    # Only confirmed publication records; no raw links or IDs written to state.
    content=public_state.content_ledger(load_json(CONTENT_LEDGER_FILE,{"slots":{},"used":{}}))
    bank_urls={}
    for file in (REMINDERS_FILE,QUIZZES_FILE,NASIHAT_FILE):
        rows=load_json(file,[])
        if isinstance(rows,list):
            for row in rows:
                if is_verified_record(row):
                    bank_urls[row["id"]]=reviewed_source(row.get("source_url") or row.get("explanation",""))
    religious=[]
    for slot,record in sorted(content["slots"].items(),reverse=True):
        day=datetime.fromisoformat(slot[:10]).date()
        if record.get("status")!="PUBLISHED" or not engagement.in_week(day,now):
            continue
        ident=record.get("content_id","")
        link=engagement.canonical_reference(ident,bank_urls)
        if link:
            label="Quran reference" if link.startswith("https://quran.com/") else "Sahih Hadith reference"
            religious.append((label,link))
    media=[]
    yt=public_state.youtube_ledger(load_json(YT_LEDGER_FILE,{}))
    metadata=[]
    for row in RECENT_RSS_ENTRIES:
        try:
            published=datetime.fromisoformat(row["published_at"].replace("Z","+00:00"))
            if published.tzinfo is None or not engagement.in_week(published.astimezone(IST).date(),now) or published>now:
                continue
            ident=public_state.video_key(HASH_KEY,row["video_id"])
            if yt.get(ident,{}).get("status")!="PUBLISHED":
                continue
            link=row["url"]
            if link not in ("https://www.youtube.com/watch?v="+row["video_id"],"https://www.youtube.com/shorts/"+row["video_id"]):
                continue
            metadata.append((published,"YouTube · "+truncate(row.get("title","Video"),70),link))
        except (KeyError,ValueError,TypeError):
            continue
    meta=public_state.youtube_ledger(load_json(META_LEDGER_FILE,{}))
    for row in RECENT_META_ENTRIES:
        try:
            published=row["published"]
            if not engagement.in_week(published.astimezone(IST).date(),now) or published>now:
                continue
            ident=public_state.meta_key(HASH_KEY,row["platform"],row["id"])
            if meta.get(ident,{}).get("status")!="PUBLISHED":
                continue
            link=meta_mirror.clean_url(row["link"],row["platform"])
            if not link:
                continue
            label=("Facebook" if row["platform"]=="facebook" else "Instagram")+" · "+row["kind"]
            metadata.append((published,label,link))
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    media=[(label,url) for _,label,url in sorted(metadata,key=lambda x:x[0],reverse=True)]
    return religious,media


def process_engagement() -> bool:
    if DRY_RUN or BOOTSTRAP_ONLY or TELEGRAM_BLOCK:
        return False
    welcome_enabled=os.environ.get("WELCOME_ENABLED")=="1"
    weekly_enabled=os.environ.get("WEEKLY_ROUNDUP_ENABLED")=="1"
    if not welcome_enabled and not weekly_enabled:
        return False
    ledger=public_state.engagement_ledger(load_json(ENGAGEMENT_LEDGER_FILE,{}))
    previous=ledger.get("welcome",{})
    if welcome_enabled and can_attempt(previous):
        cfg={
            "youtube":os.environ.get("YOUTUBE_PROFILE_URL","").strip() or YOUTUBE_CHANNEL_URL,
            "facebook":os.environ.get("FACEBOOK_PROFILE_URL","").strip(),
            "instagram":os.environ.get("INSTAGRAM_PROFILE_URL","").strip(),
        }
        try:
            result=engagement.send_welcome(CHAT_ID,cfg,telegram_json)
        except ValueError:
            note_failure("Welcome profile configuration",{})
            return False
        if result.get("ok"):
            pin_requested=os.environ.get("WELCOME_PIN_ENABLED")=="1"
            ledger["welcome"]={"status":"PUBLISHED","pin_status":"NOT_ATTEMPTED" if pin_requested else "SKIPPED_NOT_REQUESTED"}
            # Checkpoint publication before pinning, never store the message ID.
            checkpoint(ENGAGEMENT_LEDGER_FILE,ledger)
            print("[ENGAGEMENT] Welcome published once")
            if pin_requested:
                response=result.get("result",{})
                ident=response.get("message_id") if isinstance(response,dict) else None
                pin=engagement.pin_welcome(CHAT_ID,ident,telegram_json)
                ledger["welcome"]["pin_status"]=pin
                checkpoint(ENGAGEMENT_LEDGER_FILE,ledger)
                print("[ENGAGEMENT] Welcome pin status: "+pin)
                if pin in ("FAILED","UNCERTAIN"):
                    note_failure("Welcome pin requires review",{})
        else:
            ledger["welcome"]=failed_record(previous,result)
            checkpoint(ENGAGEMENT_LEDGER_FILE,ledger)
            note_failure("Welcome delivery",result)
        # Never send more than one optional engagement post in the same run.
        return True
    now=datetime.now(IST)
    if not weekly_enabled or now.weekday()!=6 or (now.hour,now.minute)<(18,0):
        return False
    slot_time=now.replace(hour=18,minute=0,second=0,microsecond=0)
    if slot_time<parse_cutover():
        return False
    week=engagement.week_key(now)
    prior=ledger["weeks"].get(week,{})
    if not can_attempt(prior):
        return False
    religious,media=roundup_links(now)
    text=engagement.build_roundup(religious,media)
    if not text:
        print("[ENGAGEMENT] No eligible confirmed source records for weekly recap")
        return False
    result=engagement.send_roundup(CHAT_ID,text,telegram_json)
    ledger["weeks"][week]={"status":"PUBLISHED"} if result.get("ok") else failed_record(prior,result)
    checkpoint(ENGAGEMENT_LEDGER_FILE,ledger)
    if result.get("ok"):
        print("[ENGAGEMENT] Weekly recap published")
    else:
        note_failure("Weekly recap delivery",result)
    return True


def parse_cutover():
    if DRY_RUN and not CUTOVER_UTC:
        return datetime(1970,1,1,tzinfo=timezone.utc)
    value=datetime.fromisoformat(CUTOVER_UTC.replace("Z","+00:00"))
    if value.tzinfo is None or value.utcoffset()!=timedelta(0) or value>datetime.now(timezone.utc):
        raise ValueError("Cutover must be a valid past UTC datetime")
    return value


def validate_runtime():
    if TEST_MODE!="none":
        raise ValueError("Only normal or dry-run mode is supported")
    if DRY_RUN:
        return
    if not BOT_ENABLED and not (BOOTSTRAP_ONLY and BOOTSTRAP_ALLOWED):
        raise ValueError("Live activation is disabled")
    parse_cutover()
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",CHANNEL_ID):
        raise ValueError("Valid channel configuration required")
    expected=public_state.identity(HASH_KEY)
    actual=load_json(IDENTITY_FILE,None)
    if actual is None:
        if not BOOTSTRAP_ONLY or load_json(YT_LEDGER_FILE,{}) or load_json(CONTENT_LEDGER_FILE,{"slots":{},"used":{}}).get("slots"):
            raise ValueError("Dedup identity missing; migrate or bootstrap before activation")
    elif actual!=expected:
        raise ValueError("Dedup key changed or state identity corrupted")
    public_state.youtube_ledger(load_json(YT_LEDGER_FILE,{}))
    public_state.content_ledger(load_json(CONTENT_LEDGER_FILE,{"slots":{},"used":{}}))
    if not BOOTSTRAP_ONLY and (not BOT_TOKEN or not CHAT_ID):
        raise ValueError("Telegram credentials unavailable")


def main() -> int:
    global TELEGRAM_BLOCK, MEDIA_BUDGET, GROUP_COLLECT
    RUN_ERRORS.clear()
    RECENT_RSS_ENTRIES.clear()
    RECENT_META_ENTRIES.clear()
    TELEGRAM_BLOCK=None
    try:
        validate_runtime()
        if not DRY_RUN and not BOOTSTRAP_ONLY:
            cooldown=public_state.cooldown(load_json(TELEGRAM_COOLDOWN_FILE,{}))
            if cooldown.get("retry_at",0)>time.time():
                print("[WARN] Telegram rate limit active; no sends this run")
                return 1
    except (ValueError,OSError,TypeError,KeyError):
        print("[ERROR] Invalid activation, configuration or public ledger; no sends")
        return 1

    def run_stage(label,func):
        try:
            return func()
        except Exception:
            note_failure(label,{})
            return False

    MEDIA_BUDGET=MAX_MEDIA_ANNOUNCEMENTS_PER_RUN
    GROUP_COLLECT=not DRY_RUN and not BOOTSTRAP_ONLY
    try:
        yt_changed=run_stage("YouTube RSS",process_youtube_rss)
        if BOOTSTRAP_ONLY:
            print(f"[DONE] bootstrap yt_changed={yt_changed}")
            return int(bool(RUN_ERRORS))
        changed=run_stage("Scheduled content",process_scheduled_content)
        meta_changed=run_stage("Optional Meta media",process_meta)
        grouped_changed=run_stage("Grouped media delivery",process_grouped_media) if GROUP_COLLECT else False
        engagement_changed=run_stage("Optional engagement",process_engagement)
        print(f"[DONE] yt_changed={yt_changed}, content_changed={changed}, meta_changed={meta_changed}, grouped_changed={grouped_changed}, engagement_changed={engagement_changed}")
        return int(bool(RUN_ERRORS))
    finally:
        MEDIA_BUDGET=None
        GROUP_COLLECT=False


if __name__=="__main__":
    sys.exit(main())
