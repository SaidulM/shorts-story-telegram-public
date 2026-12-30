import json
import os
import unittest
from datetime import datetime,timezone
from unittest.mock import Mock,patch
from scripts import engagement
from scripts import public_state as state
from scripts import telegram_automation as bot

KEY="a"*64
PROFILE="https://www.youtube.com/@ExampleCreator"
SUNDAY=datetime(2027,1,3,18,0,tzinfo=bot.IST)
VID="SampleVid01"

class ProfileAndPinTests(unittest.TestCase):
    def test_platform_profiles_only(self):
        cfg={"youtube":PROFILE,"facebook":"https://www.facebook.com/profile.php?id=123","instagram":"https://www.instagram.com/example.creator/"}
        self.assertEqual(len(engagement.profile_buttons(cfg)["inline_keyboard"][0]),3)
        for platform,url in (("youtube","https://www.youtube.com/watch?v=abc"),("youtube","https://youtube.com.evil.invalid/@test"),("facebook","https://www.facebook.com/l.php?u=evil"),("facebook","https://www.facebook.com/reel/123"),("instagram","https://www.instagram.com/p/Test/"),("instagram","https://www.instagram.com/test/?token=abc")):
            self.assertFalse(engagement.valid_profile(url,platform))
        with self.assertRaises(ValueError):engagement.profile_buttons({"youtube":"https://example.invalid"})

    def test_existing_pin_is_never_replaced(self):
        send=Mock(return_value={"ok":True,"result":{"id":-123,"type":"channel","pinned_message":{"message_id":99}}})
        self.assertEqual(engagement.pin_welcome("mock",12,send),"SKIPPED_EXISTING")
        send.assert_called_once_with("getChat",{"chat_id":"mock"})

    def test_channel_permission_and_pin_race(self):
        channel={"ok":True,"result":{"id":-123,"type":"channel"}}
        me={"ok":True,"result":{"id":22,"is_bot":True}}
        denied={"ok":True,"result":{"status":"administrator","can_edit_messages":False}}
        send=Mock(side_effect=[channel,me,denied])
        self.assertEqual(engagement.pin_welcome("mock",12,send),"SKIPPED_PERMISSION")
        self.assertNotIn("pinChatMessage",[c.args[0] for c in send.call_args_list])
        allowed={"ok":True,"result":{"status":"administrator","can_edit_messages":True}}
        newly_pinned={"ok":True,"result":{"id":-123,"type":"channel","pinned_message":{"message_id":99}}}
        send=Mock(side_effect=[channel,me,allowed,newly_pinned])
        self.assertEqual(engagement.pin_welcome("mock",12,send),"SKIPPED_EXISTING")
        self.assertNotIn("pinChatMessage",[c.args[0] for c in send.call_args_list])

    def test_pin_only_new_message_silently(self):
        channel={"ok":True,"result":{"id":-123,"type":"channel"}}
        me={"ok":True,"result":{"id":22,"is_bot":True}}
        allowed={"ok":True,"result":{"status":"administrator","can_edit_messages":True}}
        send=Mock(side_effect=[channel,me,allowed,channel,{"ok":True,"result":True}])
        self.assertEqual(engagement.pin_welcome("mock",12,send),"PINNED")
        send.assert_called_with("pinChatMessage",{"chat_id":"mock","message_id":12,"disable_notification":True})

    def test_pin_boolean_response_is_success_only_for_pin(self):
        response=Mock();response.read.return_value=b'{"ok":true,"result":true}'
        response.__enter__=Mock(return_value=response);response.__exit__=Mock()
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"BOT_TOKEN","fake"),patch.object(bot.urllib.request,"urlopen",return_value=response):
            self.assertTrue(bot.telegram_json("pinChatMessage",{})["ok"])
            self.assertTrue(bot.telegram_json("sendMessage",{})["delivery_uncertain"])

