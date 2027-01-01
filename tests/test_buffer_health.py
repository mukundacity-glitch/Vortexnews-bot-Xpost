import io,json,unittest
from email.message import Message
from urllib.error import HTTPError
from unittest.mock import patch
import buffer_health as b

class BufferTests(unittest.TestCase):
    def error(self,window=None,header=None,ratelimit=None):
        h=Message()
        if header:h["Retry-After"]=header
        if ratelimit:h["RateLimit"]=ratelimit
        body={"errors":[{"message":"SENSITIVE BODY","extensions":{"code":"RATE_LIMIT_EXCEEDED","window":window}}]}
        return HTTPError("https://api.buffer.com",429,"Too many requests",h,io.BytesIO(json.dumps(body).encode()))
    def test_limit_window_and_wait(self):
        r=b.rate_diagnostic(self.error("24h","123"))
        self.assertEqual(r["window"],"24h");self.assertEqual(r["retry_after_seconds"],123)
        self.assertNotIn("SENSITIVE",json.dumps(r))
    def test_header_fallback(self):
        r=b.rate_diagnostic(self.error(ratelimit='"15m"; r=0; t=42'))
        self.assertEqual(r["window"],"15m");self.assertEqual(r["retry_after_seconds"],42)
    def test_no_retry_or_write(self):
        with patch("buffer_health.urlopen",side_effect=self.error("30d","1234")) as call:
            with self.assertRaises(SystemExit): b.graphql("query { account { id } }","secret",stage="account")
            self.assertEqual(call.call_count,1)
        with self.assertRaises(ValueError):b.graphql("mutation { createPost }","secret",stage="test")
    def test_batch_orgs(self):
        org={"id":"a","limits":{"scheduledPosts":10}}
        c={"id":"c","name":"@FPLVortexM","service":"twitter","isDisconnected":False,"isLocked":False,"isQueuePaused":False}
        with patch.dict("os.environ",{"BUFFER_X_API_KEY":"secret"}),patch("buffer_health.graphql",side_effect=[
            {"account":{"organizations":[org,{**org,"id":"b"}]}},{"o0":[c],"o1":[]},
            {"posts":{"edges":[],"pageInfo":{"hasNextPage":False}}}]) as call:
            b.health();self.assertEqual(call.call_count,3)
