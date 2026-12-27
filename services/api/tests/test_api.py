import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from callsight.api import app  # noqa: E402

client = TestClient(app)


def test_health():
    assert client.get("/health").json()["status"] == "ok"


def test_analyze_returns_report_with_evidence():
    body = {
        "call_id": "c1",
        "transcript": "[00:00] Alex: Hi\n[00:10] Priya: The price is too expensive.",
    }
    data = client.post("/v1/analyze", json=body).json()
    assert data["call_id"] == "c1"
    assert any(i["kind"] == "pricing_objection" for i in data["insights"])


def test_analyze_rejects_unparseable_transcript():
    assert client.post("/v1/analyze", json={"transcript": "no timestamps here"}).status_code == 422


def test_read_endpoints_need_a_key_and_a_database(monkeypatch):
    monkeypatch.delenv("CALLSIGHT_DATABASE_URL", raising=False)
    assert client.get("/v1/calls").status_code == 401
    assert client.get("/v1/calls", headers={"authorization": "Bearer cs_x"}).status_code == 503


def test_oversized_bodies_are_rejected_while_streaming(monkeypatch):
    from callsight import api

    monkeypatch.setattr(api, "MAX_BODY_BYTES", 100)
    monkeypatch.setattr(api, "MAX_UPLOAD_BYTES", 1000)
    big = "[00:00] A: " + "x" * 200
    # Declared size over the limit: rejected before reading.
    assert client.post("/v1/analyze", json={"transcript": big}).status_code == 413
    # No Content-Length (chunked): rejected once the streamed bytes pass the limit.
    def chunks():
        yield b'{"transcript": "'
        yield b"x" * 200
        yield b'"}'
    res = client.post("/v1/analyze", content=chunks(), headers={"content-type": "application/json"})
    assert res.status_code == 413
    # Uploads get their own, larger limit; a small JSON body is fine.
    assert client.post("/v1/analyze", json={"transcript": "[00:00] A: hi"}).status_code == 200
    def upload_chunks():
        yield b"--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"c.wav\"\r\n\r\n"
        yield b"x" * 2000
        yield b"\r\n--b--\r\n"
    from callsight.auth import Principal

    monkeypatch.setitem(api.app.dependency_overrides, api.require_key, lambda: Principal(None, "test"))
    res = client.post("/v1/calls/upload", content=upload_chunks(),
                      headers={"content-type": "multipart/form-data; boundary=b", "authorization": "Bearer cs_x"})
    assert res.status_code == 413


def test_uploads_are_authenticated_before_the_body_is_read(monkeypatch):
    monkeypatch.delenv("CALLSIGHT_DATABASE_URL", raising=False)
    read = []

    def body():
        read.append(1)
        yield b"x" * 10

    res = client.post("/v1/calls/upload", content=body(), headers={"content-type": "multipart/form-data; boundary=b"})
    assert res.status_code == 401 and read == []  # rejected without consuming the upload


def test_ui_serves_built_react_assets():
    import re

    res = client.get("/")
    assert res.status_code == 200
    assert '<div id="root"></div>' in res.text
    assets = re.findall(r'/(assets/[^"\']+)', res.text)
    assert assets, "built index.html should reference JS/CSS assets"
    for asset in assets:
        asset_res = client.get(f"/{asset}")
        assert asset_res.status_code == 200


def test_public_landing_preview_image_is_explicitly_allowlisted():
    response = client.get("/images/replaycue-call.png")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get("/images/anything-else.png").status_code == 404
    assert client.get("/images/../v1/calls").status_code == 401


@pytest.mark.parametrize("name", ["library", "review", "inbox"])
def test_public_landing_demo_images_are_packaged_and_allowlisted(name):
    from pathlib import Path

    from callsight import api

    filename = f"replaycue-demo-{name}.jpg"
    response = client.get(f"/images/{filename}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.content.startswith(b"\xff\xd8\xff")
    assert response.content == (Path(api.__file__).parent / "static" / "images" / filename).read_bytes()
    assert client.get("/images/replaycue-demo-unknown.jpg").status_code == 404
    assert client.get("/images/../v1/calls").status_code == 401


def test_cors_origins_setting():
    from callsight.config import Settings

    cfg = Settings.from_env({"CALLSIGHT_CORS_ORIGINS": "http://localhost:5173, https://app.example.com"})
    assert cfg.cors_origins == ("http://localhost:5173", "https://app.example.com")


def test_search_uses_api_ollama_embed_hook(monkeypatch, fake_principal):
    from callsight import api

    monkeypatch.setenv("CALLSIGHT_EMBED_MODEL", "fake-embed")

    def fail_embed(*_args, **_kwargs):
        raise OSError("embed server down")

    monkeypatch.setattr(api, "ollama_embed", fail_embed)
    res = client.get("/v1/search?q=budget")
    assert res.status_code == 502
