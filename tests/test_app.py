"""Offline regression tests: no personal account data or network integrations."""

import json
import threading
from types import SimpleNamespace

import pytest
import requests
from fit_tool.fit_file import FitFile
from fit_tool.fit_file_builder import FitFileBuilder
from fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_tool.profile.messages.file_id_message import FileIdMessage
from fit_tool.profile.messages.record_message import RecordMessage

import server


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATA", tmp_path / "accounts")
    monkeypatch.setattr(
        server,
        "STATUS",
        {"busy": False, "message": "", "mfa": False, "activities": [], "events": []},
    )
    monkeypatch.setattr(server, "config", lambda: {})


def test_private_json_permissions_and_roundtrip():
    server.write("settings.json", {"value": "synthetic"})
    assert server.read("settings.json") == {"value": "synthetic"}
    assert (server.DATA / "settings.json").stat().st_mode & 0o777 == 0o600
    assert server.DATA.stat().st_mode & 0o777 == 0o700


def test_errors_do_not_echo_remote_secrets():
    assert "synthetic-sensitive-response" not in server.errtext(
        RuntimeError("synthetic-sensitive-response")
    )
    assert "MyWhoosh" in server.errtext(RuntimeError("already logged in"))


def test_public_settings_never_return_passwords(monkeypatch):
    monkeypatch.setattr(
        server,
        "config",
        lambda: {
            "GARMIN_USERNAME": "example",
            "GARMIN_PASSWORD": "synthetic-private-password",
            "STRAVA_CLIENT_SECRET": "synthetic-private-secret",
        },
    )
    result = json.dumps(server.settings_public())
    assert "synthetic-private-password" not in result
    assert "synthetic-private-secret" not in result


def make_fit(path):
    builder = FitFileBuilder(auto_define=True)
    file_id = FileIdMessage()
    file_id.type = 4
    file_id.manufacturer = 331
    file_id.product = 0
    file_id.serial_number = 12345
    file_id.time_created = 1700000000000
    builder.add(file_id)
    for index, manufacturer in [(0, 331), (1, 32)]:
        device = DeviceInfoMessage()
        device.device_index = index
        device.manufacturer = manufacturer
        device.product = 10
        builder.add(device)
    for i in range(3):
        record = RecordMessage()
        record.timestamp = 1700000000000 + i * 1000
        record.power = 150 + i * 10
        record.heart_rate = 125 + i
        record.cadence = 80 + i
        record.distance = i * 7.5
        record.speed = 7.5
        builder.add(record)
    builder.build().to_file(str(path))


def test_fit_preserves_samples_and_external_sensor(tmp_path):
    original, modified = tmp_path / "in.fit", tmp_path / "out.fit"
    make_fit(original)
    server.modify_fit(original, modified)
    a = [r.message for r in FitFile.from_file(str(original)).records]
    b = [r.message for r in FitFile.from_file(str(modified)).records]
    assert [m.to_row() for m in a if isinstance(m, RecordMessage)] == [
        m.to_row() for m in b if isinstance(m, RecordMessage)
    ]
    assert next(m for m in b if isinstance(m, FileIdMessage)).manufacturer == 1
    assert (
        next(m for m in b if isinstance(m, DeviceInfoMessage) and m.device_index == 1).manufacturer
        == 32
    )


def test_sync_does_not_repeat_confirmed_upload(tmp_path, monkeypatch):
    source = tmp_path / "original.fit"
    calls = []

    def download(_):
        make_fit(source)
        return str(source)

    monkeypatch.setattr(
        server, "WHOOSH", SimpleNamespace(whoosh_id="synthetic-account", download_activity=download)
    )
    monkeypatch.setattr(
        server, "RAW", {"synthetic-id": {"id": "synthetic-id", "title": "Synthetic ride"}}
    )
    monkeypatch.setattr(
        server, "garmin", lambda _: SimpleNamespace(upload_activity=lambda path: calls.append(path))
    )
    payload = {"ids": ["synthetic-id"], "garmin": True, "strava": False}
    server.sync(payload)
    server.sync(payload)
    assert len(calls) == 1
    assert not source.exists()
    assert list(server.read("history.json").values())[0]["garmin"] == "przesłano"


