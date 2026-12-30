"""Strict, redacted public ledger schemas. Never log private state or hash keys."""
import hashlib
import hmac
import math
import re
from datetime import date

STATUSES={"PUBLISHED","BOOTSTRAPPED","UNCERTAIN","FAILED","RETRY"}
KINDS={"reminder","quiz","nasihat","dua"}
SLOTS={"rem_1":"reminder","rem_2":"reminder","quiz_1":"quiz","quiz_2":"quiz","dua":"dua","nasihat":"nasihat"}
ORIGINS={"QuranEnc.com","HadeethEnc.com","Reviewed Quran fallback"}

def validate_key(key):
    if not isinstance(key,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",key):
        raise ValueError("STATE_HASH_KEY must be a 32-byte random hexadecimal key")
    return bytes.fromhex(key)

def video_key(key,vid):
    if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
        raise ValueError("Invalid video identifier")
    return hmac.new(validate_key(key),("video:"+vid).encode(),hashlib.sha256).hexdigest()

def identity(key):
    return {"schema":1,"key_id":hmac.new(validate_key(key),b"public-dedup-v1",hashlib.sha256).hexdigest()}

def count(value):
    if type(value) is not int or not 0<=value<=10000:
        raise ValueError("Invalid retry count")
    return value

def timestamp(value):
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=10**11:
        raise ValueError("Invalid retry timestamp")
    return value

def status_entry(rec, *, migration=False):
    if not isinstance(rec,dict) or rec.get("status") not in STATUSES:
        raise ValueError("Malformed publication status")
    out={"status":rec["status"]}
    if "retry_count" in rec: out["retry_count"]=count(rec["retry_count"])
    if "retry_at" in rec: out["retry_at"]=timestamp(rec["retry_at"])
    if not migration and set(rec)-set(out):
        raise ValueError("Unexpected private fields in public state")
    return out

def youtube_ledger(records,key=None,migration=False):
    if not isinstance(records,dict):
        raise ValueError("Invalid YouTube ledger")
    out={}
    for ident,rec in records.items():
        if migration:
            ident=video_key(key,ident)
        elif not isinstance(ident,str) or not re.fullmatch(r"[a-f0-9]{64}",ident):
            raise ValueError("Non-redacted video identifier")
        out[ident]=status_entry(rec,migration=migration)
    return out

def valid_content_id(value):
    return isinstance(value,str) and bool(re.fullmatch(r"(?:REM|QZ|NAS)-[0-9]{3}|HADITH-[0-9]{1,10}|QURAN-[0-9]{1,3}-(?:[0-9]{1,3}|FULL)",value))

def slot_kind(slot,migration):
    if not isinstance(slot,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}:[a-z0-9_]+",slot):
        raise ValueError("Invalid slot key")
    day,name=slot.split(":"); date.fromisoformat(day)
    if name.startswith("demo_") and migration: return None
    if name not in SLOTS: raise ValueError("Unknown daily slot")
    return SLOTS[name]

def content_ledger(value,migration=False):
    if not isinstance(value,dict) or set(value)-{"slots","used"}:
        raise ValueError("Invalid content ledger")
    slots=value.get("slots",{}); used=value.get("used",{})
    if not isinstance(slots,dict) or not isinstance(used,dict):
        raise ValueError("Invalid content ledger shape")
    out={"slots":{},"used":{}}
    for key,rec in slots.items():
        kind=slot_kind(key,migration)
        if kind is None: continue
        if not isinstance(rec,dict) or rec.get("kind")!=kind or not valid_content_id(rec.get("content_id")):
            raise ValueError("Invalid source record in daily ledger")
        base={k:v for k,v in rec.items() if k in ("status","retry_count","retry_at")}
        item={**status_entry(base),"kind":kind,"content_id":rec["content_id"]}
        origin=rec.get("source_origin")
        if origin is not None:
            if origin not in ORIGINS: raise ValueError("Unknown source provider")
            item["source_origin"]=origin
        if not migration and set(rec)-set(item):
            raise ValueError("Unexpected private fields in content state")
        out["slots"][key]=item
    for kind,ids in used.items():
        if kind not in KINDS or not isinstance(ids,list) or not all(valid_content_id(i) for i in ids):
            raise ValueError("Invalid source history")
        out["used"][kind]=list(dict.fromkeys(ids))
    return out

def cooldown(value,source=False):
    if not isinstance(value,dict): raise ValueError("Invalid cooldown ledger")
    allowed={"quranenc.com","hadeethenc.com"} if source else {"retry_at"}
    if set(value)-allowed: raise ValueError("Unexpected cooldown field")
    return {k:timestamp(v) for k,v in value.items()}


def meta_key(key,platform,ident):
    if platform not in ("facebook","instagram") or not isinstance(ident,str) or not re.fullmatch(r"[0-9]{1,30}(?:_[0-9]{1,30})?",ident):
        raise ValueError("Invalid Meta identifier")
    return hmac.new(validate_key(key),("meta:"+platform+":"+ident).encode(),hashlib.sha256).hexdigest()

def meta_cooldown(value):
    if not isinstance(value,dict) or set(value)-{"facebook_posts","facebook_reels","instagram","page"}:
        raise ValueError("Invalid Meta cooldown ledger")
    return {k:timestamp(v) for k,v in value.items()}


def engagement_ledger(value):
    if not isinstance(value,dict) or set(value)-{"welcome","weeks"}:
        raise ValueError("Invalid engagement ledger")
    out={"weeks":{}}
    welcome=value.get("welcome")
    if welcome is not None:
        if not isinstance(welcome,dict):
            raise ValueError("Invalid welcome state")
        item={k:v for k,v in welcome.items() if k in ("status","retry_count","retry_at")}
        record=status_entry(item)
        pin=welcome.get("pin_status")
        if pin is not None:
            if pin not in {"PINNED","SKIPPED_EXISTING","SKIPPED_PERMISSION","SKIPPED_NOT_REQUESTED","FAILED","UNCERTAIN","NOT_ATTEMPTED"}:
                raise ValueError("Invalid welcome pin state")
            record["pin_status"]=pin
        if set(welcome)-set(record):
            raise ValueError("Unexpected private field in engagement state")
        out["welcome"]=record
    weeks=value.get("weeks",{})
    if not isinstance(weeks,dict):
        raise ValueError("Invalid weekly roundup ledger")
    for ident,entry in weeks.items():
        if not isinstance(ident,str) or not re.fullmatch(r"[0-9]{4}-W(?:0[1-9]|[1-4][0-9]|5[0-3])",ident):
            raise ValueError("Invalid week identity")
        out["weeks"][ident]=status_entry(entry)
    return out


def media_hash(key,domain,value):
    if domain not in ("group","match","marker","canonical") or not isinstance(value,str) or len(value)>4096:
        raise ValueError("Invalid media fingerprint input")
    return hmac.new(validate_key(key),("media:"+domain+":"+value).encode(),hashlib.sha256).hexdigest()

def media_group_ledger(value):
    if not isinstance(value,dict) or len(value)>128:
        raise ValueError("Invalid bounded media group ledger")
    def digest(x):
        return isinstance(x,str) and bool(re.fullmatch(r"[a-f0-9]{64}",x))
    out={}
    for ident,rec in value.items():
        if not digest(ident) or not isinstance(rec,dict) or set(rec)-{"status","kind","members","platforms","matches","marker","canonical"}:
            raise ValueError("Unexpected private media group fields")
        if rec.get("status") not in ("PUBLISHED","UNCERTAIN") or rec.get("kind") not in ("video","photo"):
            raise ValueError("Invalid media group outcome")
        members=rec.get("members");matches=rec.get("matches")
        if not isinstance(members,list) or not 1<=len(members)<=3 or not all(digest(x) for x in members) or len(set(members))!=len(members):
            raise ValueError("Invalid media group members")
        if not isinstance(matches,list) or len(matches)>360 or not all(digest(x) for x in matches) or len(set(matches))!=len(matches):
            raise ValueError("Invalid media group fingerprints")
        platforms=rec.get("platforms")
        if not isinstance(platforms,list) or len(platforms)!=len(members) or not all(x in ("youtube","facebook","instagram") for x in platforms) or len(set(platforms))!=len(platforms):
            raise ValueError("Invalid media group platforms")
        item={"status":rec["status"],"kind":rec["kind"],"members":members,"platforms":platforms,"matches":matches}
        for optional in ("marker","canonical"):
            if optional in rec:
                if not digest(rec[optional]):raise ValueError("Invalid opaque media anchor")
                item[optional]=rec[optional]
        out[ident]=item
    return out
