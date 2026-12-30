"""Source-backed, deterministic Islamic reading and quiz composer.
No LLM, credentials, bulk scraping, or fabricated religious interpretation.
QuranEnc terms: https://quranenc.com/en/home/api/terms
HadeethEnc terms/API: https://hadeethenc.com/en/api-docs
"""
import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime

MAX_REQUESTS = 28
MAX_BYTES = 1_000_000
LANGS = ("en", "hi", "bn")
HEADINGS = {"en":"ENGLISH","hi":"हिन्दी","bn":"বাংলা"}
QURAN_EDITIONS = {"en":"english_rwwad", "hi":"hindi_omari", "bn":"bengali_rwwad"}
EDITIONS = {
    "english_rwwad":"Rowwad Translation Center",
    "hindi_omari":"Azizul Haq Al-Omari",
    "bengali_rwwad":"Rowwad Translation Center",
}
# Category pages (provider's own classification); source still must be Sahih.
SAFE_CATEGORIES = (282, 265)  # Praiseworthy Morals; Virtues
THEMES = (
    ("friday", ("jumma", "jumuah", "jumu'ah", "friday", "जुम्मा", "जुमा", "জুম্মা", "জুমা"), "Friday"),
    ("prayer", ("namaz", "salah", "salat", "prayer", "sajdah", "नमाज़", "নামাজ", "সালাত"), "prayer"),
    ("charity", ("sadqa", "sadaqa", "sadaqah", "zakat", "charity", "दान", "সাদাকা", "যাকাত"), "charity"),
    ("family", ("parents", "mother", "father", "walid", "maa baap", "माता", "माँ", "মা-বাবা", "বাবা"), "parents"),
    ("patience", ("sabr", "patience", "hardship", "mushkil", "सब्र", "সবর", "ধৈর্য"), "patience"),
    ("gratitude", ("shukr", "gratitude", "nemat", "ne'mat", "blessings", "शुक्र", "কৃতজ্ঞতা"), "gratitude"),
    ("forgiveness", ("tauba", "tawbah", "forgiveness", "maafi", "mercy", "रहमत", "माफ़", "ক্ষমা", "তওবা"), "forgiveness"),
    ("speech", ("gheebat", "ghibat", "backbiting", "zuban", "words", "ग़ीबत", "গীবত", "কথা"), "good words"),
    ("dua", ("dua", "du'a", "supplication", "zikr", "dhikr", "दुआ", "দোয়া", "দোয়া"), "supplication"),
    ("kindness", ("kindness", "gentle", "adab", "akhlaq", "insaniyat", "अख़लाक़", "দয়া", "নম্র"), "kindness"),
)
# A topical Qur'an link is chosen only from a checked explicit reference.
QURAN_TOPICS = {
    "friday": ((62, 9), (62, 10)),
    "prayer": ((2,153), (20,14)), "charity": ((2,263),(2,261)),
    "family": ((17,23),(17,24)), "patience": ((2,153),(94,5),(94,6)),
    "gratitude": ((14,7),(31,12)), "forgiveness": ((39,53),(24,22)),
    "speech": ((49,11),(49,12)), "dua": ((13,28),(2,186)),
    "kindness": ((16,90),(25,63)),
}
# Complete chapters for the neutral reading series (not isolated legal verses).
SHORT_CHAPTER_COUNTS = dict(zip(range(93,115),(11,8,8,19,5,8,8,11,11,8,3,9,5,4,7,3,6,3,5,4,5,6)))
SHORT_CHAPTERS = tuple(SHORT_CHAPTER_COUNTS)
# Transliteration refers only to the dua within the ayah. The entire unmodified
# translation + footnotes and full Arabic original are displayed for context.
DUAS = (
    ((2,201), "Rabbana atina fi al-dunya hasanatan wa fi al-akhirati hasanatan wa qina 'adhaba al-nar."),
    ((3,8), "Rabbana la tuzigh qulubana ba'da idh hadaytana wa hab lana min ladunka rahmatan innaka anta al-Wahhab."),
    ((7,23), "Rabbana zalamna anfusana wa in lam taghfir lana wa tarhamna lanakunanna mina al-khasirin."),
    ((20,114), "Rabbi zidni 'ilma."),
    ((21,87), "La ilaha illa anta subhanaka inni kuntu mina al-zalimin."),
    ((23,118), "Rabbi ighfir warham wa anta khayru al-rahimin."),
    ((25,74), "Rabbana hab lana min azwajina wa dhurriyyatina qurrata a'yunin waj'alna lil-muttaqina imama."),
    ((14,40), "Rabbi ij'alni muqima al-salati wa min dhurriyyati rabbana wa taqabbal du'a."),
    ((14,41), "Rabbana ighfir li wa li-walidayya wa lil-mu'minina yawma yaqumu al-hisab."),
    ((59,10), "Rabbana ighfir lana wa li-ikhwanina alladhina sabaquna bil-imani wa la taj'al fi qulubina ghillan lilladhina amanu rabbana innaka ra'ufun rahim."),
)
PROMPTS = {
    "reminder": "Read the source in context. / पूरा संदर्भ पढ़ें। / সম্পূর্ণ প্রেক্ষাপট পড়ুন।",
    "nasihat": "Reflect before sleep and read the source in context. / सोने से पहले विचार करें और संदर्भ पढ़ें। / ঘুমের আগে ভাবুন ও প্রেক্ষাপট পড়ুন।",
    "dua": "Read the supplication within this verse; no promised worldly outcome. / आयत में दुआ पढ़ें। / আয়াতের দোয়াটি পড়ুন।",
}
class SourceUnavailable(ValueError):
    pass

