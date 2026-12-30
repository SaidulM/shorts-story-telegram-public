"""Optional one-time welcome and weekly recap; no private links or message IDs persisted."""
import html
import re
import urllib.parse
from datetime import timedelta

PIN_STATES={"PINNED","SKIPPED_EXISTING","SKIPPED_PERMISSION","SKIPPED_NOT_REQUESTED","FAILED","UNCERTAIN","NOT_ATTEMPTED"}

def valid_profile(value,platform):
    if not isinstance(value,str) or not 1<=len(value)<=512 or any(ord(c)<32 for c in value):
        return ""
    try:
        u=urllib.parse.urlsplit(value)
        if u.scheme!="https" or u.username or u.password or u.port not in (None,443) or u.fragment or "%" in u.path:
            return ""
    except ValueError:
        return ""
    host=u.hostname or ""; path=u.path
    if platform=="youtube":
        if host not in ("youtube.com","www.youtube.com") or u.query:
            return ""
        if not re.fullmatch(r"/(?:@[A-Za-z0-9_.-]{3,100}|channel/UC[A-Za-z0-9_-]{22})/?",path):
            return ""
    elif platform=="facebook":
        if host not in ("facebook.com","www.facebook.com"):
            return ""
        if path=="/profile.php":
            if not re.fullmatch(r"id=[0-9]{1,30}",u.query): return ""
        elif u.query or not re.fullmatch(r"/[A-Za-z0-9.]{3,100}/?",path) or path.strip("/").lower() in ("reel","watch","groups","stories","login","share","pages","profile.php","l.php","sharer.php","login.php","dialog","redirect"):
            return ""
    elif platform=="instagram":
        if host not in ("instagram.com","www.instagram.com") or u.query or not re.fullmatch(r"/[A-Za-z0-9._]{1,30}/?",path) or path.strip("/").lower() in ("p","reel","reels","stories","explore","accounts","direct"):
            return ""
    else: return ""
    return value

def profile_buttons(config):
    buttons=[]
    names={"youtube":"YouTube","facebook":"Facebook","instagram":"Instagram"}
    for key in names:
        value=config.get(key,"")
        if value:
            url=valid_profile(value,key)
            if not url: raise ValueError("Invalid configured public profile URL")
            buttons.append({"text":names[key],"url":url})
    if not buttons: raise ValueError("No valid public profile configured")
    return {"inline_keyboard":[buttons]}

WELCOME_TEXT=(
    "🌙 <b>Welcome | Islamic reminders</b>\n\n"
    "Daily Quran and authentic Hadith references, quizzes, evening dua and Nasihat. "
    "Read the sources, reflect, and share only what benefits others.\n\n"
    "🔹 <b>हिन्दी:</b> रोज़ कुरआन और सहीह हदीस से जुड़े संदेश, क्विज़ और शाम की दुआ। स्रोत पढ़ें और नेक बात साझा करें।\n\n"
    "🔹 <b>বাংলা:</b> প্রতিদিন কুরআন ও সহিহ হাদিসের সূত্রভিত্তিক বার্তা, কুইজ এবং সন্ধ্যার দোয়া। সূত্র পড়ুন, ভাবুন ও উপকারী কথা শেয়ার করুন।\n\n"
    "👇 Follow the official profiles below."
)

def send_welcome(chat,config,send):
    return send("sendMessage",{"chat_id":chat,"text":WELCOME_TEXT,"parse_mode":"HTML",
       "reply_markup":profile_buttons(config),"link_preview_options":{"is_disabled":True},"disable_notification":True})

