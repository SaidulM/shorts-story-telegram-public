"""Conservative cross-platform matching. Raw metadata is runtime-only."""
import re
from itertools import combinations
import unicodedata
import urllib.parse
from datetime import timedelta

WAIT_MINUTES=75
MATCH_MINUTES=60
BUCKET_SECONDS=900
MAX_GROUP_HISTORY=128
MARKER_RE=re.compile(r"(?<!\w)#mirror_([A-Za-z0-9_]{6,48})(?!\w)",re.I)
URL_RE=re.compile(r"https://[^\s<>\"']+",re.I)
TOPICS={
 "musa":("musa","moses","मूसा","মুসা"),
 "yusuf":("yusuf","yousuf","joseph","यूसुफ","ইউসুফ"),
 "ibrahim":("ibrahim","abraham","इब्राहीम","ইব্রাহিম"),
 "jumuah":("jumma","jummah","juma","jumuah","jumu'ah","friday","fridays","जुम्मा","जुमा","शुक्रवार","জুম্মা","জুমা","শুক্রবার"),
 "ramadan":("ramadan","ramzan","रमज़ान","রমজান"),
 "mahdi":("mahdi","मेहदी","মাহদি"),
 "dajjal":("dajjal","दज्जाल","দাজ্জাল"),
 "sajdah":("sajdah","sajda","prostration","सजदा","সিজদা"),
 "parents":("parents","walidain","माता-पिता","মা-বাবা"),
}
TERMS={
 "mother":("maa","ma","mother","walida","माँ","मां","माता","মা"),
 "child":("bachcha","bachche","baccha","baby","child","son","बच्चा","बच्चे","শিশু","সন্তান"),
 "river":("nadi","river","nile","नील","नदी","নদী"),
 "basket":("tokri","basket","टोकरी","ঝুড়ি"),
 "calendar":("calendar","कैलेंडर","ক্যালেন্ডার"),
 "father":("abbu","father","walid","पिता","अब्बू","বাবা"),
 "year":("saal","year","साल","বছর"),
 "consistency":("consistent","consistency","regular","regularity","istiqamah","नियमित","নিয়মিত"),
 "deeds":("amal","deeds","actions","अमल","আমল"),
}
STOP=set(("islam islamic quran hadeeth hadith allah prophet hazrat sahih sunnah reminder reels shorts video "
 "channel youtube facebook instagram follow subscribe share comment amazing beautiful today daily "
 "watch please official story stories kahani ka ki ke ko se hai hain kya kyun mein par ek aur apne apni "
 "reminders lessons lesson authentic faith life blessed blessings motivation spiritual inspiring viral good best save join like comment "
 "that with this from about have will were your our their into when then what why how "
 "urdu hindi bengali english reference surah ayat verse source ayah bukhari muslim").split())

def words(text):
    text=unicodedata.normalize("NFKC",str(text)).casefold()
    text=URL_RE.sub(" ",text)
    text=re.sub(r"[#@][\w_]+"," ",text)
    return re.findall(r"[^\W_]+",text,re.UNICODE)

def aliases(text,mapping):
    normalized=unicodedata.normalize("NFKC",str(text)).casefold()
    found=set()
    for label,variants in mapping.items():
        if any(re.search(r"(?<!\w)"+re.escape(v.casefold())+r"(?!\w)",normalized) for v in variants):
            found.add(label)
    return found

def references(text):
    text=unicodedata.normalize("NFKC",str(text)).casefold()
    result=set()
    for m in re.finditer(r"(?:https://(?:www\.)?quran\.com/|(?:qur['’]?an|surah|ayat|ayah|कुरआन|কুরআন)[^\n]{0,65}?)([0-9]{1,3})\s*[:/]\s*([0-9]{1,3})(?:\s*[-–—]\s*([0-9]{1,3}))?",text):
        a,b,c=m.groups(); c=c or b
        if 1<=int(a)<=114 and 1<=int(b)<=int(c)<=286:
            result.add("quran:"+str(int(a))+":"+str(int(b))+"-"+str(int(c)))
    for m in re.finditer(r"(?:sahih\s+)?(?:al[-\s])?(bukhari|muslim)\s*[:# /-]?\s*([0-9]{1,6})([a-z]?)\b",text):
        coll,number,suffix=m.groups();result.add(coll+":"+str(int(number))+suffix)
    return result

