import json
import os
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock
from scripts import media_groups as mg
from scripts import public_state as ps
from scripts import telegram_automation as bot

KEY="a"*64
NOW=datetime(2027,1,1,15,tzinfo=timezone.utc)
VID="SampleVid01"
FB="100_200"
IG="300"
def hashval(domain,value):return ps.media_hash(KEY,domain,value)

def candidate(platform,ident,text,when=NOW,kind="video"):
    key=ps.video_key(KEY,ident) if platform=="youtube" else ps.meta_key(KEY,platform,ident)
    link={"youtube":"https://www.youtube.com/watch?v="+ident,
          "facebook":"https://www.facebook.com/posts/"+ident,
          "instagram":"https://www.instagram.com/reel/Example"+ident+"/"}[platform]
    return mg.describe({"platform":platform,"id":ident,"key":key,"kind":kind,"published":when,
       "link":link,"title":text if platform=="youtube" else "","caption":text if platform!="youtube" else ""})

class MatchingTests(unittest.TestCase):
    def test_musa_different_caption_exact_reference_two_terms(self):
        items=[
          candidate("youtube",VID,"Ek Maa Ne Apne Bachche Ko Nadi Mein Kyun Chhoda? Hazrat Musa (AS). Quran 28:7-13"),
          candidate("facebook",FB,"Prophet Musa's mother put her baby in the Nile. Quran 28:7–13"),
          candidate("instagram",IG,"The story of Moses and his mother near the river. Surah Al-Qasas (28:7-13)")]
        groups=mg.group_candidates(items)
        self.assertEqual([len(g) for g in groups],[3])
        self.assertTrue(any(a.startswith("ref-topic-term:") for a in mg.common_anchors(groups[0])))

    def test_jummah_different_caption_with_exact_hadith(self):
        items=[
          candidate("youtube",VID,"2027 Ka Pehla Jumma: Abbu Ne Calendar Par Kya Nishaan Lagaya? Sahih Bukhari 6464"),
          candidate("facebook",FB,"2027 has 53 Fridays. A father marked a calendar. Bukhari 6464"),
          candidate("instagram",IG,"Jumu'ah 2027, 53 Fridays; make every week count. Sahih Bukhari: 6464")]
        self.assertEqual([len(g) for g in mg.group_candidates(items)],[3])

    def test_reference_topic_only_and_timestamp_only_not_enough(self):
        a=candidate("youtube",VID,"Musa courage Quran 28:7-13")
        b=candidate("facebook",FB,"Moses patience Quran 28:7-13")
        c=candidate("instagram",IG,"Unrelated reminder for a different day")
        self.assertEqual(sorted(len(g) for g in mg.group_candidates([a,b,c])),[1,1,1])

    def test_ambiguous_multiple_same_platform_not_merged(self):
        a=candidate("youtube",VID,"Musa mother river Quran 28:7-13")
        b=candidate("youtube","SampleVid02","Musa mother child Quran 28:7-13")
        c=candidate("facebook",FB,"Musa mother story Quran 28:7-13")
        groups=mg.group_candidates([a,b,c])
        self.assertFalse(any(any(x["platform"]=="youtube" for x in g) and any(x["platform"]=="facebook" for x in g) for g in groups))

    def test_marker_different_wording_and_media_kind(self):
        a=candidate("youtube",VID,"First wording #mirror_20270101_a")
        b=candidate("facebook",FB,"Different copy #mirror_20270101_a")
        c=candidate("instagram",IG,"Completely different words #mirror_20270101_a")
        self.assertEqual([len(g) for g in mg.group_candidates([a,b,c])],[3])
        self.assertNotIn("mirror_",mg.grouped_caption([a,b,c]))
        photo=candidate("facebook",FB,"Photo #mirror_20270101_a",kind="photo")
        self.assertEqual(sorted(len(g) for g in mg.group_candidates([a,photo])),[1,1])

    def test_conflicting_markers_not_merged(self):
        a=candidate("youtube",VID,"Musa mother river Quran 28:7-13 #mirror_20270101_a")
        b=candidate("facebook",FB,"Musa mother river Quran 28:7-13 #mirror_20270101_b")
        self.assertEqual(sorted(len(g) for g in mg.group_candidates([a,b])),[1,1])

    def test_bounded_wait_and_exact_link_group(self):
        a=candidate("youtube",VID,"My original video")
        b=candidate("facebook",FB,"Watch on YouTube https://www.youtube.com/watch?v="+VID)
        self.assertEqual([len(g) for g in mg.group_candidates([a,b])],[2])
        expected={"youtube","facebook","instagram"}
        self.assertFalse(mg.ready([a,b],expected,NOW+timedelta(minutes=74)))
        self.assertTrue(mg.ready([a,b],expected,NOW+timedelta(minutes=75)))
        self.assertTrue(mg.ready([a,b],{"youtube","facebook"},NOW))

    def test_opaque_receipt_and_late_matching(self):
        a=candidate("youtube",VID,"Musa mother river Quran 28:7-13")
        b=candidate("facebook",FB,"Moses mother Nile Quran 28:7–13",NOW+timedelta(minutes=20))
        rec=mg.group_record([a],[a["key"]],"PUBLISHED",hashval)
        ledger={hashval("group",a["key"]):rec}
        ps.media_group_ledger(ledger)
        result,exact=mg.previous_group(b,ledger,hashval)
        self.assertEqual(result,rec);self.assertFalse(exact)
        self.assertTrue(mg.previous_group(a,ledger,hashval)[1])
        serialized=json.dumps(ledger)
        for raw in (VID,FB,"Musa","quran.com","youtube.com","published_at"):
            self.assertNotIn(raw,serialized)
        unrelated=candidate("facebook",FB,"Musa courage Quran 28:7-13",NOW+timedelta(minutes=20))
        self.assertIsNone(mg.previous_group(unrelated,ledger,hashval)[0])

    def test_receipt_rejects_raw_fields(self):
        a=candidate("youtube",VID,"Example")
        rec=mg.group_record([a],[a["key"]],"PUBLISHED",hashval)
        with self.assertRaises(ValueError):ps.media_group_ledger({hashval("group",a["key"]):{**rec,"message_id":123}})
        with self.assertRaises(ValueError):ps.media_group_ledger({hashval("group",a["key"]):{**rec,"matches":["raw caption"]}})

    def test_weak_late_match_on_already_represented_platform_not_suppressed(self):
        a=candidate("facebook",FB,"Musa mother river Quran 28:7-13")
        b=candidate("facebook","100_201","Moses mother Nile Quran 28:7-13")
        receipt=mg.group_record([a],[a["key"]],"PUBLISHED",hashval)
        self.assertIsNone(mg.previous_group(b,{hashval("group",a["key"]):receipt},hashval)[0])

    def test_group_thumbnail_fallback_only_on_definite_rejection(self):
        a=candidate("youtube",VID,"Fixture")
        b=candidate("facebook",FB,"Fixture")
        send=Mock(side_effect=[{"ok":False,"error_code":400},{"ok":True}])
        self.assertTrue(mg.send_group([a,b],"mock",send,lambda _: "https://i.ytimg.com/mock.jpg")["ok"])
        self.assertEqual([x.args[0] for x in send.call_args_list],["sendPhoto","sendMessage"])
        send=Mock(return_value={"ok":False,"delivery_uncertain":True})
        mg.send_group([a,b],"mock",send,lambda _: "https://i.ytimg.com/mock.jpg")
        send.assert_called_once()