def pin_welcome(chat,message_id,send):
    """Only pin the newly confirmed message; never replace/clear an existing pin."""
    if type(message_id) is not int or message_id<=0: return "FAILED"
    def read(method,payload):
        result=send(method,payload)
        return result.get("result") if result.get("ok") and isinstance(result.get("result"),dict) else None
    target=read("getChat",{"chat_id":chat})
    if not target or target.get("type")!="channel" or type(target.get("id")) is not int:
        return "FAILED"
    if target.get("pinned_message") is not None:
        return "SKIPPED_EXISTING"
    me=read("getMe",{})
    if not me or type(me.get("id")) is not int or me.get("is_bot") is not True: return "FAILED"
    member=read("getChatMember",{"chat_id":target["id"],"user_id":me["id"]})
    if not member: return "FAILED"
    if member.get("status")!="creator" and (member.get("status")!="administrator" or member.get("can_edit_messages") is not True):
        return "SKIPPED_PERMISSION"
    # Recheck immediately before pinning to reduce a human-pin race.
    current=read("getChat",{"chat_id":chat})
    if not current or current.get("id")!=target["id"] or current.get("type")!="channel":
        return "FAILED"
    if current.get("pinned_message") is not None:
        return "SKIPPED_EXISTING"
    result=send("pinChatMessage",{"chat_id":chat,"message_id":message_id,"disable_notification":True})
    if result.get("ok") and result.get("result") is True: return "PINNED"
    return "UNCERTAIN" if result.get("delivery_uncertain") else "FAILED"

def week_key(now):
    year,week,_=now.isocalendar()
    return f"{year:04d}-W{week:02d}"

def in_week(day,now):
    return now.date()-timedelta(days=6)<=day<=now.date()

def canonical_reference(ident,bank_urls):
    if not isinstance(ident,str): return ""
    m=re.fullmatch(r"QURAN-([0-9]{1,3})-([0-9]{1,3}|FULL)",ident)
    if m:
        surah,aya=m.groups()
        if 1<=int(surah)<=114 and (aya=="FULL" or 1<=int(aya)<=286):
            return "https://quran.com/"+surah+("/"+aya if aya!="FULL" else "")
    m=re.fullmatch(r"HADITH-([0-9]{1,10})",ident)
    if m:
        return "https://hadeethenc.com/en/browse/hadith/"+m.group(1)
    return bank_urls.get(ident,"")

def unique_links(items,limit):
    output=[]; seen=set()
    for label,url in items:
        if not url or url in seen: continue
        seen.add(url);output.append((label,url))
        if len(output)>=limit: break
    return output

def build_roundup(religious,media):
    def allowed(url,hosts):
        try:
            parsed=urllib.parse.urlsplit(url)
            return parsed.scheme=="https" and parsed.hostname in hosts and not parsed.username and not parsed.password and parsed.port in (None,443)
        except (ValueError,TypeError):
            return False
    references=unique_links([(label,url) for label,url in religious if allowed(url,{"quran.com","sunnah.com","hadeethenc.com"})],5)
    if not references: return ""
    recent=unique_links([(label,url) for label,url in media if allowed(url,{"www.youtube.com","facebook.com","www.facebook.com","m.facebook.com","fb.watch","instagram.com","www.instagram.com"})],3)
    lines=["🌙 <b>Weekly reflection | Verified sources</b>","", "Read and reflect on this week's published reminders:",
           "इस हफ़्ते के प्रकाशित संदेशों के प्रमाण पढ़ें।","এই সপ্তাহে প্রকাশিত বার্তাগুলোর সূত্র পড়ুন।",""]
    for label,url in references:
        lines.append("• <a href=\""+html.escape(url,quote=True)+"\">"+html.escape(label)+"</a>")
    if recent:
        lines.extend(["","<b>Published media updates</b>"])
        for label,url in recent:
            lines.append("• <a href=\""+html.escape(url,quote=True)+"\">"+html.escape(label)+"</a>")
    lines.extend(["","💚 Save the sources and share useful reminders."])
    text="\n".join(lines)
    if len(text)>3900: raise ValueError("Roundup exceeds safe text limit")
    return text

def send_roundup(chat,text,send):
    return send("sendMessage",{"chat_id":chat,"text":text,"parse_mode":"HTML",
        "link_preview_options":{"is_disabled":True},"disable_notification":True})
