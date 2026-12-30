import json
import unittest
from datetime import datetime,timezone
from unittest.mock import patch
from scripts import public_state as ps
from scripts import migrate_state
from scripts import telegram_automation as bot

KEY="a"*64
VIDEO="DummyVid001"
CHANNEL="UC"+"A"*22

class PublicStateTests(unittest.TestCase):
    def setUp(self):
        bot.RUN_ERRORS.clear()
        self.addCleanup(patch.stopall)

    def test_hmac_is_stable_domain_separated_and_keyed(self):
        redacted=ps.video_key(KEY,VIDEO)
        self.assertEqual(len(redacted),64)
        self.assertNotIn(VIDEO,redacted)
        self.assertEqual(redacted,ps.video_key(KEY,VIDEO))
        self.assertNotEqual(redacted,ps.video_key("b"*64,VIDEO))
        self.assertNotEqual(ps.identity(KEY),ps.identity("b"*64))
        with self.assertRaises(ValueError):ps.video_key("short",VIDEO)

    def test_migration_strips_sensitive_fields_preserves_uncertain_and_retry(self):
        old={"youtube_processed.json":{VIDEO:{"status":"UNCERTAIN","title":"Private title","telegram_message_id":123,"last_error":"Sensitive path"}},
             "content_ledger.json":{"slots":{"2027-01-01:rem_1":{"status":"RETRY","kind":"reminder","content_id":"REM-001","telegram_message_id":555,"retry_count":1,"source_url":"https://quran.com/49/11","posted_at":"2027-01-01"}},
                 "used":{"reminder":["REM-001"]}}}
        out=migrate_state.migrate(old,KEY)
        encoded=json.dumps(out)
        for bad in (VIDEO,"Private title","telegram_message_id","last_error","posted_at","source_url"):
            self.assertNotIn(bad,encoded)
        self.assertEqual(out["youtube_processed.json"][ps.video_key(KEY,VIDEO)]["status"],"UNCERTAIN")
        self.assertEqual(out["content_ledger.json"]["slots"]["2027-01-01:rem_1"]["status"],"RETRY")
        self.assertEqual(out["identity.json"],ps.identity(KEY))

    def test_public_state_rejects_raw_fields_and_ids(self):
        with self.assertRaises(ValueError):ps.youtube_ledger({VIDEO:{"status":"PUBLISHED"}})
        with self.assertRaises(ValueError):ps.youtube_ledger({ps.video_key(KEY,VIDEO):{"status":"PUBLISHED","telegram_message_id":2}})
        with self.assertRaises(ValueError):ps.content_ledger({"slots":{"2027-01-01:rem_1":{"kind":"reminder","content_id":"person@example.invalid","status":"PUBLISHED"}}})
        with self.assertRaises(ValueError):ps.content_ledger({"slots":{"2027-01-01:rem_1":{"kind":"reminder","content_id":"REM-001","status":"PUBLISHED","telegram_message_id":1}}})

    def test_live_disabled_and_wrong_identity_block_entrypoint(self):
        base={bot.IDENTITY_FILE:ps.identity("b"*64)}
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"BOT_ENABLED",False),patch.object(bot,"process_youtube_rss") as rss,patch.object(bot,"process_scheduled_content") as content:
            self.assertEqual(bot.main(),1)
            rss.assert_not_called();content.assert_not_called()
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"BOT_ENABLED",True),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"CHANNEL_ID",CHANNEL),patch.object(bot,"CUTOVER_UTC","2020-01-01T00:00:00Z"),patch.object(bot,"load_json",side_effect=lambda p,d:base.get(p,d)),patch.object(bot,"process_youtube_rss") as rss:
            self.assertEqual(bot.main(),1);rss.assert_not_called()

    def test_actual_bootstrap_entrypoint_never_sends(self):
        yt={}
        state={bot.YT_LEDGER_FILE:yt}
        item={"video_id":VIDEO,"title":"TEST unpublished string","published_at":"2026-01-01T01:00:00Z","url":"https://www.youtube.com/watch?v="+VIDEO}
        def save(p,v):state[p]=v
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",True),patch.object(bot,"BOOTSTRAP_ALLOWED",True),patch.object(bot,"BOT_ENABLED",False),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"CHANNEL_ID",CHANNEL),patch.object(bot,"CUTOVER_UTC","2020-01-01T00:00:00Z"),patch.object(bot,"load_json",side_effect=lambda p,d:state.get(p,d)),patch.object(bot,"save_json",side_effect=save),patch.object(bot,"fetch_youtube_entries",return_value=[item]),patch.object(bot,"telegram_json") as send:
            self.assertEqual(bot.main(),0)
            send.assert_not_called()
            self.assertEqual(state[bot.YT_LEDGER_FILE],{ps.video_key(KEY,VIDEO):{"status":"BOOTSTRAPPED","retry_count":0}})
            self.assertEqual(state[bot.IDENTITY_FILE],ps.identity(KEY))

    def test_cutover_skips_old_video_and_slot(self):
        state={bot.YT_LEDGER_FILE:{},bot.CONTENT_LEDGER_FILE:{"slots":{},"used":{}}}
        item={"video_id":VIDEO,"title":"Fixture","published_at":"2026-12-31T04:00:00Z","url":"https://www.youtube.com/watch?v="+VIDEO}
        def save(p,v):state[p]=v
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"CHANNEL_ID",CHANNEL),patch.object(bot,"parse_cutover",return_value=datetime(2027,1,1,8,tzinfo=timezone.utc)),patch.object(bot,"load_json",side_effect=lambda p,d:state.get(p,d)),patch.object(bot,"save_json",side_effect=save),patch.object(bot,"fetch_youtube_entries",return_value=[item]),patch.object(bot,"telegram_json") as send,patch.object(bot,"datetime") as clk,patch.object(bot,"DAILY_SLOTS",[("rem_1","reminder",9,0)]),patch.object(bot,"AUTO_CONTENT_ENABLED",False):
            clk.now.return_value=datetime(2027,1,1,10,tzinfo=bot.IST)
            clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_youtube_rss())
            self.assertFalse(bot.process_scheduled_content())
            self.assertEqual(state[bot.YT_LEDGER_FILE][ps.video_key(KEY,VIDEO)]["status"],"BOOTSTRAPPED")
            send.assert_not_called()

    def test_new_video_send_stores_hmac_only_and_uncertain_no_resend(self):
        state={bot.YT_LEDGER_FILE:{}}
        item={"video_id":VIDEO,"title":"Private fixture","published_at":"2027-01-01T12:00:00Z","url":"https://www.youtube.com/watch?v="+VIDEO}
        def save(p,v):state[p]=v
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"CHANNEL_ID",CHANNEL),patch.object(bot,"parse_cutover",return_value=datetime(2027,1,1,8,tzinfo=timezone.utc)),patch.object(bot,"load_json",side_effect=lambda p,d:state.get(p,d)),patch.object(bot,"save_json",side_effect=save),patch.object(bot,"fetch_youtube_entries",return_value=[item]),patch.object(bot,"pick_thumbnail",return_value="https://i.ytimg.com/fixture"),patch.object(bot,"telegram_json",return_value={"ok":False,"delivery_uncertain":True,"description":"Private fixture"}) as send,patch.object(bot.time,"sleep"):
            self.assertTrue(bot.process_youtube_rss())
            self.assertFalse(bot.process_youtube_rss())
            send.assert_called_once()
            self.assertEqual(state[bot.YT_LEDGER_FILE][ps.video_key(KEY,VIDEO)]["status"],"UNCERTAIN")
            self.assertNotIn(VIDEO,json.dumps(state[bot.YT_LEDGER_FILE]))
            self.assertNotIn("Private fixture",json.dumps(state[bot.YT_LEDGER_FILE]))

if __name__=="__main__":unittest.main()
