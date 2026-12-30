"""Optional official Meta Graph API reader. No scraping, writes, video downloads or secret logs."""
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime,timedelta,timezone
from email.utils import parsedate_to_datetime

VERSION="v27.0"
MAX_JSON=1_000_000
LIMIT=12
MEDIA_TYPES={"image","photo","video","album","carousel","reel"}
LANES={"page","facebook_posts","facebook_reels","instagram"}
RATE_CODES={4,17,32,613,80001}
AUTH_CODES={10,102,190,200,210,283}
PLATFORMS={"facebook","instagram"}

class GraphError(RuntimeError):
    def __init__(self,category,delay=0):
        super().__init__(category)
        self.category=category
        self.delay=delay

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args): return None

def id_value(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,30}",value):
        raise GraphError("configuration",86400)
    return value

def retry_seconds(headers,default=3600):
    raw=(headers or {}).get("Retry-After","")
    try: return max(60,int(raw))
    except (TypeError,ValueError):
        try: return max(60,int(parsedate_to_datetime(raw).timestamp()-time.time()))
        except (ValueError,TypeError,OverflowError,AttributeError): return default

class GraphClient:
    def __init__(self, opener=None):
        self.opener=opener or urllib.request.build_opener(NoRedirect()).open

    def get(self,path,token,fields,**query):
        if not token or not re.fullmatch(r"(?:me|[0-9]{1,30})(?:/(?:published_posts|video_reels|media))?",path):
            raise GraphError("configuration",86400)
        req=urllib.request.Request("https://graph.facebook.com/"+VERSION+"/"+path+"?"+urllib.parse.urlencode({"fields":fields,**query}),
            headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"PublicTelegramAutomation/1.0"},method="GET")
        headers={}
        try:
            with self.opener(req,timeout=8) as resp:
                headers=resp.headers
                if resp.status!=200:
                    raise GraphError("unexpected response",3600)
                raw=resp.read(MAX_JSON+1)
                if len(raw)>MAX_JSON: raise GraphError("response limit",3600)
                data=json.loads(raw)
        except urllib.error.HTTPError as exc:
            headers=exc.headers
            try: data=json.loads(exc.read(16384))
            except (ValueError,OSError,TypeError): data={}
            error=data.get("error",{}) if isinstance(data,dict) else {}
            code=error.get("code") if isinstance(error,dict) else None
            if exc.code==429 or code in RATE_CODES:
                raise GraphError("rate limit",retry_seconds(headers)) from None
            if exc.code in (401,403) or code in AUTH_CODES:
                raise GraphError("access or permission restricted",86400) from None
            raise GraphError("endpoint unavailable",3600 if exc.code>=500 else 86400) from None
        except (OSError,ValueError,TypeError):
            raise GraphError("network or response unavailable",1800) from None
        if not isinstance(data,dict):
            raise GraphError("response schema",3600)
        if "error" in data:
            error=data.get("error",{})
            code=error.get("code") if isinstance(error,dict) else None
            if code in RATE_CODES:
                raise GraphError("rate limit",retry_seconds(headers))
            if code in AUTH_CODES:
                raise GraphError("access or permission restricted",86400)
            raise GraphError("endpoint unavailable",3600)
        return data

    def page_identity(self,page_id,page_token,include_linked=False):
        page_id=id_value(page_id)
        data=self.get("me",page_token,"id,instagram_business_account{id}" if include_linked else "id")
        if data.get("id")!=page_id:
            raise GraphError("Page token identity mismatch",86400)
        linked=data.get("instagram_business_account")
        return linked.get("id") if isinstance(linked,dict) else None

    def array(self,path,token,fields,**query):
        data=self.get(path,token,fields,limit=LIMIT,**query)
        rows=data.get("data")
        if not isinstance(rows,list) or len(rows)>LIMIT:
            raise GraphError("response schema",3600)
        # Never follow paging URLs, which may contain access tokens.
        return rows

    def posts(self,page_id,token):
        return self.array(id_value(page_id)+"/published_posts",token,
            "id,from{id},created_time,permalink_url,message,full_picture,is_published,privacy,status_type,attachments{media_type,type,target}")

    def reels(self,page_id,token):
        # Official Reels Publishing guide documents GET, although endpoint
        # reference conflicts; unavailable capability fails closed independently.
        return self.array(id_value(page_id)+"/video_reels",token,
            "id,created_time,permalink_url,description,picture,published")

    def instagram(self,ig_id,token):
        return self.array(id_value(ig_id)+"/media",token,
            "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp")

def parse_date(value):
    if not isinstance(value,str): return None
    try:
        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except ValueError: return None

