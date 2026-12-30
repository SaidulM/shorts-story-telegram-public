import io
import json
import socket
import unittest
from urllib.error import HTTPError,URLError
from unittest.mock import Mock,patch
from scripts import preflight
from scripts import telegram_automation as bot

CHANNEL="UC"+"A"*22
OTHER="UC"+"B"*22
TOKEN="123456789:"+"X"*35
CHAT="-1001234567890"

def atom(root="",entries=()):
    body='<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">'+root
    for channel in entries:
        body+='<entry><yt:videoId>Fixture0001</yt:videoId><yt:channelId>'+channel+'</yt:channelId><published>2027-01-01T00:00:00Z</published></entry>'
    return (body+'</feed>').encode()

class RSSIdentityTests(unittest.TestCase):
    def test_real_polling_structure_root_stripped_entries_full(self):
        root="<id>yt:channel:"+CHANNEL[2:]+"</id><yt:channelId>"+CHANNEL[2:]+"</yt:channelId>"
        result=bot.parse_youtube_feed(atom(root,[CHANNEL]),CHANNEL)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["video_id"],"Fixture0001")

    def test_official_notification_entry_only_structure(self):
        self.assertEqual(len(bot.parse_youtube_feed(atom("",[CHANNEL]),CHANNEL)),1)

    def test_mismatched_root_or_entry_rejected(self):
        cases=[atom("<yt:channelId>"+OTHER[2:]+"</yt:channelId>",[CHANNEL]),
               atom("<id>yt:channel:"+OTHER[2:]+"</id>",[CHANNEL]),
               atom("<yt:channelId>"+CHANNEL[2:]+"</yt:channelId>",[OTHER]),
               atom("",[OTHER])]
        for xml in cases:
            with self.assertRaises(bot.FeedError):bot.parse_youtube_feed(xml,CHANNEL)

    def test_empty_feed_requires_verifiable_root(self):
        self.assertEqual(bot.parse_youtube_feed(atom("<yt:channelId>"+CHANNEL[2:]+"</yt:channelId>"),CHANNEL),[])
        with self.assertRaisesRegex(bot.FeedError,"no verifiable"):bot.parse_youtube_feed(atom(),CHANNEL)
        with self.assertRaisesRegex(bot.FeedError,"not valid XML"):bot.parse_youtube_feed(b"private malformed response",CHANNEL)

class DiagnosticTests(unittest.TestCase):
    def test_config_formats_are_redacted(self):
        for token,chat,pattern in [("",CHAT,"token secret missing"),("https://example.invalid/private",CHAT,"token format invalid"),(TOKEN,"","channel secret missing"),(TOKEN,"https://t.me/private","channel format invalid")]:
            with self.assertRaisesRegex(preflight.ReadCheckError,pattern) as ctx:
                preflight.telegram_check(token,chat)
            self.assertNotIn("example.invalid",str(ctx.exception))
            self.assertNotIn("t.me/private",str(ctx.exception))

    def test_http_stage_diagnostics_no_raw_url_or_body(self):
        for method,status,pattern in [("getMe",401,"token invalid"),("getChat",400,"channel not found"),("getChatMember",403,"membership access forbidden")]:
            err=HTTPError("https://api.telegram.org/bot"+TOKEN+"/"+method,status,"private body",{},io.BytesIO(b"private response"))
            reader=preflight.TelegramReader(TOKEN,Mock(side_effect=err))
            with self.assertRaises(preflight.ReadCheckError) as ctx:
                reader.get(method,{})
            detail=str(ctx.exception)
            self.assertIn(method+": HTTP "+str(status),detail)
            self.assertIn(pattern,detail)
            self.assertNotIn(TOKEN,detail)
            self.assertNotIn("private",detail)

    def test_dns_timeout_and_rss_http_distinguished(self):
        for error,pattern in [(URLError(socket.gaierror("private hostname")),"DNS resolution failed"),(TimeoutError("private URL"),"network timeout"),(HTTPError("https://example.invalid/private",403,"private body",{},None),"HTTP 403")]:
            with patch.object(bot,"fetch_youtube_entries",side_effect=error):
                with self.assertRaises(preflight.ReadCheckError) as ctx:
                    preflight.youtube_check(CHANNEL)
                self.assertIn(pattern,str(ctx.exception))
                self.assertNotIn("private",str(ctx.exception))

    def test_wrong_target_and_permission_are_distinguished(self):
        reader=Mock()
        reader.get.side_effect=[{"id":123,"is_bot":True},{"id":-123,"type":"group"}]
        with patch.object(preflight,"TelegramReader",return_value=reader):
            with self.assertRaisesRegex(preflight.ReadCheckError,"not a Telegram channel"):
                preflight.telegram_check(TOKEN,CHAT)
        reader=Mock()
        reader.get.side_effect=[{"id":123,"is_bot":True},{"id":-123,"type":"channel"},{"status":"administrator","can_post_messages":False}]
        with patch.object(preflight,"TelegramReader",return_value=reader):
            with self.assertRaisesRegex(preflight.ReadCheckError,"lacks permission"):
                preflight.telegram_check(TOKEN,CHAT)

    def test_rss_error_label_uses_only_safe_parser_diagnosis(self):
        with patch.object(bot,"fetch_youtube_entries",side_effect=bot.FeedError("feed channel identity mismatch")):
            with self.assertRaisesRegex(preflight.ReadCheckError,"YouTube RSS: feed channel identity mismatch"):
                preflight.youtube_check(CHANNEL)

if __name__=="__main__":unittest.main()
