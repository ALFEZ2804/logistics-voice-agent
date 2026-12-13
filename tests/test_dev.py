import base64
import json
import logging
from uuid import uuid4

import httpx
import pytest
import structlog
from pydantic import SecretStr

from ops_agent import dev
from ops_agent.config import DocumentSettings
from ops_agent.logging import configure_logging
from ops_agent.sample_corpus import SAMPLE_TITLES
from ops_agent.web.server import app, get_document_settings


def demo_config(name: str) -> DocumentSettings:
    return DocumentSettings(
        _env_file=None,  # type: ignore[call-arg]
        livekit_agent_name=name,
        livekit_url="wss://test.invalid",
        livekit_api_key=SecretStr("key"),
        livekit_api_secret=SecretStr("x" * 40),
        supabase_url="https://test.invalid",
        supabase_secret_key=SecretStr("server"),
        supabase_publishable_key="public",
        document_ip_hmac_secret=SecretStr("test"),
        document_calls_enabled=True,
        document_uploads_enabled=False,
    )


async def test_demo_reservation_and_worker_match(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "ops-dev-1234567890abcdef"
    settings = demo_config(name)
    rows = [{"sample_key": key, "id": str(uuid4())} for key in SAMPLE_TITLES]
    writes: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/rest/v1/documents"
            assert request.url.params["status"] == "eq.ready"
            return httpx.Response(200, json=rows)
        assert request.method == "POST" and request.url.path == "/rest/v1/call_sessions"
        assert "resolution=merge" not in request.headers.get("prefer", "")
        writes.append(json.loads(request.content))
        return httpx.Response(201)

    monkeypatch.setitem(app.dependency_overrides, get_document_settings, lambda: settings)
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handle)) as db,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8011"
        ) as web,
    ):
        store = dev.DemoReservations(settings, db)
        monkeypatch.setattr(app.state, "demo_store", store, raising=False)
        config = (await web.get("/api/config")).json()
        assert config["sample_calls_enabled"] and not config["library_available"]
        assert not config["uploads_enabled"] and config["supabase_publishable_key"] is None
        assert (await web.get("/api/sample")).json()["sample_available"]
        assert (await web.delete(f"/api/documents/{uuid4()}")).status_code == 403
        assert (await web.post("/api/calls", json={"source": "library"})).status_code == 403
        response = await web.post("/api/calls", json={"source": "sample"})
        assert response.status_code == 201
        data = response.json()
        payload = json.loads(base64.urlsafe_b64decode(data["token"].split(".")[1] + "==="))
        (dispatch,) = payload["roomConfig"]["agents"]
        assert dispatch["agentName"] == name
        assert json.loads(dispatch["metadata"])["call_id"] == data["call_id"]
        assert payload["video"]["room"].startswith(f"web-docs-{name}-")
        (row,) = writes
        assert row["id"] == data["call_id"] and row["room_name"] == payload["video"]["room"]
        assert row["document_ids"] == [r["id"] for r in rows]
        store.remaining = 0
        assert (await web.post("/api/calls", json={"source": "sample"})).status_code == 429
        assert len(writes) == 1


async def test_loopback_rejects_hosted_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERCEL", raising=False)
    settings = demo_config("ops-documents")
    monkeypatch.setitem(app.dependency_overrides, get_document_settings, lambda: settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8010",
        headers={"Host": "localhost."},
    ) as web:
        assert not (await web.get("/api/config")).json()["sample_calls_enabled"]
        response = await web.post("/api/calls", json={"source": "sample"})
        assert response.json()["error"]["code"] == "call_unavailable"


def test_hosted_worker_override_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVEKIT_AGENT_NAME_OVERRIDE", "ops-documents")
    with pytest.raises(RuntimeError, match="hosting"):
        dev.configure(linked=False, trace=False)


def test_document_logger_hides_sdk_extras(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    http = logging.getLogger("httpx")
    http_level = http.level
    before = structlog.get_config()
    try:
        configure_logging(json_logs=True, documents=True)
        logging.getLogger("livekit.agents").warning(
            "paused", extra={"user_input": "PRIVATE_SAMPLE"}
        )
        captured = capsys.readouterr().err
        assert "paused" in captured and "PRIVATE_SAMPLE" not in captured
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        http.setLevel(http_level)
        structlog.configure(**before)
