"""Manual read-only credential preflight. No publishing, checkpoint or secret output."""
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request

try:
    from . import telegram_automation as bot, public_state, meta_mirror
except ImportError:
    import telegram_automation as bot
    import public_state
    import meta_mirror

class ReadCheckError(RuntimeError):
    """Only fixed, redacted diagnostics are admitted to this exception."""
    pass

def network_category(exc):
    cause=exc.reason if isinstance(exc,urllib.error.URLError) else exc
    if isinstance(cause,(TimeoutError,socket.timeout)):
        return "network timeout"
    if isinstance(cause,socket.gaierror):
        return "DNS resolution failed"
    if isinstance(cause,ssl.SSLError):
        return "TLS connection failed"
    return "network connection failed"

def http_category(method,status):
    # No server descriptions, headers, URLs, account identifiers or tokens.
    hints={
        "getMe":{401:"token invalid or revoked",404:"token or endpoint rejected",400:"token request rejected"},
        "getChat":{400:"channel not found or inaccessible; verify ID and bot membership",401:"token rejected",403:"channel access forbidden",404:"channel or endpoint not found"},
        "getChatMember":{400:"membership unavailable; verify bot added to channel",401:"token rejected",403:"membership access forbidden",404:"membership or endpoint not found"},
        "YouTube RSS":{400:"request rejected",403:"feed access blocked",404:"feed not found; verify channel ID",429:"rate limited"},
    }
    hint=hints.get(method,{}).get(status)
    if status==429: hint="rate limited"
    if 500<=status<=599: hint="provider service failure"
    return f"{method}: HTTP {status}"+(f" ({hint})" if hint else "")

def validate_telegram_format(token,chat):
    if not token: raise ReadCheckError("Telegram token secret missing")
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,120}",token):
        raise ReadCheckError("Telegram token format invalid; use the BotFather token only")
    if not chat: raise ReadCheckError("Telegram channel secret missing")
    if not re.fullmatch(r"(?:-[0-9]{1,20}|@[A-Za-z0-9_]{5,32})",chat):
        raise ReadCheckError("Telegram channel format invalid; use negative numeric ID or @username")

class TelegramReader:
    def __init__(self,token,opener=None):
        if not token: raise ReadCheckError("Telegram token secret missing")
        self.token=token
        self.opener=opener or urllib.request.build_opener(meta_mirror.NoRedirect()).open

    def get(self,method,payload):
        if method not in ("getMe","getChat","getChatMember"):
            raise ReadCheckError("Telegram method not allowed")
        req=urllib.request.Request("https://api.telegram.org/bot"+self.token+"/"+method,
            data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"},method="POST")
        try:
            with self.opener(req,timeout=10) as response:
                raw=response.read(256_001)
                if len(raw)>256_000:
                    raise ReadCheckError(method+": response exceeded size limit")
                try: data=json.loads(raw)
                except (ValueError,TypeError):
                    raise ReadCheckError(method+": invalid JSON response") from None
        except urllib.error.HTTPError as exc:
            raise ReadCheckError(http_category(method,exc.code)) from None
        except (urllib.error.URLError,OSError) as exc:
            raise ReadCheckError(method+": "+network_category(exc)) from None
        if not isinstance(data,dict):
            raise ReadCheckError(method+": unexpected response structure")
        if data.get("ok") is not True:
            status=data.get("error_code")
            if type(status) is int and 100<=status<=599:
                raise ReadCheckError(http_category(method,status))
            raise ReadCheckError(method+": API rejected request")
        if not isinstance(data.get("result"),dict):
            raise ReadCheckError(method+": response result missing")
        return data["result"]

def telegram_check(token,chat):
    token=token.strip(); chat=chat.strip()
    validate_telegram_format(token,chat)
    client=TelegramReader(token)
    me=client.get("getMe",{})
    if type(me.get("id")) is not int or me.get("is_bot") is not True:
        raise ReadCheckError("getMe: response did not identify a bot")
    print("[PREFLIGHT] Telegram getMe: PASS")
    target=client.get("getChat",{"chat_id":chat})
    if type(target.get("id")) is not int:
        raise ReadCheckError("getChat: channel identity missing")
    if target.get("type")!="channel":
        raise ReadCheckError("getChat: configured target is not a Telegram channel")
    print("[PREFLIGHT] Telegram getChat: PASS")
    membership=client.get("getChatMember",{"chat_id":target["id"],"user_id":me["id"]})
    status=membership.get("status")
    if status=="creator":
        print("[PREFLIGHT] Telegram getChatMember: PASS")
        return True
    if status!="administrator":
        raise ReadCheckError("getChatMember: bot is not a channel administrator")
    if membership.get("can_post_messages") is not True:
        raise ReadCheckError("getChatMember: administrator lacks permission to post messages")
    print("[PREFLIGHT] Telegram getChatMember: PASS")
    return True

def youtube_check(channel):
    channel=channel.strip()
    if not channel:
        raise ReadCheckError("YouTube channel secret missing")
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",channel):
        raise ReadCheckError("YouTube channel format invalid; use the UC channel ID only")
    try:
        bot.fetch_youtube_entries("https://www.youtube.com/feeds/videos.xml?channel_id="+channel,timeout=10)
    except urllib.error.HTTPError as exc:
        raise ReadCheckError(http_category("YouTube RSS",exc.code)) from None
    except (urllib.error.URLError,OSError) as exc:
        raise ReadCheckError("YouTube RSS: "+network_category(exc)) from None
    except bot.FeedError as exc:
        # FeedError contains a fixed parser diagnosis, never the XML or identity.
        raise ReadCheckError("YouTube RSS: "+str(exc)) from None
    return True

def key_check(key):
    if not key:
        raise ReadCheckError("dedup key secret missing")
    try: public_state.validate_key(key)
    except ValueError: raise ReadCheckError("dedup key format invalid; require 64 hex characters") from None

def main():
    all_ok=True
    def stage(label,fn):
        nonlocal all_ok
        try:
            fn()
            print("[PREFLIGHT] "+label+": PASS")
        except ReadCheckError as exc:
            print("[PREFLIGHT] "+label+": FAIL ("+str(exc)+")")
            all_ok=False
        except meta_mirror.GraphError:
            print("[PREFLIGHT] "+label+": FAIL (official API access or service unavailable; check app permissions)")
            all_ok=False
        except Exception:
            # No raw exception text, URL, response, account ID or credentials.
            print("[PREFLIGHT] "+label+": FAIL (unexpected diagnostic error)")
            all_ok=False
    stage("Telegram channel posting permission (read-only)",lambda:telegram_check(os.environ.get("TELEGRAM_BOT_TOKEN",""),os.environ.get("TELEGRAM_CHAT_ID","")))
    stage("YouTube RSS ownership",lambda:youtube_check(os.environ.get("YOUTUBE_CHANNEL_ID","")))
    stage("Dedup key format",lambda:key_check(os.environ.get("STATE_HASH_KEY","")))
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