def stable_order(values, seed):
    return sorted(values, key=lambda item: hashlib.sha256((seed + str(item)).encode()).digest())

def choose_topic(entries, now, *, prefer_friday=False):
    if prefer_friday and now.weekday() == 4:
        return "friday"
    # Prefer today's actual published video; never trust its factual claims.
    today_text = []
    from datetime import datetime
    for item in entries:
        try:
            published = datetime.fromisoformat(item["published_at"].replace("Z","+00:00")).astimezone(now.tzinfo)
            if published.date() == now.date() and published <= now:
                today_text.append((published, item.get("title",""), item.get("description","")))
        except (KeyError, ValueError, TypeError):
            continue
    for _, title, description in sorted(today_text, reverse=True)[:3]:
        for text in (title, description[:500]):
            normalized = text.casefold()
            for theme, words, _ in THEMES:
                if any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", normalized) for w in words):
                    return theme
    return "friday" if now.weekday() == 4 else "general"

def normal_ar(value):
    return re.sub(r"[\u064b-\u065f\u0670\u0640]", "", str(value)).strip()

def require_text(value, max_len=18000):
    if not isinstance(value, str) or not value.strip() or len(value) > max_len or any(ord(c)<32 and c not in "\n\t\r" for c in value):
        raise SourceUnavailable("Unexpected source text")
    return value

def visible_html(value):
    # Escape text unchanged, never trust source markup as Telegram HTML.
    return html.escape(require_text(value), quote=False)