class GroupEntryTests(unittest.TestCase):
    def data(self):
        when=NOW-timedelta(minutes=5)
        yt={"video_id":VID,"title":"Musa maa nadi Quran 28:7-13","description":"#mirror_20270101_a",
            "published_at":when.isoformat(),"url":"https://www.youtube.com/watch?v="+VID}
        fb={"id":FB,"platform":"facebook","kind":"Video","published":when,"link":"https://www.facebook.com/posts/"+FB,
            "caption":"Mother of Moses #mirror_20270101_a","photo":""}
        ig={"id":IG,"platform":"instagram","kind":"Reel","published":when,"link":"https://www.instagram.com/reel/ExampleIG/",
            "caption":"Musa's story #mirror_20270101_a","photo":""}
        return yt,fb,ig

    def test_actual_main_one_group_three_buttons_and_no_repeat(self):
        yt,fb,ig=self.data();saved={};writes=[]
        def load(p,d):return saved.get(p,d)
        def save(p,v):saved[p]=v;writes.append(p)
        def collect_youtube():
            self.assertTrue(bot.GROUP_COLLECT);bot.RECENT_RSS_ENTRIES.extend([yt]);return False
        def collect_meta():
            self.assertTrue(bot.GROUP_COLLECT);bot.RECENT_META_ENTRIES.extend([fb,ig]);return False
        env={"META_FACEBOOK_ENABLED":"1","META_INSTAGRAM_ENABLED":"1"}
        with patch.dict(os.environ,env,clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"validate_runtime"),patch.object(bot,"parse_cutover",return_value=NOW-timedelta(days=1)),patch.object(bot,"load_json",side_effect=load),patch.object(bot,"save_json",side_effect=save),patch.object(bot,"process_youtube_rss",side_effect=collect_youtube),patch.object(bot,"process_meta",side_effect=collect_meta),patch.object(bot,"process_scheduled_content",return_value=True) as daily,patch.object(bot,"process_engagement",return_value=False),patch.object(bot,"datetime") as clk,patch.object(bot,"pick_thumbnail",return_value="https://i.ytimg.com/mock.jpg"),patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":9}}) as send,patch.object(bot.time,"sleep"):
            clk.now.return_value=NOW;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertEqual(bot.main(),0);self.assertEqual(bot.main(),0)
            send.assert_called_once();self.assertEqual(daily.call_count,2)
            method,payload=send.call_args.args
            self.assertEqual(method,"sendPhoto")
            self.assertEqual({x["url"] for x in payload["reply_markup"]["inline_keyboard"][0]},{yt["url"],fb["link"],ig["link"]})
            self.assertNotIn("mirror_",payload["caption"])
            self.assertEqual(writes[0],bot.MEDIA_GROUP_LEDGER_FILE)
            self.assertEqual(saved[bot.YT_LEDGER_FILE][ps.video_key(KEY,VID)]["status"],"PUBLISHED")
            self.assertEqual(len(saved[bot.META_LEDGER_FILE]),2)
            raw=json.dumps({str(k):v for k,v in saved.items()})
            for secret in (VID,FB,"ExampleIG","message_id","mirror_20270101_a"):
                self.assertNotIn(secret,raw)

    def test_group_uncertain_receipt_no_repeat(self):
        yt,fb,ig=self.data();saved={}
        with patch.dict(os.environ,{"META_FACEBOOK_ENABLED":"1","META_INSTAGRAM_ENABLED":"1"},clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"MEDIA_BUDGET",None),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"parse_cutover",return_value=NOW-timedelta(days=1)),patch.object(bot,"load_json",side_effect=lambda p,d:saved.get(p,d)),patch.object(bot,"save_json",side_effect=lambda p,v:saved.update({p:v})),patch.object(bot,"RECENT_RSS_ENTRIES",[yt]),patch.object(bot,"RECENT_META_ENTRIES",[fb,ig]),patch.object(bot,"datetime") as clk,patch.object(bot,"pick_thumbnail",return_value="https://i.ytimg.com/mock.jpg"),patch.object(bot,"telegram_json",return_value={"ok":False,"delivery_uncertain":True}) as send,patch.object(bot.time,"sleep"):
            clk.now.return_value=NOW;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_grouped_media())
            self.assertFalse(bot.process_grouped_media())
            send.assert_called_once()
            self.assertTrue(all(r["status"]=="UNCERTAIN" for r in saved[bot.MEDIA_GROUP_LEDGER_FILE].values()))
            self.assertEqual(saved[bot.YT_LEDGER_FILE][ps.video_key(KEY,VID)]["status"],"UNCERTAIN")

    def test_legacy_published_source_suppresses_confident_new_platform(self):
        yt,fb,ig=self.data()
        saved={bot.YT_LEDGER_FILE:{ps.video_key(KEY,VID):{"status":"PUBLISHED"}}}
        with patch.dict(os.environ,{"META_FACEBOOK_ENABLED":"1","META_INSTAGRAM_ENABLED":"1"},clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"MEDIA_BUDGET",None),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"parse_cutover",return_value=NOW-timedelta(days=1)),patch.object(bot,"load_json",side_effect=lambda p,d:saved.get(p,d)),patch.object(bot,"save_json",side_effect=lambda p,v:saved.update({p:v})),patch.object(bot,"RECENT_RSS_ENTRIES",[yt]),patch.object(bot,"RECENT_META_ENTRIES",[fb,ig]),patch.object(bot,"datetime") as clk,patch.object(bot,"telegram_json") as send:
            clk.now.return_value=NOW;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_grouped_media())
            send.assert_not_called()
            self.assertEqual({x["status"] for x in saved[bot.META_LEDGER_FILE].values()},{"BOOTSTRAPPED"})
            receipt=next(iter(saved[bot.MEDIA_GROUP_LEDGER_FILE].values()))
            self.assertEqual(receipt["platforms"],["youtube"])

    def test_partial_timeout_then_late_platform_suppressed(self):
        yt,fb,ig=self.data();when=NOW-timedelta(minutes=90)
        yt["published_at"]=when.isoformat();fb["published"]=when+timedelta(minutes=15)
        saved={}
        env={"META_FACEBOOK_ENABLED":"1","META_INSTAGRAM_ENABLED":"1"}
        with patch.dict(os.environ,env,clear=True),patch.object(bot,"DRY_RUN",False),patch.object(bot,"BOOTSTRAP_ONLY",False),patch.object(bot,"TELEGRAM_BLOCK",None),patch.object(bot,"MEDIA_BUDGET",None),patch.object(bot,"HASH_KEY",KEY),patch.object(bot,"parse_cutover",return_value=NOW-timedelta(days=1)),patch.object(bot,"load_json",side_effect=lambda p,d:saved.get(p,d)),patch.object(bot,"save_json",side_effect=lambda p,v:saved.update({p:v})),patch.object(bot,"RECENT_RSS_ENTRIES",[yt]),patch.object(bot,"RECENT_META_ENTRIES",[]),patch.object(bot,"datetime") as clk,patch.object(bot,"pick_thumbnail",return_value="https://i.ytimg.com/mock.jpg"),patch.object(bot,"telegram_json",return_value={"ok":True,"result":{"message_id":9}}) as send,patch.object(bot.time,"sleep"):
            clk.now.return_value=NOW;clk.fromisoformat.side_effect=datetime.fromisoformat
            self.assertTrue(bot.process_grouped_media())
            bot.RECENT_META_ENTRIES.append(fb)
            self.assertTrue(bot.process_grouped_media())
            send.assert_called_once()
            self.assertEqual(saved[bot.META_LEDGER_FILE][ps.meta_key(KEY,"facebook",FB)]["status"],"BOOTSTRAPPED")

if __name__=="__main__":unittest.main()
