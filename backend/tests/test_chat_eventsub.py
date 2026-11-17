"""EventSub WebSocket client and chat worker, against a local fake of the documented protocol.

Docs (2026-11-17): wss://eventsub.wss.twitch.tv/ws; session_welcome (payload.session.id,
keepalive_timeout_seconds) -> subscribe within 10 s; session_keepalive; notification; session_reconnect
(payload.session.reconnect_url: connect to it, wait for its welcome, then close the old one; the
subscriptions carry over); no replay of lost events. Create subscription: POST /helix/eventsub/subscriptions
-> 202; 409 when it already exists. Get Users: GET /helix/users?login=.. (max 100).
"""

import asyncio
import json
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from websockets.asyncio.server import serve

from app.chat.eventsub import EventSubClient
from app.chat.store import ChatStore
from app.chat.worker import ChatWorker
from app.models import Livestream, Recording, Streamer


def msg(kind, payload, sub_type=None):
    meta = {"message_id": str(uuid.uuid4()), "message_type": kind,
            "message_timestamp": datetime.now(timezone.utc).isoformat()}
    if sub_type:
        meta["subscription_type"] = sub_type
    return json.dumps({"metadata": meta, "payload": payload})


def welcome(sid, keepalive=10):
    return msg("session_welcome", {"session": {"id": sid, "status": "connected", "keepalive_timeout_seconds": keepalive}})


def chat(broadcaster_id, text):
    return msg("notification", {"subscription": {"type": "channel.chat.message"},
                                "event": {"broadcaster_user_id": broadcaster_id,
                                          "message": {"text": text, "fragments": [{"type": "text", "text": text}]}}},
               sub_type="channel.chat.message")


def test_client_handles_welcome_notifications_and_reconnect():
    events, welcomes, reconnected = [], [], []

    async def scenario():
        second_url = {}

        async def second(ws):
            await ws.send(welcome("S2"))
            await ws.send(chat("b1", "after reconnect"))
            await asyncio.sleep(1)

        async def first(ws):
            await ws.send(welcome("S1"))
            await ws.send(chat("b1", "hello"))
            await ws.send(msg("session_keepalive", {}))
            await ws.send(msg("session_reconnect", {"session": {"id": "S1", "reconnect_url": second_url["url"]}}))
            await asyncio.sleep(1)

        async with serve(second, "127.0.0.1", 0) as s2, serve(first, "127.0.0.1", 0) as s1:
            second_url["url"] = f"ws://127.0.0.1:{s2.sockets[0].getsockname()[1]}"
            stop = asyncio.Event()

            async def on_welcome(sid):
                welcomes.append(sid)

            async def on_event(sub_type, event):
                events.append(event["message"]["text"])
                if len(events) == 2:
                    stop.set()

            async def on_reconnected(sid):
                reconnected.append(sid)

            client = EventSubClient(f"ws://127.0.0.1:{s1.sockets[0].getsockname()[1]}")
            await asyncio.wait_for(client.run(on_welcome, on_event, stop, on_reconnected=on_reconnected), 5)

    asyncio.run(scenario())
    assert events == ["hello", "after reconnect"]
    assert welcomes == ["S1"]  # subscriptions carry over: no resubscribe after a reconnect message
    assert reconnected == ["S2"]


def test_client_reconnects_and_resubscribes_after_silence():
    welcomes = []

    async def scenario():
        async def handler(ws):
            await ws.send(welcome(f"S{len(welcomes) + 1}", keepalive=1))
            await asyncio.sleep(2)  # never sends keepalives

        async with serve(handler, "127.0.0.1", 0) as srv:
            stop = asyncio.Event()

            async def on_welcome(sid):
                welcomes.append(sid)
                if len(welcomes) == 2:
                    stop.set()

            async def on_event(sub_type, event):
                pass

            client = EventSubClient(f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}", keepalive_grace=0.5,
                                    retry_delays=(0.1,))
            await asyncio.wait_for(client.run(on_welcome, on_event, stop), 10)

    asyncio.run(scenario())
    assert welcomes == ["S1", "S2"]


# ---------------------------------------------------------------- worker