def youtube_links(text):
    ids=set()
    for url in URL_RE.findall(str(text)):
        try:
            u=urllib.parse.urlsplit(url.rstrip(".,;!?)"))
            if u.scheme!="https" or u.username or u.password or u.port not in (None,443): continue
            if u.hostname in ("youtube.com","www.youtube.com","m.youtube.com"):
                if u.path=="/watch": ident=urllib.parse.parse_qs(u.query).get("v",[""])[0]
                elif u.path.startswith("/shorts/"): ident=u.path.split("/")[2]
                else: continue
            elif u.hostname=="youtu.be": ident=u.path.strip("/")
            else: continue
            if re.fullmatch(r"[A-Za-z0-9_-]{11}",ident): ids.add(ident)
        except (ValueError,IndexError): continue
    return ids

def strip_marker(text):
    return MARKER_RE.sub("",str(text)).strip()

def describe(item):
    """Attach explicit and conservative exact anchors to a runtime candidate."""
    body="\n".join(str(item.get(k,"")) for k in ("title","description","caption"))
    markers={m.casefold() for m in MARKER_RE.findall(body)}
    marker=next(iter(markers)) if len(markers)==1 else ""
    canonical=item["id"] if item["platform"]=="youtube" else ""
    if item["platform"]!="youtube":
        urls=youtube_links(body)
        if len(urls)==1: canonical=next(iter(urls))
    anchors={}
    if marker: anchors["marker:"+marker]=4
    if canonical and item["kind"]=="video": anchors["youtube:"+canonical]=4
    for piece in re.split(r"[\n.!?।]+",body)[:12]:
        tokens=words(piece)
        normalized=" ".join(tokens)
        if 7<=len(tokens)<=30 and 40<=len(normalized)<=220 and len(set(tokens)-STOP)>=4 and not re.match(r"^(?:follow|subscribe|share|save|like|comment|join|watch|please|dont forget)\b",normalized):
            # Exact sentence, never a loose similarity score.
            anchors["phrase:"+normalized]=3
    topic=aliases(body,TOPICS)
    alias_terms=aliases(body,TERMS)
    general={w for w in words(body) if (len(w)>=5 or (w.isdigit() and 2<=len(w)<=4)) and w not in STOP}
    # Canonical topic + another meaningful shared term + exact scripture citation.
    # This is intentionally stricter than a reference/time or topic-only match.
    refs=sorted(references(body))[:6]
    reference_numbers={n for ref in refs for n in re.findall(r"[0-9]+",ref)}
    topic_words={w for variants in TOPICS.values() for variant in variants for w in words(variant)}
    distinctive=sorted((alias_terms|{x for x in general if x.isdigit() and len(x)>=2})-topic-reference_numbers-{"year"})[:20]
    rare=sorted(general-topic-topic_words-reference_numbers-STOP-{"qasas","quranic","sahih","bukhari","muslim"})[:10]
    for ref in refs:
        for t in sorted(topic):
            # An explicit semantic term (such as mother/river/calendar) or
            # independently shared number can accompany a canonical topic.
            for term in distinctive:
                anchors["ref-topic-term:"+ref+"|"+t+"|"+term]=2
            # Unclassified words require two independent exact terms, not one
            # generic overlap. This is still conservative, not fuzzy matching.
            for a,b in combinations(rare,2):
                anchors["ref-topic-pair:"+ref+"|"+t+"|"+a+"|"+b]=2
    result=dict(item)
    result.update({"anchors":anchors,"marker":marker,"canonical":canonical})
    return result

def compatible(a,b):
    return (a["kind"]==b["kind"] and a["platform"]!=b["platform"]
      and abs(a["published"]-b["published"])<=timedelta(minutes=MATCH_MINUTES)
      and not (a["marker"] and b["marker"] and a["marker"]!=b["marker"])
      and not (a["canonical"] and b["canonical"] and a["canonical"]!=b["canonical"]))

def group_candidates(items):
    """Select only mutually compatible, unique, common-anchor groups."""
    remaining={x["key"]:x for x in sorted(items,key=lambda x:(x["published"],x["platform"],x["key"]))}
    groups=[]
    while remaining:
        seed=next(iter(remaining.values()))
        proposals={}
        for anchor,strength in seed["anchors"].items():
            buckets={seed["platform"]:[seed]}
            for candidate in items:
                if candidate["key"]==seed["key"] or anchor not in candidate["anchors"] or candidate["kind"]!=seed["kind"] or abs(seed["published"]-candidate["published"])>timedelta(minutes=MATCH_MINUTES):
                    continue
                if seed["marker"] and candidate["marker"] and seed["marker"]!=candidate["marker"]:
                    continue
                if candidate["platform"]==seed["platform"] or compatible(seed,candidate):
                    buckets.setdefault(candidate["platform"],[]).append(candidate)
            if len(buckets)<2 or any(len(values)!=1 for values in buckets.values()):
                continue
            group=[values[0] for values in buckets.values()]
            if any(x["key"] not in remaining for x in group): continue
            if any(not compatible(a,b) for i,a in enumerate(group) for b in group[i+1:]):
                continue
            ids=tuple(sorted(x["key"] for x in group))
            proposals[ids]=max(proposals.get(ids,0),strength)
        if proposals:
            rank=max((len(ids),strength) for ids,strength in proposals.items())
            best=[ids for ids,strength in proposals.items() if (len(ids),strength)==rank]
            if len(best)==1:
                group=[remaining.pop(k) for k in best[0]]
                groups.append(group)
                continue
        groups.append([remaining.pop(seed["key"])])
    return groups

