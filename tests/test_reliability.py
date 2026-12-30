import unittest
from unittest.mock import patch
from datetime import datetime
from copy import deepcopy
from urllib.error import HTTPError
import json
import scripts.telegram_automation as bot

def rec(id, url="https://quran.com/49/11"):
    return {"id":id,"approved":True,"review_status":"verified","source_url":url,
            "message":"Reminder "+url}

class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        bot.RUN_ERRORS.clear()
        block = patch.object(bot, "TELEGRAM_BLOCK", None)
        block.start()
        self.addCleanup(block.stop)
        disable = patch.object(bot, 'AUTO_CONTENT_ENABLED', False)
        disable.start()
        self.addCleanup(disable.stop)
        previous_slots = patch.object(bot, 'DAILY_SLOTS', [s for s in bot.DAILY_SLOTS if s[1] != 'dua'])
        previous_slots.start()
        self.addCleanup(previous_slots.stop)

    def test_source_host_and_citation_must_match(self):
        self.assertTrue(bot.is_verified_record(rec("REM-001")))
        for source in ["https://quran.com.evil.invalid/49/11", "http://quran.com/49/11",
                       "https://quran.com/99/99","https://quran.com/49/11?redirect=1",
                       "https://quran.com/49/11 https://sunnah.com/bukhari:6018"]:
            self.assertFalse(bot.is_verified_record(rec("REM-001",source)))
        wrong=rec("REM-001")
        wrong["message"]="https://quran.com/14/7"
        self.assertFalse(bot.is_verified_record(wrong))

    def test_rotation_uses_oldest_not_first_forever(self):
        bank=[rec(x) for x in ["REM-001","REM-002","REM-003"]]
        self.assertEqual(bot.pick_next_item(bank,["REM-001"]).get("id"),"REM-002")
        self.assertEqual(bot.pick_next_item(bank,["REM-002","REM-003","REM-001"]).get("id"),"REM-002")
        self.assertEqual(bot.pick_next_item(bank,["REM-003","REM-001","REM-002"]).get("id"),"REM-003")

    def test_uncertain_send_never_retries_transport(self):
        with patch.object(bot,"DRY_RUN",False), patch.object(bot.urllib.request,"urlopen",side_effect=TimeoutError("lost response")) as send:
            result=bot.telegram_json("sendMessage",{})
            self.assertTrue(result["delivery_uncertain"])
            send.assert_called_once()
        self.assertFalse(bot.can_attempt(bot.failed_record({},result)))

    def test_rate_limit_shared_across_stages_and_persisted(self):
        import io
        error=HTTPError("https://api.telegram.org",429,"blocked",{"Retry-After":"3600"},io.BytesIO(b'{"parameters":{"retry_after":1800}}'))
        with patch.object(bot,"DRY_RUN",False),patch.object(bot.urllib.request,"urlopen",side_effect=error) as send,patch.object(bot,"checkpoint") as save,patch.object(bot.time,"time",return_value=100):
            result=bot.telegram_json("sendMessage",{})
            self.assertTrue(result["deferred"])
            self.assertEqual(result["retry_at"],3700)
            self.assertEqual(bot.telegram_json("sendPoll",{}),result)
            send.assert_called_once()
            save.assert_called_once_with(bot.TELEGRAM_COOLDOWN_FILE,{"retry_at":3700})
            entry=bot.failed_record({},result)
            self.assertEqual(entry["retry_count"],0)
            self.assertFalse(bot.can_attempt(entry))

    def test_permanent_and_configuration_rejections(self):
        import io
        error=HTTPError("https://api.telegram.org",400,"bad record",{},io.BytesIO(b'{}'))
        with patch.object(bot,"DRY_RUN",False),patch.object(bot.urllib.request,"urlopen",side_effect=error):
            result=bot.telegram_json("sendMessage",{})
            self.assertEqual(bot.failed_record({},result)["status"],"FAILED")
        error=HTTPError("https://api.telegram.org",403,"forbidden",{},io.BytesIO(b'{}'))
        with patch.object(bot,"DRY_RUN",False),patch.object(bot.urllib.request,"urlopen",side_effect=error) as send:
            result=bot.telegram_json("sendMessage",{})
            self.assertTrue(result["deferred"])
            self.assertEqual(bot.failed_record({},result)["retry_count"],0)
            bot.telegram_json("sendMessage",{})
            send.assert_called_once()

    def test_cooldown_prevents_next_entry_point(self):
        with patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TEST_MODE","none"),patch.object(bot,"BOT_TOKEN","mock"),patch.object(bot,"CHAT_ID","mock"),patch.object(bot,"validate_runtime"),patch.object(bot,"load_json",return_value={"retry_at":5000}),patch.object(bot.time,"time",return_value=100),patch.object(bot,"process_youtube_rss") as rss:
            self.assertEqual(bot.main(),1)
            rss.assert_not_called()

    def test_known_errors_cap_retries(self):
        record={}
        for i in range(3):
            record=bot.failed_record(record,{"description":"rejected"})
        self.assertEqual(record["status"],"FAILED")
        self.assertFalse(bot.can_attempt(record))

    def test_telegram_current_poll_payload(self):
        q={"id":"QZ-test","question":"Q?","options":["A","B"],"correct_option_id":1,
           "explanation":"Answer https://quran.com/49/11"}
        with patch.object(bot,"telegram_json",return_value={"ok":True}) as send:
            bot.send_quiz(q)
            method,payload=send.call_args.args
            self.assertEqual(method,"sendPoll")
            self.assertEqual(payload["options"],[{"text":"A"},{"text":"B"}])
            self.assertEqual(payload["correct_option_ids"],[1])
            self.assertNotIn("correct_option_id",payload)
            self.assertEqual(payload["explanation_entities"], [{"type":"url","offset":7,"length":len("https://quran.com/49/11")}])
            q["correct_option_id"]=2
            self.assertFalse(bot.send_quiz(q)["ok"])
            send.assert_called_once()

if __name__ == "__main__":
    unittest.main()