def safe_hadith_grade(data):
    # HadeethEnc grades in EN and Arabic must agree. Only the two Sahih
    # collections (or agreed upon) are eligible; no Hasan/Daif/unknown.
    if str(data.get("grade","")).strip().lower() != "authentic" or normal_ar(data.get("grade_ar")) != "صحيح":
        return None
    attribution = normal_ar(data.get("attribution_ar"))
    if attribution in ("متفق عليه", "رواه البخاري ومسلم"):
        return 2
    if attribution in ("رواه البخاري", "البخاري"):
        return 0
    if attribution in ("رواه مسلم", "مسلم"):
        return 1
    return None

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class SourceEngine:
    def __init__(self, max_requests=MAX_REQUESTS, timeout=7, opener=None, cooldowns=None, save_cooldowns=None):
        self.remaining = max_requests
        self.timeout = timeout
        self.deadline = time.monotonic() + 95
        self.opener = opener or urllib.request.build_opener(NoRedirect()).open
        self.cache = {}
        self.cooldowns = cooldowns if cooldowns is not None else {}
        self.save_cooldowns = save_cooldowns
        self.unavailable_hosts = {host for host, until in self.cooldowns.items() if until > time.time()}

    def get(self, host, path, query=None):
        if host not in ("quranenc.com","hadeethenc.com") or not path.startswith("/api/v1/"):
            raise SourceUnavailable("Unapproved source endpoint")
        url = "https://" + host + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        if url in self.cache:
            return self.cache[url]
        if self.remaining <= 0 or time.monotonic()>=self.deadline or host in self.unavailable_hosts:
            raise SourceUnavailable("Source request budget exhausted or endpoint unavailable")
        self.remaining -= 1
        try:
            req = urllib.request.Request(url, headers={"User-Agent":"IslamicReminderBot/1.0 (educational source reading)", "Accept":"application/json"})
            with self.opener(req, timeout=min(self.timeout,max(0.5,self.deadline-time.monotonic()))) as resp:
                final = urllib.parse.urlsplit(resp.geturl())
                if final.scheme != "https" or final.hostname != host or not final.path.startswith("/api/v1/"):
                    raise SourceUnavailable("Unexpected source redirect")
                if getattr(resp,"status",200)==204 and host=="hadeethenc.com":
                    self.cache[url]=[]
                    return []
                raw = resp.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise SourceUnavailable("Source response too large")
                if "application/json" not in resp.headers.get("Content-Type","").lower():
                    raise SourceUnavailable("Non-JSON response")
                data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                self.unavailable_hosts.add(host)
            if exc.code==429 or (exc.code==503 and exc.headers and exc.headers.get("Retry-After")):
                raw=exc.headers.get("Retry-After","") if exc.headers else ""
                try:
                    seconds=max(1,int(raw))
                except (ValueError,TypeError):
                    try:
                        seconds=max(1,parsedate_to_datetime(raw).timestamp()-time.time())
                    except (ValueError,TypeError,OverflowError,AttributeError):
                        seconds=1800
                self.cooldowns[host]=time.time()+seconds
                if self.save_cooldowns:
                    self.save_cooldowns(self.cooldowns)
            print(f"[SOURCE] {host}: HTTP {exc.code}; provider/candidate unavailable")
            # A rejected provider is not hammered. 429 is deferred for this run.
            raise SourceUnavailable("Source HTTP rejection") from exc
        except (OSError, ValueError, TypeError) as exc:
            self.unavailable_hosts.add(host)
            print(f"[SOURCE] {host}: {type(exc).__name__}; provider unavailable for this run")
            raise SourceUnavailable("Source unavailable") from exc
        self.cache[url] = data
        return data

    def versions(self):
        result = {}
        for lang, key in QURAN_EDITIONS.items():
            data = self.get("quranenc.com", f"/api/v1/translations/list/{lang}")
            if not isinstance(data, dict) or not isinstance(data.get("translations"),list):
                raise SourceUnavailable("Unexpected translation catalogue")
            found = [x for x in data["translations"] if isinstance(x,dict) and x.get("key")==key and x.get("language_iso_code")==lang]
            if len(found)!=1:
                raise SourceUnavailable("Approved translation edition unavailable")
            version = found[0].get("version")
            if not isinstance(version,str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}",version):
                raise SourceUnavailable("Unrecognized translation version")
            result[lang] = version
        return result

    def quran_record(self, ref, kind, transliteration=None):
        sura, aya = ref
        versions = self.versions()
        rows = {}
        arabic = None
        for lang,key in QURAN_EDITIONS.items():
            endpoint = f"/api/v1/translation/aya/{key}/{sura}/{aya}" if aya else f"/api/v1/translation/sura/{key}/{sura}"
            data = self.get("quranenc.com", endpoint)
            result = data.get("result") if isinstance(data,dict) else None
            if aya and isinstance(result,dict):
                result = [result]
            if not isinstance(result,list) or not result or len(result)>20:
                raise SourceUnavailable("Unexpected verse response")
            if aya and len(result)!=1:
                raise SourceUnavailable("Unexpected single verse response")
            numbers = []
            local_arabic = []
            texts = []
            for item in result:
                if not isinstance(item,dict) or str(item.get("sura"))!=str(sura):
                    raise SourceUnavailable("Mismatched chapter")
                n = int(item.get("aya"))
                if aya and n!=aya:
                    raise SourceUnavailable("Mismatched verse")
                numbers.append(n)
                local_arabic.append(require_text(item.get("arabic_text")))
                # Preserve ALL translation and footnotes as returned, without truncation.
                texts.append(visible_html(item.get("translation")))
                notes=item.get("footnotes")
                if notes:
                    texts.append(visible_html(notes))
            if not aya and numbers!=list(range(1,SHORT_CHAPTER_COUNTS.get(sura,0)+1)):
                raise SourceUnavailable("Incomplete chapter sequence")
            if arabic is not None and local_arabic!=arabic:
                raise SourceUnavailable("Arabic texts disagree across editions")
            arabic=local_arabic
            rows[lang]="\n".join(texts)
        ref_label=f"{sura}:{aya}" if aya else f"Surah {sura}"
        link=f"https://quran.com/{sura}/{aya}" if aya else f"https://quran.com/{sura}"
        source_id=f"QURAN-{sura}-{aya or 'FULL'}"
        parts=[f"<b>🌙 {'EVENING DUA · 7:00 PM' if kind=='dua' else ('TONIGHT’S NASIHAT · 8:00 PM · QURAN READING' if kind=='nasihat' else 'QURAN READING')} | {ref_label}</b>", PROMPTS[kind]]
        if transliteration:
            parts.extend(["<b>Arabic (complete verse)</b>", visible_html("\n".join(arabic)), "<b>Supplication transliteration (within this verse)</b>", html.escape(transliteration)])
        for lang in LANGS:
            parts.extend([f"<b>🔹 {HEADINGS[lang]} — translation of meanings</b>",rows[lang],f"{EDITIONS[QURAN_EDITIONS[lang]]} · QuranEnc.com v{versions[lang]}"])
        parts.extend([f'📖 <a href="{link}">Quran {ref_label}: read in context</a>', "Source and publisher: QuranEnc.com"])
        message="\n\n".join(parts)
        if len(message)>3900:
            raise SourceUnavailable("Complete source text exceeds Telegram limit")
        return {"id":source_id,"message":message,"source_url":link,"source_origin":"QuranEnc.com","version":versions,"kind":kind,"auto_sourced":True}

    def list_hadith(self, theme, seed):
        if theme!="general":
            phrase=next((v[2] for v in THEMES if v[0]==theme),None)
            if phrase:
                data=self.get("hadeethenc.com","/api/v1/hadeeths/search/",{"phrase":phrase,"language":"en"})
                if not isinstance(data,list):
                    raise SourceUnavailable("Unexpected topical search result")
                ids=[str(r.get("id")) for r in data if isinstance(r,dict) and re.fullmatch(r"[0-9]{1,10}",str(r.get("id","")))]
                if ids:
                    return list(dict.fromkeys(ids))
        # Fall back to one *page* of an official topical category, not a bulk crawl.
        category=stable_order(SAFE_CATEGORIES,seed)[0]
        base={"language":"en","category_id":category,"page":1,"per_page":20}
        data=self.get("hadeethenc.com","/api/v1/hadeeths/list/",base)
        if not isinstance(data,dict) or not isinstance(data.get("meta"),dict):
            raise SourceUnavailable("Unexpected Hadith category")
        count=int(data["meta"].get("last_page",0))
        if not 1<=count<=1000:
            raise SourceUnavailable("Unexpected category page count")
        page=int(hashlib.sha256(seed.encode()).hexdigest(),16)%count+1
        if page!=1:
            data=self.get("hadeethenc.com","/api/v1/hadeeths/list/",{**base,"page":page})
        if not isinstance(data,dict) or not isinstance(data.get("data"),list):
            raise SourceUnavailable("Unexpected category results")
        return [str(r["id"]) for r in data["data"] if isinstance(r,dict) and re.fullmatch(r"[0-9]{1,10}",str(r.get("id","")))]

    def hadith_record(self, item_id, kind):
        if not re.fullmatch(r"[0-9]{1,10}",str(item_id)):
            raise SourceUnavailable("Invalid Hadith ID")
        data=self.get("hadeethenc.com","/api/v1/hadeeths/one/",{"id":item_id,"language":"en"})
        if not isinstance(data,dict) or str(data.get("id"))!=str(item_id):
            raise SourceUnavailable("Mismatched Hadith ID")
        answer=safe_hadith_grade(data)
        if answer is None:
            raise SourceUnavailable("Hadith not confirmed Sahih Bukhari/Muslim")
        if not isinstance(data.get("translations"),list) or not set(LANGS).issubset(data["translations"]):
            raise SourceUnavailable("Complete multilingual edition unavailable")
        collection=("Sahih al-Bukhari","Sahih Muslim","Agreed upon (Bukhari & Muslim)")[answer]
        url=f"https://hadeethenc.com/en/browse/hadith/{item_id}"
        origin="HadeethEnc.com"
        if kind=="quiz":
            # A factual source-identification quiz, never a generated religious claim.
            title=require_text(data.get("title"),200)
            question=title+"\nWhich collection? / कौन-सा संग्रह? / কোন গ্রন্থ?"
            if len(question)>300:
                raise SourceUnavailable("Hadith title too long for quiz")
            options=["Bukhari / बुख़ारी / বুখারি","Muslim / मुस्लिम / মুসলিম","Both / दोनों / উভয়"]
            explanation=f"{collection}. Source: {origin} {url}"
            return {"id":f"HADITH-{item_id}","question":question,"options":options,"correct_option_id":answer,"explanation":explanation,"source_url":url,"source_origin":origin,"kind":"quiz","auto_sourced":True}
        texts={"en":data}
        for lang in ("hi","bn"):
            translation=self.get("hadeethenc.com","/api/v1/hadeeths/one/",{"id":item_id,"language":lang})
            if (not isinstance(translation,dict) or str(translation.get("id"))!=str(item_id)
                or normal_ar(translation.get("grade_ar"))!="صحيح"
                or normal_ar(translation.get("attribution_ar"))!=normal_ar(data.get("attribution_ar"))
                or require_text(translation.get("hadeeth_ar"))!=require_text(data.get("hadeeth_ar"))):
                raise SourceUnavailable("Translated Hadith metadata disagrees")
            texts[lang]=translation
        parts=[f"<b>🌙 {'TONIGHT’S NASIHAT · 8:00 PM' if kind=='nasihat' else 'SAHIH HADITH REMINDER'}</b>",PROMPTS[kind]]
        for lang in LANGS:
            translated=texts[lang]
            parts.extend([f"<b>🔹 {HEADINGS[lang]}</b>", visible_html(translated.get("hadeeth"))])
        parts.extend([f"<b>Collection:</b> {html.escape(collection)} · Sahih (source grading)",f'📚 <a href="{url}">HadeethEnc.com — full text, source and explanation</a>'])
        message="\n\n".join(parts)
        if len(message)>3900:
            raise SourceUnavailable("Complete Hadith text exceeds Telegram limit")
        return {"id":f"HADITH-{item_id}","message":message,"source_url":url,"source_origin":origin,"kind":kind,"auto_sourced":True}

    def choose(self, kind, slot_name, date, topic, used, previous_id=None):
        seed=f"{date}/{slot_name}/{topic}"
        # Retrying a selected source record re-fetches the exact source, never silently substitutes.
        if previous_id and previous_id.startswith("HADITH-"):
            return self.hadith_record(previous_id[7:],kind)
        if previous_id and previous_id.startswith("QURAN-"):
            _,a,b=previous_id.split("-")
            ref=(int(a),None if b=="FULL" else int(b))
            transliteration=dict(DUAS).get(ref) if kind=="dua" else None
            if kind=="dua" and not transliteration:
                raise SourceUnavailable("Unapproved dua reference")
            return self.quran_record(ref,kind,transliteration)
        if kind=="dua":
            choices=[(r,t) for r,t in DUAS if f"QURAN-{r[0]}-{r[1]}" not in used]
            if not choices:  # deliberate rotation of authentic dua, no invented replacement.
                from datetime import date as date_type
                choices=[DUAS[date_type.fromisoformat(date).toordinal()%len(DUAS)]]
            ref,transliteration=stable_order(choices,seed)[0]
            return self.quran_record(ref,"dua",transliteration)
        # Independent providers for text; quizzes never relabel an unverified answer.
        def try_quran():
            if "quranenc.com" in self.unavailable_hosts or self.remaining < 3:
                return None
            choices=list(QURAN_TOPICS.get(topic,()))+[(s,None) for s in stable_order(SHORT_CHAPTERS,seed)]
            for ref in [r for r in choices if f"QURAN-{r[0]}-{r[1] or 'FULL'}" not in used][:4]:
                ident=f"QURAN-{ref[0]}-{ref[1] or 'FULL'}"
                if ident in used:
                    continue
                try:
                    return self.quran_record(ref,kind)
                except (SourceUnavailable, TypeError, ValueError, KeyError):
                    if "quranenc.com" in self.unavailable_hosts:
                        break
            return None

        quran_first = kind=="reminder" and slot_name=="rem_1"
        if quran_first:
            record=try_quran()
            if record:
                return record
        try:
            candidate_ids=self.list_hadith(topic,seed)
        except (SourceUnavailable, ValueError, TypeError, KeyError):
            try:
                candidate_ids=self.list_hadith("general",seed)
            except (SourceUnavailable, ValueError, TypeError, KeyError):
                candidate_ids=[]
        # Reserve enough requests for the independent Quran translation fallback.
        reserve=6 if kind in ("reminder","nasihat") and not quran_first and "quranenc.com" not in self.unavailable_hosts else 0
        for ident in stable_order([i for i in candidate_ids if f"HADITH-{i}" not in used],seed)[:20]:
            if self.remaining < reserve + (1 if kind=="quiz" else 3):
                break
            try:
                return self.hadith_record(ident,kind)
            except (SourceUnavailable, TypeError, ValueError, KeyError):
                if "hadeethenc.com" in self.unavailable_hosts:
                    break
        if kind in ("reminder","nasihat") and not quran_first:
            record=try_quran()
            if record:
                return record
        raise SourceUnavailable("No new qualifying source record; use reviewed fallback")

