import io
import json
import os
import unittest
from datetime import datetime,timezone
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from scripts import meta_mirror as meta
from scripts import public_state as state
from scripts import telegram_automation as bot
from scripts import preflight

NOW=datetime(2027,1,1,12,tzinfo=timezone.utc)
KEY="a"*64
PAGE="100"
IG="300"
def photo_row():
    return {"id":"100_200","from":{"id":PAGE},"is_published":True,"created_time":"2027-01-01T10:00:00Z",
      "permalink_url":"https://www.facebook.com/100/posts/200","message":"Test photo","full_picture":"https://scontent.example.fbcdn.net/photo.jpg",
      "privacy":{"value":"EVERYONE"},"attachments":{"data":[{"media_type":"photo","type":"photo"}]}}
def ig_video():
    return {"id":"301","media_type":"VIDEO","media_product_type":"REELS","timestamp":"2027-01-01T11:00:00Z",
        "permalink":"https://www.instagram.com/reel/TestABC/","caption":"Test reel",
        "media_url":"https://scontent.example.cdninstagram.com/video.mp4","thumbnail_url":"https://scontent.example.cdninstagram.com/cover.jpg"}

class Response:
    status=200
    headers={}
    def __init__(self,data): self.data=data
    def read(self,*args): return json.dumps(self.data).encode()
    def __enter__(self):return self
    def __exit__(self,*args):pass

class MetaTests(unittest.TestCase):
    def test_graph_readonly_no_token_in_url(self):
        opener=Mock(return_value=Response({"id":PAGE,"instagram_business_account":{"id":IG}}))
        api=meta.GraphClient(opener)
        self.assertEqual(api.page_identity(PAGE,"test-secret",True),IG)
        req=opener.call_args.args[0]
        self.assertEqual(req.method,"GET")
        self.assertNotIn("test-secret",req.full_url)
        self.assertEqual(req.headers["Authorization"],"Bearer test-secret")
        with self.assertRaises(meta.GraphError):api.get("../unsafe","test-secret","id")

    def test_graph_rate_and_permission_errors_redacted(self):
        for code,status,expected in [(80001,429,"rate limit"),(190,400,"access or permission restricted")]:
            error=HTTPError("https://graph.facebook.com",status,"private",{"Retry-After":"7200"},
                io.BytesIO(json.dumps({"error":{"code":code,"message":"sensitive example"}}).encode()))
            with self.assertRaises(meta.GraphError) as ctx:
                meta.GraphClient(Mock(side_effect=error)).posts(PAGE,"test-secret")
            self.assertEqual(ctx.exception.category,expected)
            self.assertNotIn("sensitive",str(ctx.exception))
            self.assertGreaterEqual(ctx.exception.delay,7200)

    def test_restrict_source_scope_and_exact_permalink(self):
        rec=meta.normalized(photo_row(),"facebook_posts",PAGE)
        self.assertEqual(rec["link"],photo_row()["permalink_url"])
        self.assertEqual(rec["kind"],"Photo")
        for change in ({"from":{"id":"999"}},{"is_published":False},{"privacy":{"value":"SELF"}},{"status_type":"shared_story"},{"permalink_url":"https://facebook.com.example.invalid/post"}):
            self.assertIsNone(meta.normalized({**photo_row(),**change},"facebook_posts",PAGE))
        self.assertIsNone(meta.normalized({**ig_video(),"media_product_type":"STORY"},"instagram"))
        self.assertEqual(meta.clean_url("https://scontent.fbcdn.net/photo?access_token=secret","facebook",True),"")
        self.assertEqual(meta.clean_url("https://localhost/photo","facebook",True),"")

    def test_video_only_thumbnail_and_exact_link(self):
        rec=meta.normalized(ig_video(),"instagram")
        self.assertEqual(rec["photo"],ig_video()["thumbnail_url"])
        self.assertNotIn("video.mp4",str(rec))
        send=Mock(return_value={"ok":True})
        meta.send_item(rec,"mock-chat",send)
        method,payload=send.call_args.args
        self.assertEqual(method,"sendPhoto")
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["url"],ig_video()["permalink"])
        self.assertNotIn("video.mp4",str(payload))

    def test_photo_fallback_only_definitive_400(self):
        rec=meta.normalized(photo_row(),"facebook_posts",PAGE)
        send=Mock(side_effect=[{"ok":False,"error_code":400},{"ok":True}])
        self.assertTrue(meta.send_item(rec,"mock-chat",send)["ok"])
        self.assertEqual([c.args[0] for c in send.call_args_list],["sendPhoto","sendMessage"])
        send=Mock(return_value={"ok":False,"delivery_uncertain":True})
        meta.send_item(rec,"mock-chat",send)
        send.assert_called_once()

    def test_reel_requires_actual_creation_timestamp(self):
        row={"id":"222","published":True,"updated_time":"2027-01-01T11:00:00Z","permalink_url":"https://www.facebook.com/reel/222"}
        self.assertIsNone(meta.normalized(row,"facebook_reels",PAGE))
        self.assertEqual(meta.normalized({**row,"created_time":"2027-01-01T10:00:00Z"},"facebook_reels",PAGE)["kind"],"Reel")

    def test_meta_disabled_no_network(self):
        with patch.dict(os.environ,{},clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(meta,"GraphClient") as client:
            self.assertFalse(bot.process_meta())
            client.assert_not_called()

    def test_process_hmac_only_and_independent_failures(self):
        env={"META_FACEBOOK_ENABLED":"1","META_INSTAGRAM_ENABLED":"1","META_CUTOVER_UTC":"2027-01-01T09:00:00Z",
          "META_PAGE_ID":PAGE,"META_PAGE_ACCESS_TOKEN":"mock","META_IG_USER_ID":IG,"META_IG_USER_ACCESS_TOKEN":"mock"}
        api=Mock();api.page_identity.return_value=IG
        api.posts.side_effect=meta.GraphError("endpoint unavailable",3600)
        api.instagram.return_value=[{**ig_video(),"id":"302","timestamp":"2026-12-31T23:00:00Z"},ig_video()]
        history={};saved={}
        def load(path,default):return saved.get(path,default)
        def save(path,value):saved[path]=value
        with patch.dict(os.environ,env,clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"load_json",side_effect=load),patch.object(bot,"save_json",side_effect=save),patch.object(meta,"GraphClient",return_value=api),patch.object(bot,"datetime") as clk,patch.object(bot,"telegram_json",return_value={"ok":False,"delivery_uncertain":True}) as send,patch.object(bot.time,"sleep"):
            clk.now.return_value=NOW;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_meta())
            self.assertFalse(bot.process_meta())
            send.assert_called_once()
            redacted=saved[bot.META_LEDGER_FILE]
            self.assertEqual(redacted,{state.meta_key(KEY,"instagram","301"):{"status":"UNCERTAIN","retry_count":1}})
            self.assertNotIn("TestABC",json.dumps(saved[bot.META_LEDGER_FILE]))
            self.assertIn("facebook_posts",saved[bot.META_COOLDOWN_FILE])

    def test_source_hmac_domain_separation(self):
        self.assertNotEqual(state.meta_key(KEY,"facebook","301"),state.meta_key(KEY,"instagram","301"))
        self.assertNotEqual(state.meta_key(KEY,"facebook","301"),state.meta_key("b"*64,"facebook","301"))