def clean_url(value,platform,cdn=False):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or any(ord(c)<32 for c in value): return ""
    if not cdn and platform=="facebook" and value.startswith("/") and not value.startswith("//"):
        value="https://www.facebook.com"+value
    try:
        parsed=urllib.parse.urlsplit(value)
        host=parsed.hostname or ""
        if parsed.scheme!="https" or parsed.username or parsed.password or parsed.port not in (None,443) or not parsed.path or parsed.path=="/":
            return ""
    except ValueError: return ""
    if any(k.lower() in {"access_token","token","authorization","appsecret_proof"} for k,v in urllib.parse.parse_qsl(parsed.query)):
        return ""
    if cdn:
        if not (host.endswith(".fbcdn.net") or host.endswith(".cdninstagram.com")):
            return ""
    elif platform=="facebook":
        if host not in ("facebook.com","www.facebook.com","m.facebook.com","fb.watch") or parsed.path.startswith("/l.php"):
            return ""
    elif host not in ("instagram.com","www.instagram.com") or not re.fullmatch(r"/(?:p|reel|tv)/[A-Za-z0-9_-]+/?",parsed.path):
        return ""
    return value

def safe_caption(value):
    if not isinstance(value,str): return ""
    return " ".join(value.replace("\x00","").split())[:650]

def normalized(row,lane,page_id=None):
    if not isinstance(row,dict): return None
    raw_id=row.get("id")
    if not isinstance(raw_id,str): return None
    if lane=="facebook_posts":
        actor=row.get("from")
        if (not isinstance(actor,dict) or actor.get("id")!=page_id or row.get("is_published") is not True
           or row.get("status_type")=="shared_story" or not re.fullmatch(r"[0-9]{1,30}_[0-9]{1,30}",raw_id)
           or not raw_id.startswith(page_id+"_")): return None
        privacy=row.get("privacy")
        if isinstance(privacy,dict) and privacy.get("value") not in (None,"","EVERYONE","PUBLIC"): return None
        attachments=row.get("attachments",{})
        items=attachments.get("data",[]) if isinstance(attachments,dict) else []
        if not isinstance(items,list): return None
        media=[x for x in items if isinstance(x,dict) and str(x.get("media_type","")).lower() in MEDIA_TYPES]
        if not media: return None
        item=media[0]; kind=str(item.get("media_type","")).lower()
        # Page post's video asset identity can match an official Reel edge ID.
        target=item.get("target",{})
        if kind in ("video","reel") and isinstance(target,dict) and re.fullmatch(r"[0-9]{1,30}",str(target.get("id",""))):
            raw_id=str(target["id"])
        platform="facebook"; when=parse_date(row.get("created_time")); link=clean_url(row.get("permalink_url"),platform)
        photo=clean_url(row.get("full_picture"),platform,True); caption=safe_caption(row.get("message"))
        category="Video" if kind in ("video","reel") else "Photo"
    elif lane=="facebook_reels":
        if not re.fullmatch(r"[0-9]{1,30}",raw_id) or row.get("published") is not True: return None
        platform="facebook"; when=parse_date(row.get("created_time")); link=clean_url(row.get("permalink_url"),platform)
        picture=row.get("picture")
        if isinstance(picture,dict): picture=picture.get("data",{}).get("url") if isinstance(picture.get("data"),dict) else None
        photo=clean_url(picture,platform,True); caption=safe_caption(row.get("description")); category="Reel"
    elif lane=="instagram":
        if not re.fullmatch(r"[0-9]{1,30}",raw_id) or row.get("media_type") not in ("IMAGE","VIDEO","CAROUSEL_ALBUM") or row.get("media_product_type") in ("STORY","AD"):
            return None
        platform="instagram"; when=parse_date(row.get("timestamp"));link=clean_url(row.get("permalink"),platform)
        category="Reel" if row.get("media_product_type")=="REELS" else ("Video" if row["media_type"]=="VIDEO" else "Photo")
        # Do not fetch or pass video/audio URLs even if available.
        photo=clean_url(row.get("thumbnail_url") if row["media_type"]=="VIDEO" else (row.get("media_url") if row["media_type"]=="IMAGE" else None),platform,True)
        caption=safe_caption(row.get("caption"))
    else: return None
    if not when or not link: return None
    return {"platform":platform,"id":raw_id,"published":when,"link":link,"photo":photo,"caption":caption,"kind":category}

def send_item(item,chat_id,send):
    platform="Facebook" if item["platform"]=="facebook" else "Instagram"
    text=f"New {platform} {item['kind']}\n\n{item['caption']}".strip()
    markup={"inline_keyboard":[[{"text":f"Open on {platform}","url":item["link"]}]]}
    if item.get("photo"):
        result=send("sendPhoto",{"chat_id":chat_id,"photo":item["photo"],"caption":text,"reply_markup":markup})
        if result.get("ok") or result.get("delivery_uncertain") or result.get("error_code")!=400:
            return result
    return send("sendMessage",{"chat_id":chat_id,"text":text+"\n\n"+item["link"],"reply_markup":markup,"link_preview_options":{"is_disabled":True}})
