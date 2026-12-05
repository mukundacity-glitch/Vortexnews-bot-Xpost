import hashlib
import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from tools.deliver_discord_drafts import scheduled, breaking, webhook_url, deliver


def test_webhook_requires_discord_https():
    assert webhook_url("https://discord.com/api/webhooks/123/abc")
    for url in ("https://example.org/api/webhooks/123/abc",
                "http://discord.com/api/webhooks/123/abc",
                "https://discord.com/api/webhooks/123/abc?wait=true"):
        with pytest.raises(ValueError):
            webhook_url(url)


def test_only_reserved_verified_draft_is_forwarded(tmp_path):
    folder = tmp_path / "gw1-price"
    folder.mkdir()
    graphic = folder / "card.png"
    graphic.write_bytes(b"test")
    caption = folder / "caption.txt"
    caption.write_text("Confirmed price changes")
    row = {"key":"gw1:price","gameweek":1,"kind":"price","status":"generated",
           "release_status":"reserved","scheduled_for":"2026-12-03T00:30:00+00:00",
           "cutoff":"2026-12-03T01:00:00+00:00",
           "hashes":{p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in (graphic,caption)}}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"mode":"read_only_draft","x_posts":0,
                                    "results":[row,{"status":"retry_required"}]}))
    now = datetime(2026,12,3,0,30,tzinfo=timezone.utc)
    result = list(scheduled(tmp_path,now))
    assert len(result)==1
    assert result[0][0]=="scheduled:gw1:price"
    assert "07:30 PM EST" in result[0][1]
    assert result[0][2]=="Confirmed price changes"
    graphic.write_bytes(b"changed")
    with pytest.raises(ValueError):
        list(scheduled(tmp_path,now))


def test_breaking_caption_excludes_metadata_and_dedupes_across_dates(tmp_path):
    for day in ("2026-12-01","2026-12-02"):
        directory=tmp_path/day/"Club"/"Injuries"
        directory.mkdir(parents=True)
        (directory/"player_s1.png").write_bytes(b"image")
        (directory/"player_s1.txt").write_text("Player injured\n\n---\nGenerated: "+day)
    rows=list(breaking(tmp_path))
    assert len(rows)==2 and rows[0][0]==rows[1][0]
    assert rows[0][2]=="Player injured"


def test_confirmed_discord_message_no_mentions(tmp_path):
    image=tmp_path/"test.png"
    image.write_bytes(b"test")
    with patch("tools.deliver_discord_drafts.requests.post") as post:
        post.return_value.status_code=200
        post.return_value.json.return_value={"id":"123"}
        assert deliver("https://discord.com/api/webhooks/123/abc","Title","Caption",[image])=="123"
        kwargs=post.call_args.kwargs
        assert kwargs["params"]=={"wait":"true"}
        assert json.loads(kwargs["data"]["payload_json"])["allowed_mentions"]=={"parse":[]}
        assert kwargs["allow_redirects"] is False
        post.return_value.status_code=429
        with pytest.raises(RuntimeError):
            deliver("https://discord.com/api/webhooks/123/abc","Title","Caption",[image])