class PreflightTests(unittest.TestCase):
    def test_telegram_read_methods_only(self):
        reader=Mock()
        reader.get.side_effect=[{"id":123,"is_bot":True},{"id":-123,"type":"channel"},{"status":"administrator","can_post_messages":True}]
        with patch.object(preflight,"TelegramReader",return_value=reader):
            self.assertTrue(preflight.telegram_check("123456789:"+"A"*35,"-1001234567890"))
        self.assertEqual([x.args[0] for x in reader.get.call_args_list],["getMe","getChat","getChatMember"])

    def test_actual_preflight_skips_meta_and_sends_nothing(self):
        with patch.dict(os.environ,{"TELEGRAM_BOT_TOKEN":"private-fixture","TELEGRAM_CHAT_ID":"private-fixture","YOUTUBE_CHANNEL_ID":"UC"+"A"*22,"STATE_HASH_KEY":KEY},clear=True),patch.object(preflight,"telegram_check"),patch.object(bot,"fetch_youtube_entries",return_value=[]),patch.object(meta,"GraphClient") as client,patch.object(bot,"telegram_json") as send,patch.object(bot,"checkpoint") as checkpoint,patch("builtins.print") as logs:
            self.assertEqual(preflight.main(),0)
            send.assert_not_called();checkpoint.assert_not_called()
            client.return_value.page_identity.assert_not_called()
            self.assertNotIn("private-fixture",str(logs.call_args_list))

    def test_youtube_feed_identity(self):
        channel="UC"+"A"*22
        body=('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"><yt:channelId>'+channel+'</yt:channelId></feed>').encode()
        response=Mock();response.read.return_value=body;response.__enter__=Mock(return_value=response);response.__exit__=Mock()
        with patch.object(bot.urllib.request,"urlopen",return_value=response):
            self.assertEqual(bot.fetch_youtube_entries("https://www.youtube.com/feeds/videos.xml?channel_id="+channel),[])
            with self.assertRaises(ValueError):bot.fetch_youtube_entries("https://www.youtube.com/feeds/videos.xml?channel_id=UC"+"B"*22)

if __name__=="__main__":unittest.main()
