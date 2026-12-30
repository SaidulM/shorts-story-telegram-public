"""Manual read-only credential preflight. No publishing, checkpoint or secret output."""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime,timezone

try:
    from . import telegram_automation as bot, public_state, meta_mirror
except ImportError:
    import telegram_automation as bot
    import public_state
    import meta_mirror

class ReadCheckError(RuntimeError): pass

class TelegramReader:
    def __init__(self,token,opener=None):
        if not token: raise ReadCheckError("Telegram token unavailable")
        self.token=token
        self.opener=opener or urllib.request.build_opener(meta_mirror.NoRedirect()).open

    def get(self,method,payload):
        if method not in ("getMe","getChat","getChatMember"):
            raise ReadCheckError("Method not allowed")
        req=urllib.request.Request("https://api.telegram.org/bot"+self.token+"/"+method,
            data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"},method="POST")
        with self.opener(req,timeout=10) as response:
            data=json.loads(response.read(256_000))
        if not isinstance(data,dict) or data.get("ok") is not True or not isinstance(data.get("result"),dict):
            raise ReadCheckError("Telegram read validation failed")
        return data["result"]

def telegram_check(token,chat):
    if not chat: raise ReadCheckError("Telegram channel missing")
    client=TelegramReader(token)
    me=client.get("getMe",{})
    target=client.get("getChat",{"chat_id":chat})
    if type(me.get("id")) is not int or me.get("is_bot") is not True or target.get("type")!="channel" or type(target.get("id")) is not int:
        raise ReadCheckError("Configured target is not a Telegram channel")
    membership=client.get("getChatMember",{"chat_id":target["id"],"user_id":me["id"]})
    if membership.get("status")=="creator": return True
    if membership.get("status")!="administrator" or membership.get("can_post_messages") is not True:
        raise ReadCheckError("Bot lacks channel posting permission")
    return True

def youtube_check(channel):
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",channel):
        raise ReadCheckError("YouTube channel configuration invalid")
    bot.fetch_youtube_entries("https://www.youtube.com/feeds/videos.xml?channel_id="+channel)
    return True

def main():
    all_ok=True
    def stage(label,fn):
        nonlocal all_ok
        try:
            fn()
            print("[PREFLIGHT] "+label+": PASS")
        except Exception:
            # No URL, token, response, account ID or exception text.
            print("[PREFLIGHT] "+label+": FAIL (check credentials, permissions or service availability)")
            all_ok=False
    stage("Telegram channel posting permission (read-only)",lambda:telegram_check(os.environ.get("TELEGRAM_BOT_TOKEN",""),os.environ.get("TELEGRAM_CHAT_ID","")))
    stage("YouTube RSS ownership",lambda:youtube_check(os.environ.get("YOUTUBE_CHANNEL_ID","")))
    stage("Dedup key format",lambda:public_state.validate_key(os.environ.get("STATE_HASH_KEY","")))
    client=meta_mirror.GraphClient()
    page=os.environ.get("META_PAGE_ID","")
    page_token=os.environ.get("META_PAGE_ACCESS_TOKEN","")
    if os.environ.get("CHECK_FACEBOOK")=="1":
        def fb():
            client.page_identity(page,page_token)
            client.posts(page,page_token)
        stage("Facebook published Page media (read-only)",fb)
    else: print("[PREFLIGHT] Facebook: SKIPPED")
    if os.environ.get("CHECK_FACEBOOK_REELS")=="1":
        def reels():
            client.page_identity(page,page_token)
            client.reels(page,page_token)
        stage("Facebook Reels list capability (read-only)",reels)
    else: print("[PREFLIGHT] Facebook Reels: SKIPPED")
    if os.environ.get("CHECK_INSTAGRAM")=="1":
        def ig():
            ident=meta_mirror.id_value(os.environ.get("META_IG_USER_ID",""))
            if client.page_identity(page,page_token,True)!=ident:
                raise ReadCheckError("Linked professional account mismatch")
            client.instagram(ident,os.environ.get("META_IG_USER_ACCESS_TOKEN",""))
        stage("Linked Instagram professional media (read-only)",ig)
    else: print("[PREFLIGHT] Instagram: SKIPPED")
    print("[PREFLIGHT] No messages sent; no persistent state written.")
    return 0 if all_ok else 1

if __name__=="__main__":
    sys.exit(main())
