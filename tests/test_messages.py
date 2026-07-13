"""
End-to-end through the real FastAPI app, with upstream mocked at the service boundary.
No test here needs a credential or touches the network.
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from router.config import Settings, load_routing
from router.core.session import SessionStore
from router.main import app
from router.services.logstore import LogStore
from router.services.upstream import Upstream

OPUS = "claude-opus-4-8"
HAIKU = "claude-haiku-4-5-20251001"

SSE = (
    b'event: message_start\n'
    b'data: {"type":"message_start","message":{"usage":{"input_tokens":100,"output_tokens":1}}}\n\n'
    b'event: ping\ndata: {"type":"ping"}\n\n'
    b'event: content_block_delta\n'
    b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"hi"}}\n\n'
    b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":25}}\n\n'
    b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
)


@pytest.fixture
def seen() -> list[httpx.Request]:
    return []


@pytest.fixture
def client(tmp_path, seen, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, content=SSE, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"id": "msg_1", "usage": {"input_tokens": 100, "output_tokens": 25}})

    monkeypatch.setenv("ROUTER_DB_PATH", str(tmp_path / "t.db"))
    with TestClient(app) as c:
        c.app.state.settings = Settings(
            db_path=str(tmp_path / "t.db"),
            routing=load_routing("routing.yaml"),
        )
        c.app.state.upstream = Upstream("https://api.anthropic.com", transport=httpx.MockTransport(handler))
        c.app.state.logstore = LogStore(str(tmp_path / "t.db"))
        c.app.state.sessions = SessionStore()
        yield c


def post(client, messages, model=OPUS, stream=False, headers=None, **extra):
    payload = {"model": model, "max_tokens": 1024, "messages": messages, **extra}
    if stream:
        payload["stream"] = True
    return client.post("/v1/messages", json=payload, headers={"x-api-key": "sk-test", **(headers or {})})


def sent(seen) -> dict:
    return json.loads(seen[-1].content)


TOOL_RESULT = [
    {"role": "user", "content": "read config.py"},
    {"role": "assistant", "content": "ok"},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x = 1"}]},
]
HARD = [{"role": "user", "content":
         "refactor the auth layer to rotate JWTs and explain the trade-offs against cookies first"}]


class TestRouting:
    def test_mechanical_turn_is_downgraded(self, client, seen):
        assert post(client, TOOL_RESULT).status_code == 200
        assert sent(seen)["model"] == HAIKU

    def test_hard_turn_stays_on_the_top_model(self, client, seen):
        post(client, HARD)
        assert sent(seen)["model"] == OPUS

    def test_only_the_model_field_is_rewritten(self, client, seen):
        post(client, TOOL_RESULT, temperature=0.4, max_tokens=99)
        body = sent(seen)
        assert body["max_tokens"] == 99
        assert body["temperature"] == 0.4
        assert body["messages"] == TOOL_RESULT

    def test_auth_headers_are_forwarded_untouched(self, client, seen):
        post(client, TOOL_RESULT)
        assert seen[-1].headers["x-api-key"] == "sk-test"

    def test_host_header_is_not_leaked_upstream(self, client, seen):
        # If we forwarded the proxy's Host, upstream would reject the request.
        post(client, TOOL_RESULT)
        assert seen[-1].headers["host"] == "api.anthropic.com"


class TestOverrideEndToEnd:
    def test_prefix_forces_the_tier_and_never_reaches_the_model(self, client, seen):
        post(client, [{"role": "user", "content": "~ refactor the entire auth architecture"}])
        body = sent(seen)
        assert body["model"] == HAIKU                       # forced down despite hard wording
        assert body["messages"][0]["content"] == "refactor the entire auth architecture"

    def test_header_override(self, client, seen):
        post(client, TOOL_RESULT, headers={"X-Router-Tier": "top"})
        assert sent(seen)["model"] == OPUS


class TestStreaming:
    def test_relayed_bytes_are_identical_to_upstream(self, client):
        # The client parses this stream. If we alter one byte of it, we break their editor.
        resp = post(client, TOOL_RESULT, stream=True)
        assert resp.status_code == 200
        assert resp.content == SSE

    def test_streamed_usage_is_captured_into_the_log(self, client):
        post(client, TOOL_RESULT, stream=True)
        row = client.app.state.logstore.rows()[-1]
        assert row["streamed"] == 1
        assert (row["input_tokens"], row["output_tokens"]) == (100, 25)
        assert row["saved"] > 0


class TestDecisionLog:
    def test_a_downgrade_records_a_positive_saving(self, client):
        post(client, TOOL_RESULT)
        row = client.app.state.logstore.rows()[-1]
        assert row["requested_model"] == OPUS
        assert row["chosen_model"] == HAIKU
        assert row["bucket"] == "trivial"
        assert row["baseline_cost"] > row["actual_cost"]
        assert row["saved"] == pytest.approx(row["baseline_cost"] - row["actual_cost"])

    def test_no_downgrade_records_no_saving(self, client):
        post(client, HARD)
        assert client.app.state.logstore.rows()[-1]["saved"] == 0.0

    def test_override_is_flagged(self, client):
        post(client, TOOL_RESULT, headers={"X-Router-Tier": "cheap"})
        assert client.app.state.logstore.rows()[-1]["overridden"] == 1

    def test_no_prompt_content_is_ever_persisted(self, client):
        secret = "my password is hunter2"
        post(client, [{"role": "user", "content": secret}])
        row = client.app.state.logstore.rows()[-1]
        assert secret not in " ".join(str(v) for v in tuple(row))


class TestFailOpen:
    def test_classifier_crash_forwards_the_request_unmodified(self, client, seen, monkeypatch):
        # A bug in a cost optimization must never break someone's coding session. The worst
        # acceptable outcome is that they pay what they'd have paid without us.
        monkeypatch.setattr(
            "router.api.messages.classify",
            lambda _: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        resp = post(client, TOOL_RESULT)
        assert resp.status_code == 200
        assert sent(seen)["model"] == OPUS      # the model the client actually asked for

    def test_disabled_router_is_pure_passthrough(self, client, seen):
        client.app.state.settings = Settings(disabled=True, routing=load_routing("routing.yaml"))
        post(client, TOOL_RESULT)
        assert sent(seen)["model"] == OPUS

    def test_upstream_error_is_relayed_not_swallowed(self, client, tmp_path):
        def failing(request): return httpx.Response(429, json={"error": {"type": "rate_limit_error"}})
        client.app.state.upstream = Upstream("https://api.anthropic.com",
                                             transport=httpx.MockTransport(failing))
        resp = post(client, TOOL_RESULT)
        assert resp.status_code == 429
        assert client.app.state.logstore.rows()[-1]["error"] == "rate_limit_error"


class TestCountTokens:
    def test_is_passed_through_without_routing(self, client, seen):
        client.post("/v1/messages/count_tokens",
                    json={"model": OPUS, "messages": TOOL_RESULT},
                    headers={"x-api-key": "sk-test"})
        assert sent(seen)["model"] == OPUS                  # untouched
        assert client.app.state.logstore.rows() == []       # not a routed request