def common_anchors(group):
    common=set.intersection(*(set(x["anchors"]) for x in group)) if group else set()
    return sorted(common,key=lambda a:(-min(x["anchors"][a] for x in group),a))[:40]

def ready(group,expected,now):
    present={x["platform"] for x in group}
    return expected<=present or now>=min(x["published"] for x in group)+timedelta(minutes=WAIT_MINUTES)

def bucket(item):
    return int(item["published"].timestamp())//BUCKET_SECONDS

def group_record(group,members,status,hash_value):
    # Persist only keyed hashes and status; no raw dates, IDs, URLs or text.
    anchors=common_anchors(group)
    low=max(bucket(x) for x in group)-4
    high=min(bucket(x) for x in group)+4
    matches={hash_value("match",group[0]["kind"]+"|"+anchor+"|"+str(b)) for anchor in anchors for b in range(low,high+1)}
    record={"status":status,"kind":group[0]["kind"],"members":sorted(set(members)),"platforms":sorted({x["platform"] for x in group if x["key"] in members}),"matches":sorted(matches)}
    markers={x["marker"] for x in group if x["marker"]}
    canonical={x["canonical"] for x in group if x["canonical"]}
    if len(markers)==1:record["marker"]=hash_value("marker",next(iter(markers)))
    if len(canonical)==1:record["canonical"]=hash_value("canonical",next(iter(canonical)))
    return record

def previous_group(item,ledger,hash_value):
    exact=[r for r in ledger.values() if item["key"] in r["members"]]
    if exact: return exact[0],True
    keys={hash_value("match",item["kind"]+"|"+a+"|"+str(bucket(item))) for a in item["anchors"]}
    marker=hash_value("marker",item["marker"]) if item["marker"] else ""
    canonical=hash_value("canonical",item["canonical"]) if item["canonical"] else ""
    found=[]
    for r in ledger.values():
        if r.get("kind")!=item["kind"]:continue
        if marker and r.get("marker") and marker!=r["marker"]:continue
        if canonical and r.get("canonical") and canonical!=r["canonical"]:continue
        explicit=(marker and marker==r.get("marker")) or (canonical and canonical==r.get("canonical"))
        if explicit or (item["platform"] not in r.get("platforms",[]) and keys.intersection(r["matches"])):
            found.append(r)
    return (found[0],False) if len(found)==1 else (None,False)

def grouped_caption(group):
    preferred=next((x for x in group if x["platform"]=="youtube"),group[0])
    title=strip_marker(preferred.get("title") or preferred.get("caption") or "")
    title=URL_RE.sub("",title)
    title=" ".join(title.split())[:600]
    header="🎬 New video update" if preferred["kind"]=="video" else "🖼 New photo update"
    return header+("\n\n"+title if title else "")+"\n\nOpen the original publication below."

def send_group(group,chat,send,thumbnail):
    platform_order={"youtube":0,"facebook":1,"instagram":2}
    items=sorted(group,key=lambda x:platform_order[x["platform"]])
    labels={"youtube":"▶ YouTube","facebook":"Facebook","instagram":"Instagram"}
    markup={"inline_keyboard":[[{"text":labels[x["platform"]],"url":x["link"]} for x in items]]}
    caption=grouped_caption(items)
    yt=next((x for x in items if x["platform"]=="youtube"),None)
    picture=thumbnail(yt["id"]) if yt else next((x.get("photo") for x in items if x.get("photo")),"")
    if picture:
        result=send("sendPhoto",{"chat_id":chat,"photo":picture,"caption":caption,"reply_markup":markup})
        if result.get("ok") or result.get("delivery_uncertain") or result.get("error_code")!=400:
            return result
    return send("sendMessage",{"chat_id":chat,"text":caption,"reply_markup":markup,"link_preview_options":{"is_disabled":True}})