class EngagementStateTests(unittest.TestCase):
    def test_redacted_state_rejects_private_fields(self):
        for record in ({"welcome":{"status":"PUBLISHED","telegram_message_id":22}},{"welcome":{"status":"PUBLISHED","profile_url":PROFILE}},{"welcome":{"status":"PUBLISHED","pin_status":"unknown"}}):
            with self.assertRaises(ValueError):state.engagement_ledger(record)
        self.assertEqual(state.engagement_ledger({"welcome":{"status":"PUBLISHED","pin_status":"PINNED"}})["welcome"]["pin_status"],"PINNED")

    def test_welcome_publishes_once_and_checkpoints_before_pin(self):
        saved={}
        def load(path,default):return saved.get(path,default)
        def save(path,value):saved[path]=value
        def pin(chat,ident,send):
            self.assertEqual(saved[bot.ENGAGEMENT_LEDGER_FILE]["welcome"]["status"],"PUBLISHED")
            self.assertEqual(ident,123)
            return "PINNED"
        env={"WELCOME_ENABLED":"1","WELCOME_PIN_ENABLED":"1","YOUTUBE_PROFILE_URL":PROFILE}
        with patch.dict(os.environ,env,clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"load_json",side_effect=load),patch.object(bot,"save_json",side_effect=save),patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":123}}) as send,patch.object(engagement,"pin_welcome",side_effect=pin) as pinner:
            self.assertTrue(bot.process_engagement())
            self.assertFalse(bot.process_engagement())
            send.assert_called_once();pinner.assert_called_once()
            self.assertEqual(saved[bot.ENGAGEMENT_LEDGER_FILE]["welcome"],{"status":"PUBLISHED","pin_status":"PINNED"})
            self.assertNotIn(PROFILE,json.dumps(saved[bot.ENGAGEMENT_LEDGER_FILE]))
            self.assertNotIn("message_id",json.dumps(saved[bot.ENGAGEMENT_LEDGER_FILE]))

    def test_welcome_uncertain_never_reposted(self):
        saved={}
        with patch.dict(os.environ,{"WELCOME_ENABLED":"1","YOUTUBE_PROFILE_URL":PROFILE},clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"load_json",side_effect=lambda p,d:saved.get(p,d)),patch.object(bot,"save_json",side_effect=lambda p,v:saved.update({p:v})),patch.object(bot,"telegram_json",return_value={"ok":False,"delivery_uncertain":True}) as send,patch.object(engagement,"pin_welcome") as pin:
            self.assertTrue(bot.process_engagement());self.assertFalse(bot.process_engagement())
            send.assert_called_once();pin.assert_not_called()
            self.assertEqual(saved[bot.ENGAGEMENT_LEDGER_FILE]["welcome"]["status"],"UNCERTAIN")

    def test_weekly_only_confirmed_source_and_media_links_once(self):
        content={"slots":{
            "2027-01-02:rem_1":{"kind":"reminder","content_id":"QURAN-2-153","status":"PUBLISHED"},
            "2027-01-02:rem_2":{"kind":"reminder","content_id":"QURAN-2-153","status":"PUBLISHED"},
            "2027-01-03:quiz_1":{"kind":"quiz","content_id":"HADITH-4560","status":"UNCERTAIN"},
            "2026-12-10:rem_1":{"kind":"reminder","content_id":"QURAN-94-5","status":"PUBLISHED"}},"used":{}}
        video={"video_id":VID,"title":"Reviewed video","published_at":"2027-01-02T05:00:00Z","url":"https://www.youtube.com/watch?v="+VID}
        other={"video_id":"SampleVid02","title":"Unpublished fixture","published_at":"2027-01-02T05:00:00Z","url":"https://www.youtube.com/watch?v=SampleVid02"}
        saved={bot.CONTENT_LEDGER_FILE:content,bot.YT_LEDGER_FILE:{state.video_key(KEY,VID):{"status":"PUBLISHED"}}}
        with patch.dict(os.environ,{"WEEKLY_ROUNDUP_ENABLED":"1"},clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"load_json",side_effect=lambda p,d:saved.get(p,d)),patch.object(bot,"save_json",side_effect=lambda p,v:saved.update({p:v})),patch.object(bot,"RECENT_RSS_ENTRIES",[video,other]),patch.object(bot,"RECENT_META_ENTRIES",[]),patch.object(bot,"parse_cutover",return_value=datetime(2020,1,1,tzinfo=timezone.utc)),patch.object(bot,"datetime") as clk,patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":9}}) as send:
            clk.now.return_value=SUNDAY;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_engagement())
            self.assertFalse(bot.process_engagement())
            send.assert_called_once()
            text=send.call_args.args[1]["text"]
            self.assertEqual(text.count("https://quran.com/2/153"),1)
            self.assertIn(video["url"],text)
            self.assertNotIn("HADITH-4560",text)
            self.assertNotIn("hadeethenc.com/en/browse/hadith/4560",text)
            self.assertNotIn(other["url"],text)
            self.assertNotIn("quran.com/94/5",text)
            ledger=saved[bot.ENGAGEMENT_LEDGER_FILE]
            self.assertEqual(ledger["weeks"][engagement.week_key(SUNDAY)],{"status":"PUBLISHED"})
            self.assertNotIn(VID,json.dumps(ledger))

    def test_shared_media_budget_and_reset_through_main(self):
        calls=[]
        def yt():
            calls.extend([bot.reserve_media_attempt(),bot.reserve_media_attempt()])
            return True
        def meta():
            calls.extend([bot.reserve_media_attempt(),bot.reserve_media_attempt()])
            return True
        with patch.object(bot,"DRY_RUN",True),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"validate_runtime"),patch.object(bot,"process_youtube_rss",side_effect=yt),patch.object(bot,"process_scheduled_content",return_value=True) as daily,patch.object(bot,"process_meta",side_effect=meta),patch.object(bot,"process_engagement",return_value=False):
            self.assertEqual(bot.main(),0)
            daily.assert_called_once()
            self.assertEqual(calls,[True,True,True,False])
            self.assertIsNone(bot.MEDIA_BUDGET)

    def test_roundup_never_embeds_untrusted_url(self):
        self.assertEqual(engagement.build_roundup([("unsafe","https://evil.invalid")],[]),"")
        text=engagement.build_roundup([("Quran","https://quran.com/2/153")],[("bad","javascript:alert(1)")])
        self.assertNotIn("javascript",text)

if __name__=="__main__":unittest.main()