# Offline fallback: Arabic supplications and plain-language meanings checked
# against the cited canonical verses. These are our own concise meanings, not
# QuranEnc translations; no publisher/version is falsely attributed.
DUA_FALLBACK = {
 (2,201): ("رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ",
            "Our Lord, grant us goodness in this life and the next, and protect us from the Fire.",
            "ऐ हमारे रब, हमें दुनिया और आख़िरत में भलाई दे और आग की यातना से बचा।",
            "হে আমাদের রব, ইহকাল ও পরকালে কল্যাণ দান করুন এবং আগুনের শাস্তি থেকে রক্ষা করুন।"),
 (7,23): ("رَبَّنَا ظَلَمْنَا أَنفُسَنَا وَإِن لَّمْ تَغْفِرْ لَنَا وَتَرْحَمْنَا لَنَكُونَنَّ مِنَ الْخَاسِرِينَ",
           "Our Lord, we wronged ourselves. Without Your forgiveness and mercy, we will be among the losers.",
           "ऐ हमारे रब, हमने अपने ऊपर ज़ुल्म किया। यदि तू हमें माफ़ न करे और दया न करे तो हम घाटा उठाने वालों में होंगे।",
           "হে আমাদের রব, আমরা নিজেদের প্রতি জুলুম করেছি। আপনি ক্ষমা ও দয়া না করলে আমরা ক্ষতিগ্রস্তদের অন্তর্ভুক্ত হব।"),
 (23,118): ("رَبِّ اغْفِرْ وَارْحَمْ وَأَنتَ خَيْرُ الرَّاحِمِينَ",
             "My Lord, forgive and show mercy; You are the best of the merciful.",
             "ऐ मेरे रब, क्षमा कर और दया कर; तू दया करने वालों में सबसे उत्तम है।",
             "হে আমার রব, ক্ষমা ও দয়া করুন; আপনিই দয়ালুদের মধ্যে সর্বোত্তম।"),
}