class FakeHelix:
    def __init__(self):
        self.users = {"alice": "111", "bob": "222"}
        self.subs = {}
        self.deleted = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer user-token"
        assert request.headers["Client-Id"] == "cid"
        path = request.url.path
        if path == "/helix/users":
            logins = request.url.params.get_list("login")
            return httpx.Response(200, json={"data": [{"id": self.users[l], "login": l} for l in logins if l in self.users]})
        if path == "/helix/eventsub/subscriptions" and request.method == "POST":
            body = json.loads(request.content)
            assert body["type"] == "channel.chat.message" and body["version"] == "1"
            assert body["transport"] == {"method": "websocket", "session_id": "S1"}
            assert body["condition"]["user_id"] == "42"
            b = body["condition"]["broadcaster_user_id"]
            sid = f"sub-{b}"
            self.subs[sid] = b
            return httpx.Response(202, json={"data": [{"id": sid, "status": "enabled", "cost": 0}], "total_cost": 0,
                                             "max_total_cost": 10})
        if path == "/helix/eventsub/subscriptions" and request.method == "DELETE":
            self.deleted.append(request.url.params["id"])
            self.subs.pop(request.url.params["id"], None)
            return httpx.Response(204)
        raise AssertionError(path)


class FakeTokens:
    async def access_token(self):
        return "user-token"

    def status(self):
        return {"connected": True, "login": "me", "user_id": "42"}


def _recording_streamer(sf, login, platform="twitch"):
    with sf() as s:
        st = Streamer(platform=platform, username=login, stream_url=f"https://www.twitch.tv/{login}",
                      permission_status="GRANTED", recording_enabled=True, is_live=True)
        s.add(st)
        s.flush()
        lv = Livestream(streamer_id=st.id, started_at=datetime.now(timezone.utc))
        s.add(lv)
        s.flush()
        rec = Recording(livestream_id=lv.id, streamer_id=st.id, status="RECORDING", quality="best",
                        segment_dir="/tmp/x", started_at=datetime.now(timezone.utc), restarts=0)
        s.add(rec)
        s.commit()
        return st.id, rec.id


@pytest.fixture
def worker_env(session_factory, tmp_path):
    helix = FakeHelix()
    w = ChatWorker(session_factory, tokens=FakeTokens(), client_id="cid",
                   http=httpx.AsyncClient(transport=httpx.MockTransport(helix.handler)),
                   store=ChatStore(tmp_path / "chat"), keep_seconds=300)
    return w, helix


def test_worker_subscribes_to_recorded_twitch_channels_and_counts_messages(session_factory, worker_env, tmp_path):
    w, helix = worker_env
    alice, _ = _recording_streamer(session_factory, "alice")
    _recording_streamer(session_factory, "yt", platform="youtube")  # not Twitch: ignored

    async def scenario():
        await w.reconcile("S1")
        assert set(helix.subs.values()) == {"111"}
        t = datetime.now(timezone.utc)
        await w.on_event("channel.chat.message", {"broadcaster_user_id": "111",
                                                  "message": {"text": "KEKW", "fragments": [{"type": "emote"}]}})
        from datetime import timedelta

        w.flush(t.replace(microsecond=0) + timedelta(seconds=2))

    asyncio.run(scenario())
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    rows = ChatStore(tmp_path / "chat").read(str(alice), now - timedelta(minutes=2), now + timedelta(minutes=1))
    assert sum(r["m"] for r in rows.values()) == 1
    assert sum(r["e"] + r["l"] for r in rows.values()) == 2


def test_worker_unsubscribes_when_recording_stops(session_factory, worker_env):
    w, helix = worker_env
    _, rec_id = _recording_streamer(session_factory, "alice")

    async def scenario():
        await w.reconcile("S1")
        with session_factory() as s:
            s.get(Recording, rec_id).status = "STOPPED"
            s.commit()
        await w.reconcile("S1")

    asyncio.run(scenario())
    assert helix.deleted == ["sub-111"] and helix.subs == {}


def test_new_session_resubscribes_everything(session_factory, worker_env):
    w, helix = worker_env
    _recording_streamer(session_factory, "alice")

    async def scenario():
        await w.reconcile("S1")
        w.session_lost()
        helix.subs.clear()
        await w.reconcile("S1")

    asyncio.run(scenario())
    assert set(helix.subs.values()) == {"111"}
