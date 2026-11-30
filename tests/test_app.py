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
        {
            "busy": False,
            "message": "",
            "mfa": False,
            "activities": [],
            "events": [],
            "loaded": True,
            "progress": {},
            "results": [],
        },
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
    payload = {"ids": ["synthetic-id"]}
    server.sync(payload)
    server.sync(payload)
    assert len(calls) == 1
    assert not source.exists()
    assert list(server.read("history.json").values())[0]["garmin"] == "przesłano"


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


def test_http_rejects_invalid_json_type(http):
    response = requests.post(
        http + "/api/settings", headers={"X-Cadence-Key": server.KEY}, json=[], timeout=3
    )
    assert response.status_code == 400


def response(data):
    return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: data)


def connected_whoosh():
    client = server.Whoosh({})
    client.access_token = "synthetic-access-token"
    client.whoosh_id = "synthetic-account"
    return client


def test_all_pages_are_loaded(monkeypatch):
    calls = []

    def post(*args, **kwargs):
        page = kwargs["json"]["page"]
        calls.append(page)
        rows = [{"id": str(i)} for i in (range(10) if page == 1 else range(10, 18))]
        return response(
            {"data": {"results": rows, "currentPage": page, "totalPages": 2, "totalCount": 18}}
        )

    monkeypatch.setattr(server.requests, "post", post)
    assert len(connected_whoosh().get_activities()) == 18
    assert calls == [1, 2]


def test_missing_pagination_metadata_reads_until_empty(monkeypatch):
    pages = iter([[{"id": "a"}], [{"id": "b"}], []])
    monkeypatch.setattr(
        server.requests, "post", lambda *args, **kw: response({"data": {"results": next(pages)}})
    )
    assert [a["id"] for a in connected_whoosh().get_activities()] == ["a", "b"]


def test_repeated_page_cannot_report_complete_history(monkeypatch):
    monkeypatch.setattr(
        server.requests,
        "post",
        lambda *args, **kw: response({"data": {"results": [{"id": "same"}]}}),
    )
    with pytest.raises(RuntimeError, match="repeated"):
        connected_whoosh().get_activities()


def test_total_count_mismatch_rejected(monkeypatch):
    monkeypatch.setattr(
        server.requests,
        "post",
        lambda *args, **kw: response(
            {"data": {"results": [{"id": "a"}], "totalPages": 1, "totalCount": 2}}
        ),
    )
    with pytest.raises(RuntimeError, match="Incomplete"):
        connected_whoosh().get_activities()


def test_batch_continues_after_one_upload_fails(tmp_path, monkeypatch):
    source = tmp_path / "original.fit"

    def download(_):
        make_fit(source)
        return str(source)

    calls = []

    def upload(_):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("synthetic-sensitive-response")

    monkeypatch.setattr(
        server, "WHOOSH", SimpleNamespace(whoosh_id="synthetic-account", download_activity=download)
    )
    monkeypatch.setattr(
        server,
        "RAW",
        {
            "a": {"id": "a", "title": "First synthetic ride"},
            "b": {"id": "b", "title": "Second synthetic ride"},
        },
    )
    monkeypatch.setattr(server, "garmin", lambda _: SimpleNamespace(upload_activity=upload))
    server.sync({"ids": ["a", "b"]})
    assert [r["status"] for r in server.STATUS["results"]] == ["błąd", "przesłano"]
    assert "synthetic-sensitive-response" not in json.dumps(server.read("history.json"))
    assert server.STATUS["progress"] == {"current": 2, "total": 2}
    assert not source.exists()


def test_account_keys_are_scoped_and_no_longer_depend_on_removed_integration(monkeypatch):
    monkeypatch.setattr(server, "WHOOSH", SimpleNamespace(whoosh_id="synthetic-source"))
    monkeypatch.setattr(server, "config", lambda: {"GARMIN_USERNAME": "first@example.invalid"})
    first = server.history_key("ride")
    monkeypatch.setattr(server, "config", lambda: {"GARMIN_USERNAME": "second@example.invalid"})
    assert first != server.history_key("ride")


def test_invalid_selection_rejected_before_job_starts(http):
    response = requests.post(
        http + "/api/sync",
        headers={"X-Cadence-Key": server.KEY},
        json={"ids": ["unknown"]},
        timeout=3,
    )
    assert response.status_code == 400
    assert not server.STATUS["busy"]


def test_website_session_validated_before_storage(http, monkeypatch):
    previous = {"access_token": "synthetic-existing-session", "whoosh_id": "existing"}
    server.write("whoosh.json", previous)
    monkeypatch.setattr(server.requests, "post", lambda *a, **kw: SimpleNamespace(status_code=401))
    # Use a separate Session so the fake MyWhoosh POST does not intercept our local request.
    session = requests.Session()
    r = session.post(
        http + "/api/whoosh-session",
        headers={"X-Cadence-Key": server.KEY},
        json={"token": "synthetic-rejected-session-token-000000", "uuid": "synthetic-id"},
        timeout=3,
    )
    assert r.status_code == 400
    assert server.read("whoosh.json") == previous


def test_valid_website_session_saved_and_history_load_started(http, monkeypatch):
    calls = []
    monkeypatch.setattr(
        server.requests, "post", lambda *a, **kw: response({"data": {"results": []}})
    )
    monkeypatch.setattr(server, "job", lambda fn, *args: calls.append(fn) or True)
    session = requests.Session()
    r = session.post(
        http + "/api/whoosh-session",
        headers={"X-Cadence-Key": server.KEY},
        json={"token": "synthetic-accepted-session-token-000000", "uuid": "synthetic-id"},
        timeout=3,
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert server.read("whoosh.json")["whoosh_id"] == "synthetic-id"
    assert calls == [server.load_activities]


def test_error_payload_cannot_replace_website_session(monkeypatch):
    monkeypatch.setattr(
        server.requests, "post", lambda *a, **kw: response({"error": True, "data": {"results": []}})
    )
    with pytest.raises(PermissionError):
        server.validate_whoosh_session("synthetic-accepted-session-token-000000", "synthetic-id")
    assert not server.DATA.exists()


def test_website_session_with_unexpected_schema_is_rejected(monkeypatch):
    monkeypatch.setattr(
        server.requests, "post", lambda *a, **kw: response({"data": {"html": "synthetic"}})
    )
    with pytest.raises(ValueError):
        server.validate_whoosh_session("synthetic-accepted-session-token-000000", "synthetic-id")