def fallback_dua(seed, used):
    refs=[ref for ref in DUA_FALLBACK if f"QURAN-{ref[0]}-{ref[1]}" not in used]
    if refs:
        ref=stable_order(refs,seed)[0]
    else:
        from datetime import date
        ref=list(DUA_FALLBACK)[date.fromisoformat(seed[:10]).toordinal()%len(DUA_FALLBACK)]
    arabic,en,hi,bn=DUA_FALLBACK[ref]
    source=f"https://quran.com/{ref[0]}/{ref[1]}"
    text=f"<b>🌙 EVENING DUA · 7:00 PM</b>\n\n{html.escape(arabic)}\n\n<b>Transliteration</b>\n{html.escape(dict(DUAS)[ref])}\n\n<b>🔹 ENGLISH (plain-language meaning)</b>\n{html.escape(en)}\n\n<b>🔹 हिन्दी (भावार्थ)</b>\n{html.escape(hi)}\n\n<b>🔹 বাংলা (অর্থ)</b>\n{html.escape(bn)}\n\n📖 <a href=\"{source}\">Quran {ref[0]}:{ref[1]}</a>\nReviewed offline fallback; read the full verse in context."
    return {"id":f"QURAN-{ref[0]}-{ref[1]}","message":text,"source_url":source,"source_origin":"Reviewed Quran fallback","kind":"dua","auto_sourced":True}
