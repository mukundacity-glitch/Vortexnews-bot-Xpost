import asyncio
import base64
from unittest.mock import AsyncMock, Mock

import pytest
import requests

from src import buffer_x as buf


def response(code, payload):
    return Mock(status_code=code, json=Mock(return_value=payload))


def sent(**kwargs):
    return {"id": "buffer-post", "channelId": buf.CHANNEL, "channelService": "twitter",
            "status": "sent", "externalLink": "https://x.com/FPLVORTEXM/status/123456789", **kwargs}


def test_cannot_publish_to_another_service_or_handle():
    assert buf.receipt(sent()).tweet_id == "123456789"
    for patch in ({"channelId": "other"}, {"channelService": "facebook"}, {"status": "error"}):
        with pytest.raises(buf.BufferError):
            buf.receipt(sent() | patch)
    for patch in ({"status": "pending"}, {"externalLink": ""}, {"externalLink": "https://x.com/other/status/1"},
                  {"externalLink": "https://x.com.bad.tld/FPLVORTEXM/status/1"}):
        assert buf.receipt(sent() | patch) is None


def test_account_upload_submit_and_fetch_use_documented_buffer_endpoints(tmp_path):
    p = tmp_path / "test.png"
    p.write_bytes(b"test fixture")
    channel = {"id": buf.CHANNEL, "name": "@FplVortexM", "service": "twitter", "isDisconnected": False, "isLocked": False}
    queued = sent() | {"status": "pending", "externalLink": None}
    session = Mock()
    session.post.side_effect = [
        response(200, {"data": {"channels": [channel]}}),
        response(201, {"id": "image-1", "type": "image", "status": "ready"}),
        response(200, {"data": {"createPost": {"__typename": "PostActionSuccess", "post": queued}}}),
        response(200, {"data": {"post": sent()}}),
    ]
    async def run():
        client = buf.BufferX("test-only", session)
        await client.verify_account()
        aid = await client.upload_media(p)
        post = await client.submit("FPL news", aid)
        assert buf.receipt(post) is None
        assert buf.receipt(await client.fetch(post["id"])).tweet_id == "123456789"
    asyncio.run(run())
    check, upload, send, lookup = session.post.call_args_list
    assert check.kwargs["json"]["variables"]["input"] == {"organizationId": buf.ORGANIZATION}
    assert upload.args == (buf.UPLOAD,)
    assert upload.kwargs["data"] == b"test fixture"
    assert upload.kwargs["headers"]["Upload-Metadata"].endswith(base64.b64encode(buf.ORGANIZATION.encode()).decode())
    variables = send.kwargs["json"]["variables"]["input"]
    assert variables == {"text": "FPL news", "channelId": buf.CHANNEL,
                         "schedulingType": "automatic", "mode": "shareNow",
                         "assets": [{"image": {"id": "image-1"}}]}
    assert lookup.kwargs["json"]["variables"]["input"] == {"id": "buffer-post"}
    assert all(call.kwargs["allow_redirects"] is False for call in session.post.call_args_list)


@pytest.mark.parametrize("outcome,exception", [
    (response(401, {"message": "SECRET"}), buf.BufferRejected),
    (response(200, {"errors": [{"message": "SECRET"}]}), buf.BufferError),
    (requests.Timeout("SECRET"), buf.BufferError),
])
def test_submit_errors_are_sanitized_and_never_retried(outcome, exception):
    session = Mock()
    session.post.side_effect = [outcome]
    with pytest.raises(exception) as exc:
        asyncio.run(buf.BufferX("test-only", session).submit("news", "img"))
    assert "SECRET" not in str(exc.value)
    assert session.post.call_count == 1


def test_reconcile_one_buffer_post_without_double_submitting(monkeypatch):
    import main
    data = {}
    c = buf.BufferX("test-only", Mock())
    c.upload_media = AsyncMock(return_value="asset")
    c.submit = AsyncMock(return_value=sent() | {"status": "pending"})
    c.fetch = AsyncMock(return_value=sent() | {"status": "pending"})
    monkeypatch.setenv("BUFFER_X_MODE", "canary")
    monkeypatch.setattr(main, "save_data", Mock())
    monkeypatch.setattr(main, "record_posted", Mock())
    monkeypatch.setattr(main, "_VERIFICATION_RUNTIME", None)
    monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
    item = {"key": "news-item"}
    with pytest.raises(main.XBackoffError, match="buffer_receipt_pending"):
        asyncio.run(main._submit_buffer_x(c, "news", "graphic.png", item, data))
    assert data["buffer_x_pending"]["id"] == "buffer-post"
    main.record_posted.assert_not_called()
    main._save_confirmed_buffer_post(data["buffer_x_pending"]["item"], data, buf.receipt(sent()))
    assert "buffer_x_pending" not in data
    assert data["buffer_x_canary_post_id"] == "123456789"
    main.record_posted.assert_called_once()
    c.submit.assert_awaited_once()
