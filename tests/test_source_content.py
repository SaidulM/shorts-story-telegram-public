import json
import unittest
from datetime import datetime,timezone
from urllib.parse import urlsplit
from unittest.mock import patch
from scripts import source_content as source
from scripts import telegram_automation as bot
from scripts import public_state

class FakeResponse:
    status=200
    headers={"Content-Type":"application/json"}
    def __init__(self,url,value):
        self.url=url
        self.value=value
    def geturl(self): return self.url
    def read(self,n): return json.dumps(self.value,ensure_ascii=False).encode()
    def __enter__(self): return self
    def __exit__(self,*_): pass

def quran_fixture(url):
    parts=urlsplit(url).path.split("/")
    if "translations" in parts:
        lang=parts[-1];return {"translations":[{"key":source.QURAN_EDITIONS[lang],"language_iso_code":lang,"version":"1.2.3"}]}
    chapter,verse=parts[-2:]
    return {"result":{"sura":chapter,"aya":verse,"arabic_text":"نص عربي تجريبي","translation":"TEST fixture "+parts[-3],"footnotes":"TEST footnote"}}

def hadith_fixture(lang="en",ident="4560"):
    return {"id":ident,"grade":"Authentic","grade_ar":"صحيح","attribution":"Agreed upon",
            "attribution_ar":"متفق عليه","translations":["en","hi","bn"],"title":"TEST source title",
            "hadeeth":f"TEST fixture {lang}","hadeeth_ar":"نص تجريبي"}