def test_partial_success_survives_strava_failure(tmp_path, monkeypatch):
    source = tmp_path / "original.fit"

    def download(_):
        make_fit(source)
        return str(source)

    monkeypatch.setattr(
        server, "WHOOSH", SimpleNamespace(whoosh_id="synthetic-account", download_activity=download)
    )
    monkeypatch.setattr(
        server, "RAW", {"synthetic-id": {"id": "synthetic-id", "title": "Synthetic ride"}}
    )
    monkeypatch.setattr(server, "garmin", lambda _: SimpleNamespace(upload_activity=lambda _: None))
    server.write("strava.json", {"access_token": "synthetic-local-token"})

    def fail(*_):
        raise RuntimeError("synthetic remote failure")

    monkeypatch.setattr(server, "upload_strava", fail)
    with pytest.raises(RuntimeError):
        server.sync({"ids": ["synthetic-id"], "garmin": True, "strava": True})
    assert list(server.read("history.json").values())[0]["garmin"] == "przesłano"
    assert not source.exists()


@pytest.fixture
def http(monkeypatch):
    service = server.http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = service.server_address[1]
    monkeypatch.setattr(server, "PORT", port)
    monkeypatch.setattr(server, "URL", f"http://127.0.0.1:{port}")
    worker = threading.Thread(target=service.serve_forever, daemon=True)
    worker.start()
    yield f"http://127.0.0.1:{port}"
    service.shutdown()
    service.server_close()
    worker.join(timeout=2)


def test_http_rejects_host_and_missing_key(http):
    assert (
        requests.get(http + "/health", headers={"Host": "attacker.example"}, timeout=3).status_code
        == 403
    )
    assert requests.get(http + "/api/status", timeout=3).status_code == 403
    assert requests.get(http + "/health", timeout=3).status_code == 200


def test_http_rejects_cross_origin_mutations(http):
    response = requests.post(
        http + "/api/settings",
        headers={"X-Cadence-Key": server.KEY, "Origin": "https://attacker.example"},
        json={},
        timeout=3,
    )
    assert response.status_code == 403
    assert not server.DATA.exists()


def test_oauth_missing_or_expired_state_rejected(http):
    assert requests.get(http + "/oauth/strava?state=invalid", timeout=3).status_code == 403
    server.write("oauth.json", {"state": "synthetic-state", "expires_at": 1})
    assert requests.get(http + "/oauth/strava?state=synthetic-state", timeout=3).status_code == 403


def test_http_rejects_invalid_json_type(http):
    response = requests.post(
        http + "/api/settings", headers={"X-Cadence-Key": server.KEY}, json=[], timeout=3
    )
    assert response.status_code == 400


def test_refresh_preserves_strava_athlete_identity(monkeypatch):
    server.write(
        "strava.json",
        {
            "access_token": "synthetic-old",
            "refresh_token": "synthetic-refresh",
            "expires_at": 1,
            "athlete": {"id": 123},
        },
    )
    monkeypatch.setattr(
        server.requests,
        "post",
        lambda *a, **kw: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"access_token": "synthetic-new", "expires_at": 9999999999},
        ),
    )
    assert server.strava_token() == "synthetic-new"
    assert server.read("strava.json")["athlete"]["id"] == 123


def test_oauth_callback_consumes_state_once(http, monkeypatch):
    server.write("oauth.json", {"state": "synthetic-state", "expires_at": 9999999999})
    monkeypatch.setattr(
        server,
        "config",
        lambda: {"STRAVA_CLIENT_ID": "example", "STRAVA_CLIENT_SECRET": "synthetic-client-secret"},
    )
    monkeypatch.setattr(
        server.requests,
        "post",
        lambda *a, **kw: SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"access_token": "synthetic-token"}
        ),
    )
    url = http + "/oauth/strava?state=synthetic-state&code=synthetic-code&scope=activity:write"
    assert requests.get(url, timeout=3, allow_redirects=False).status_code == 303
    assert requests.get(url, timeout=3, allow_redirects=False).status_code == 403
