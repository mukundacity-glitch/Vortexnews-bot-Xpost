import copy
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from email.message import Message
from zoneinfo import ZoneInfo

from PIL import Image
import fpl_calendar as cal
import buffer_publish as pub
from buffer_client import BufferClient, BufferError


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "data/raw").mkdir(parents=True)
        (self.root / "data/drafts/test").mkdir(parents=True)
        shutil.copy(pub.ROOT / "config.yaml", self.root)
        shutil.copytree(pub.ROOT / "templates", self.root / "templates")
        shutil.copy(pub.ROOT / "FPL_VORTEX_X_Template_Light.png", self.root)
        for name in ("scheduled_posts", "reschedule_required"):
            (self.root / "data" / (name + ".json")).write_text("[]")
        (self.root / "data/posts.log").write_text("")
        samples = pub.ROOT / "tests/fixtures"
        b, fixtures = pub.read(samples / "bootstrap.json"), pub.read(samples / "fixtures.json")
        self.now = cal.utc("2030-10-30T12:00:00Z")
        self.calendar = cal.normalize(b, fixtures, ZoneInfo("America/New_York"), self.now)
        for name, data in (("bootstrap-static", b), ("fixtures", fixtures)):
            cal._json_write(self.root / "data/raw" / (name + ".json"), data)
        tags = " #FPL #FantasyPremierLeague #FPLVortex"
        self.caption = "a" * (275 - len(tags)) + tags
        self.post = {**cal.draft_metadata(1, "T-24h", self.calendar, now=self.now),
                     "caption": self.caption, "base_sha256": hashlib.sha256(
                         (self.root / "FPL_VORTEX_X_Template_Light.png").read_bytes()).hexdigest()}
        image = io.BytesIO()
        Image.new("RGB", (1440, 1800)).save(image, format="PNG")
        self.image = image.getvalue()
        self.value = {"schema_version": 1, "draft": self.post,
                      "image_path": "data/drafts/test/graphic.png",
                      "image_sha256": hashlib.sha256(self.image).hexdigest()}
        (self.root / self.value["image_path"]).write_bytes(self.image)
        cal._json_write(self.root / "data/drafts/test/post.json", self.value)
        self.client = Mock()
        self.client.target.return_value = ({"id": "org"}, {"id": "channel"}, 10)
        self.client.posts.return_value = []

    def flight(self, value=None):
        with patch.object(pub, "verify_forecast"):
            return pub.preflight(self.root, value or self.value, self.client, self.calendar, self.now)

    def remote(self, caption=None, when=None, status="scheduled"):
        return {"id": "remote", "text": caption or self.caption, "status": status,
                "channelId": "channel", "dueAt": when or self.post["scheduled_utc"],
                "sentAt": when if status == "sent" else None, "assets": [{"id": "asset"}]}

    def reserve(self):
        report = self.flight()
        pub.reserve(self.root, self.value, pub.digest(self.value), "run-1", report, history_confirmed=True)
        return report

    def commit(self):
        for args in (["init", "-q"], ["config", "user.name", "test"],
                     ["config", "user.email", "test@example.invalid"],
                     ["add", "data/scheduled_posts.json"], ["commit", "-qm", "reserve"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def test_review_is_read_only_and_reports_conflicts(self):
        report = self.flight()
        self.assertEqual(report["payload_sha256"], pub.digest(self.value))
        self.assertTrue(report["conflict_report"]["valid"])
        self.assertEqual(pub.ledger(self.root), [])
        self.client.upload.assert_not_called()
        self.client.create.assert_not_called()

    def test_wrong_approval_and_duplicate_reservation_rejected(self):
        report = self.flight()
        with self.assertRaisesRegex(ValueError, "approval"):
            pub.reserve(self.root, self.value, "wrong", "run-1", report, history_confirmed=True)
        self.reserve()
        with self.assertRaisesRegex(ValueError, "already reserved"):
            pub.reserve(self.root, self.value, pub.digest(self.value), "run-2", report, history_confirmed=True)

    def test_payload_changes_invalidate_approval(self):
        original = pub.digest(self.value)
        for key, changed in (("caption", self.caption.replace("a", "b", 1)),
                             ("scheduled_utc", cal.stamp(self.now + timedelta(hours=5)))):
            value = copy.deepcopy(self.value)
            value["draft"][key] = changed
            self.assertNotEqual(pub.digest(value), original)
        (self.root / self.value["image_path"]).write_bytes(b"different graphic")
        with self.assertRaisesRegex(ValueError, "Graphic changed"):
            pub.packet(self.root, "data/drafts/test/post.json")

    def test_caption_deadline_expiry_local_time_and_flags_fail_before_buffer(self):
        for key, changed in (("caption", "short"), ("fpl_deadline_utc", cal.stamp(self.now)),
                             ("scheduled_utc", cal.stamp(self.now)), ("scheduled_local", "wrong")):
            value = copy.deepcopy(self.value)
            value["draft"][key] = changed
            with self.assertRaises(ValueError):
                self.flight(value)
        cal._json_write(self.root / "data/reschedule_required.json", [{"reason": "deadline changed"}])
        with self.assertRaisesRegex(ValueError, "reschedule"):
            self.flight()
        self.client.target.assert_not_called()

    def test_forecast_gate_cannot_be_silently_skipped(self):
        with self.assertRaisesRegex(ValueError, "canonical consumer"):
            pub.preflight(self.root, self.value, self.client, self.calendar, self.now)
        self.client.target.assert_not_called()

    def test_queue_cap_and_duplicate_caption_block_writes(self):
        self.client.posts.return_value = [self.remote()] * 10
        with self.assertRaisesRegex(ValueError, "full"):
            self.flight()
        self.client.posts.side_effect = [[self.remote()], []]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.flight()
        self.client.create.assert_not_called()

    def test_external_queue_spacing_conflict_does_not_silently_move_post(self):
        self.client.posts.side_effect = [[self.remote(caption="unrelated content")], []]
        with self.assertRaisesRegex(ValueError, "Conflict plan"):
            self.flight()
        self.assertTrue((self.root / "out/buffer-conflicts.json").exists())

    def test_failed_remote_and_missing_local_records_block(self):
        self.client.posts.side_effect = [[self.remote(status="error")], []]
        with self.assertRaisesRegex(ValueError, "failed"):
            self.flight()
        self.client.posts.side_effect = None
        cal._json_write(self.root / "data/scheduled_posts.json", [
            {**self.post, "status": "scheduled", "buffer_id": "missing"}])
        with self.assertRaisesRegex(ValueError, "missing remotely"):
            self.flight()

    def test_commit_reservation_required_before_first_write(self):
        report = self.reserve()
        with self.assertRaisesRegex(ValueError, "Commit"):
            pub.submit(self.root, self.value, self.image, pub.digest(self.value), "run-1", report, self.client)
        self.client.upload.assert_not_called()

    def test_schedule_exact_asset_time_and_caption_then_verify_remote(self):
        report = self.reserve()
        self.commit()
        self.client.upload.return_value = "asset"
        self.client.create.return_value = self.remote()
        self.client.posts.return_value = [self.remote()]
        result = pub.submit(self.root, self.value, self.image, pub.digest(self.value), "run-1", report, self.client)
        self.assertEqual(result, "remote")
        self.client.create.assert_called_once_with("channel", self.caption, self.post["scheduled_utc"], "asset")
        self.assertEqual(pub.ledger(self.root)[0]["status"], "scheduled")
        with self.assertRaisesRegex(ValueError, "already used"):
            pub.submit(self.root, self.value, self.image, pub.digest(self.value), "run-1", report, self.client)
        self.assertEqual(self.client.create.call_count, 1)

    def test_ambiguous_timeout_remains_reserved_and_cannot_retry(self):
        report = self.reserve()
        self.commit()
        self.client.upload.return_value = "asset"
        self.client.create.side_effect = BufferError("timeout")
        with self.assertRaises(BufferError):
            pub.submit(self.root, self.value, self.image, pub.digest(self.value), "run-1", report, self.client)
        self.assertEqual(pub.ledger(self.root)[0]["status"], "uncertain")
        with self.assertRaisesRegex(ValueError, "already reserved"):
            pub.reserve(self.root, self.value, pub.digest(self.value), "run-2", report, history_confirmed=True)
        self.assertEqual(self.client.create.call_count, 1)

    def test_remote_mismatch_stays_uncertain(self):
        report = self.reserve()
        self.commit()
        self.client.upload.return_value = "asset"
        self.client.create.return_value = self.remote()
        wrong = self.remote()
        wrong["assets"] = [{"id": "wrong"}]
        self.client.posts.return_value = [wrong]
        with self.assertRaisesRegex(ValueError, "differs from exact approval"):
            pub.submit(self.root, self.value, self.image, pub.digest(self.value), "run-1", report, self.client)
        self.assertEqual(pub.ledger(self.root)[0]["status"], "uncertain")

    def test_prepare_does_not_copy_private_fields_or_approve(self):
        source = {**self.post, "entry_id": "private", "private_forecast": "private"}
        cal._json_write(self.root / "source.json", source)
        path, sha = pub.prepare(self.root, "source.json", self.value["image_path"], "new-post")
        value, _ = pub.packet(self.root, path)
        self.assertEqual(sha, pub.digest(value))
        self.assertNotIn("private", path.read_text())
        self.assertNotIn("approved_for_publishing", value["draft"])


class ClientTest(unittest.TestCase):
    def test_page_two_required_and_broken_cursor_rejected(self):
        client = BufferClient("secret")
        def page(rows, more=False, cursor=None):
            return {"posts": {"edges": [{"node": {"id": x}} for x in rows],
                              "pageInfo": {"hasNextPage": more, "endCursor": cursor}}}
        with patch.object(client, "graphql", side_effect=[page(["1"], True, "next"), page(["2"])]) as call:
            self.assertEqual([p["id"] for p in client.posts("org", "channel", ["sent"])], ["1", "2"])
            self.assertIn('after:"next"', call.call_args.args[0])
        with patch.object(client, "graphql", return_value=page(["1"], True, None)):
            with self.assertRaisesRegex(BufferError, "incomplete"):
                client.posts("org", "channel", ["sent"])

    def test_rate_limit_has_no_retry_or_sensitive_body(self):
        headers = Message()
        headers["Retry-After"] = "123"
        exc = HTTPError("https://api.buffer.com", 429, "secret", headers, io.BytesIO(b'{"errors":[]}'))
        with patch("buffer_client.build_opener") as opener:
            opener.return_value.open.side_effect = exc
            with self.assertRaises(BufferError) as error:
                BufferClient("secret").graphql("query { account { id } }")
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertNotIn("secret", str(error.exception))
            self.assertIn("123", str(error.exception))

    def test_create_uses_exact_schedule_and_asset_not_immediate_mode(self):
        client = BufferClient("secret")
        with patch.object(client, "graphql", return_value={"createPost": {
                "__typename": "PostActionSuccess", "post": {"id": "ok"}}}) as call:
            client.create("channel", 'caption with "quotes"', "due", "asset")
            query = call.call_args.args[0]
            self.assertIn("mode:customScheduled", query)
            self.assertIn("schedulingType:automatic", query)
            self.assertIn('image:{id:"asset"}', query)
            self.assertNotIn("addToQueue", query)


if __name__ == "__main__":
    unittest.main()