class SourceTests(unittest.TestCase):
    def setUp(self):
        bot.RUN_ERRORS.clear()
        p=patch.object(bot,"parse_cutover",return_value=datetime(1970,1,1,tzinfo=timezone.utc));p.start();self.addCleanup(p.stop)

    def test_topic_only_today_and_friday(self):
        now=datetime(2027,1,1,18,tzinfo=bot.IST) # Friday
        old={"published_at":"2026-12-31T05:00:00Z","title":"Charity"}
        todays={"published_at":"2027-01-01T06:00:00Z","title":"Namaz Ki Galti","description":"Untrusted claims"}
        future={"published_at":"2027-01-01T23:00:00Z","title":"Dua"}
        self.assertEqual(source.choose_topic([old,todays,future],now),"prayer")
        self.assertEqual(source.choose_topic([todays],now,prefer_friday=True),"friday")
        next_day=datetime(2027,1,2,18,tzinfo=bot.IST)
        self.assertEqual(source.choose_topic([todays],next_day),"general")

    def test_quran_editions_and_complete_text(self):
        def opener(req,timeout):return FakeResponse(req.full_url,quran_fixture(req.full_url))
        engine=source.SourceEngine(opener=opener)
        result=engine.quran_record((2,201),"dua",dict(source.DUAS)[(2,201)])
        self.assertEqual(result["source_url"],"https://quran.com/2/201")
        self.assertEqual(result["version"],dict.fromkeys(("en","hi","bn"),"1.2.3"))
        self.assertIn("TEST fixture english_rwwad",result["message"])
        self.assertIn("TEST footnote",result["message"])
        self.assertIn("Rabbana atina",result["message"])
        self.assertLess(result["message"].index("ENGLISH"),result["message"].index("हिन्दी"))
        self.assertLess(result["message"].index("हिन्दी"),result["message"].index("বাংলা"))

    def test_quran_mismatched_reference_and_missing_edition(self):
        def bad_ref(req,timeout):
            data=quran_fixture(req.full_url)
            if "result" in data:data["result"]["aya"]="999"
            return FakeResponse(req.full_url,data)
        with self.assertRaises(source.SourceUnavailable):source.SourceEngine(opener=bad_ref).quran_record((2,201),"dua")
        def missing(req,timeout):return FakeResponse(req.full_url,{"translations":[]})
        with self.assertRaises(source.SourceUnavailable):source.SourceEngine(opener=missing).versions()

    def test_hadith_sahih_only_and_quiz(self):
        fixture=hadith_fixture()
        self.assertEqual(source.safe_hadith_grade(fixture),2)
        for change in [{"grade":"Good"},{"grade_ar":"حسن"},{"attribution_ar":"رواه الترمذي"}]:
            self.assertIsNone(source.safe_hadith_grade({**fixture,**change}))
        def opener(req,timeout):return FakeResponse(req.full_url,fixture)
        engine=source.SourceEngine(opener=opener)
        q=engine.hadith_record("4560","quiz")
        self.assertEqual(q["correct_option_id"],2)
        self.assertIn("https://hadeethenc.com/en/browse/hadith/4560",q["explanation"])
        self.assertEqual(engine.hadith_record("4560","nasihat")["source_origin"],"HadeethEnc.com")

    def test_network_budget_and_host_fail_closed(self):
        with patch.object(source.SourceEngine,"get",side_effect=source.SourceUnavailable("offline")):
            record=source.fallback_dua("2027-01-01:dua",set())
            self.assertIn("Reviewed offline fallback",record["message"])
        engine=source.SourceEngine(max_requests=0)
        with self.assertRaises(source.SourceUnavailable):engine.get("quranenc.com","/api/v1/translations/list/en")
        with self.assertRaises(source.SourceUnavailable):engine.get("facebook.com","/api/v1/nope")

    def test_independent_provider_failover(self):
        def opener(req,timeout):
            url=req.full_url
            if "hadeethenc.com" in url:
                raise OSError("offline")
            return FakeResponse(url,quran_fixture(url))
        engine=source.SourceEngine(opener=opener)
        record=engine.choose("nasihat","nasihat","2027-01-01","prayer",set())
        self.assertEqual(record["source_origin"],"QuranEnc.com")
        self.assertIn("8:00 PM",record["message"])
        self.assertIn("hadeethenc.com",engine.unavailable_hosts)
        def reversed_outage(req,timeout):
            url=req.full_url
            if "quranenc.com" in url:
                raise OSError("offline")
            if "search" in url:
                return FakeResponse(url,[{"id":"4560"}])
            return FakeResponse(url,hadith_fixture())
        engine=source.SourceEngine(opener=reversed_outage)
        self.assertEqual(engine.choose("reminder","rem_1","2027-01-01","prayer",set())["source_origin"],"HadeethEnc.com")
        self.assertIn("quranenc.com",engine.unavailable_hosts)

    def test_provider_retry_after_persists(self):
        import io
        from urllib.error import HTTPError
        error=HTTPError("https://quranenc.com",429,"wait",{"Retry-After":"3600"},io.BytesIO(b'{}'))
        cooldowns={}
        with patch.object(source.time,"time",return_value=100),patch("builtins.print"):
            from unittest.mock import Mock
            opener=Mock(side_effect=error)
            persist=Mock()
            engine=source.SourceEngine(opener=opener,cooldowns=cooldowns,save_cooldowns=persist)
            with self.assertRaises(source.SourceUnavailable):engine.versions()
            self.assertEqual(cooldowns,{"quranenc.com":3700})
            persist.assert_called_once_with(cooldowns)
            engine=source.SourceEngine(opener=opener,cooldowns=cooldowns)
            with self.assertRaises(source.SourceUnavailable):engine.versions()
            opener.assert_called_once()

    def test_total_outage_requires_reviewed_fallback(self):
        engine=source.SourceEngine(opener=lambda req,timeout: (_ for _ in ()).throw(OSError("offline")))
        for kind,slot in (("nasihat","nasihat"),("quiz","quiz_1")):
            with self.assertRaises(source.SourceUnavailable):
                engine.choose(kind,slot,"2027-01-01","prayer",set())
        self.assertEqual(engine.remaining,source.MAX_REQUESTS-2)

    def test_entry_point_total_provider_outage_uses_reviewed_content(self):
        from pathlib import Path
        from unittest.mock import Mock
        cit="https://quran.com/49/11"
        base={"approved":True,"review_status":"verified","source_url":cit}
        ledger={"slots":{},"used":{}}
        banks={bot.CONTENT_LEDGER_FILE:ledger,bot.IDENTITY_FILE:public_state.identity("a"*64),bot.YT_LEDGER_FILE:{},
               bot.REMINDERS_FILE:[{**base,"id":"REM-001","message":"Reviewed reminder "+cit},{**base,"id":"REM-002","message":"Reviewed reminder 2 "+cit}],
               bot.QUIZZES_FILE:[{**base,"id":"QZ-001","question":"Q?","options":["A","B"],"correct_option_id":0,"explanation":"Reference "+cit},{**base,"id":"QZ-002","question":"Q2?","options":["A","B"],"correct_option_id":1,"explanation":"Reference "+cit}],
               bot.NASIHAT_FILE:[{**base,"id":"NAS-001","nasihat_html":"Reviewed Nasihat "+cit}]}
        with patch.object(bot,"BOT_ENABLED",True),patch.object(bot,"CHANNEL_ID","UC"+"A"*22),patch.object(bot,"HASH_KEY","a"*64),patch.object(bot,"AUTO_CONTENT_ENABLED",True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"TEST_MODE","none"),patch.object(bot,"BOT_TOKEN","mock"),patch.object(bot,"CHAT_ID","mock"),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"load_json",side_effect=lambda p,d:banks.get(p,d)),patch.object(bot,"fetch_youtube_entries",return_value=[]),patch.object(bot,"datetime") as clk,patch.object(source.SourceEngine,"get",side_effect=source.SourceUnavailable("both offline")),patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":8}}) as send,patch.object(bot,"save_json"),patch.object(bot.time,"sleep"):
            clk.now.return_value=datetime(2027,1,1,20,0,tzinfo=bot.IST)
            self.assertEqual(bot.main(),0)
            self.assertEqual(send.call_count,6)
            self.assertEqual(ledger["slots"]["2027-01-01:dua"]["source_origin"],"Reviewed Quran fallback")
            self.assertEqual(ledger["slots"]["2027-01-01:nasihat"]["content_id"],"NAS-001")
            self.assertEqual(bot.main(),0)
            self.assertEqual(send.call_count,6)

    def test_new_dua_slot_exact_time_and_dedupe(self):
        self.assertIn(("dua","dua",19,0),bot.DAILY_SLOTS)
        self.assertIn(("nasihat","nasihat",20,0),bot.DAILY_SLOTS)
        ledger={"slots":{},"used":{}}
        with patch.object(bot,"DAILY_SLOTS",[("dua","dua",19,0)]),patch.object(bot,"AUTO_CONTENT_ENABLED",False),patch.object(bot,"DRY_RUN",False),patch.object(bot,"TEST_MODE","none"),patch.object(bot,"load_json",side_effect=lambda path,default:ledger if path==bot.CONTENT_LEDGER_FILE else default),patch.object(bot,"datetime") as clk,patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":8}}) as send,patch.object(bot,"save_json"),patch.object(bot.time,"sleep"):
            clk.now.return_value=datetime(2027,1,1,18,59,tzinfo=bot.IST)
            self.assertFalse(bot.process_scheduled_content())
            clk.now.return_value=datetime(2027,1,1,19,0,tzinfo=bot.IST)
            self.assertTrue(bot.process_scheduled_content())
            self.assertFalse(bot.process_scheduled_content())
            send.assert_called_once()
            payload=send.call_args.args[1]
            self.assertIn("EVENING DUA",payload["text"])
            self.assertEqual(ledger["slots"]["2027-01-01:dua"]["status"],"PUBLISHED")
            self.assertNotIn("source_url",ledger["slots"]["2027-01-01:dua"])
            self.assertNotIn("telegram_message_id",ledger["slots"]["2027-01-01:dua"])

    def test_source_send_refuse_forged_origin(self):
        with patch.object(bot,"telegram_json") as send:
            self.assertFalse(bot.send_source_record({"id":"HADITH-99","source_origin":"HadeethEnc.com","source_url":"https://unknown.example/99","kind":"quiz"})["ok"])
            send.assert_not_called()

    def test_dynamic_source_slot_uses_theme_and_sends_once(self):
        ledger={"slots":{},"used":{}}
        rec=source.fallback_dua("2027-01-01:dua",set())
        with patch.object(bot,"DAILY_SLOTS",[("dua","dua",19,0)]),patch.object(bot,"AUTO_CONTENT_ENABLED",True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"TEST_MODE","none"),patch.object(bot,"RECENT_RSS_ENTRIES",[{"title":"Namaz","published_at":"2027-01-01T05:00:00Z"}]),patch.object(bot,"load_json",side_effect=lambda path,default:ledger if path==bot.CONTENT_LEDGER_FILE else default),patch.object(bot,"datetime") as clk,patch.object(source.SourceEngine,"choose",return_value=rec) as choose,patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":7}}) as send,patch.object(bot,"save_json"),patch.object(bot.time,"sleep"):
            clk.now.return_value=datetime(2027,1,1,19,0,tzinfo=bot.IST)
            self.assertTrue(bot.process_scheduled_content())
            self.assertEqual(choose.call_args.args[3],"prayer")
            self.assertFalse(bot.process_scheduled_content())
            send.assert_called_once()

if __name__=="__main__":unittest.main()
