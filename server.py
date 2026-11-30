#!/usr/bin/env python3
"""Cadence Sync: loopback-only local activity synchronizer."""

import hashlib
import http.server
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import requests
from dotenv import dotenv_values
from fit_tool.fit_file import FitFile
from fit_tool.fit_file_builder import FitFileBuilder
from fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_tool.profile.messages.file_id_message import FileIdMessage
from garminconnect import Garmin

from mywhoosh_base import MyWhooshService

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
DATA = Path(
    os.environ.get("CADENCE_DATA", str(Path.home() / "Library/Application Support/CadenceSync"))
)
os.umask(0o077)
PORT = int(os.environ.get("CADENCE_PORT", "18765"))
URL = f"http://127.0.0.1:{PORT}"
KEY = secrets.token_urlsafe(32)
LOCK = threading.Lock()
MFA = threading.Event()
MFA_CODE = ""
STATUS = {
    "busy": False,
    "loaded": False,
    "progress": {"current": 0, "total": 0},
    "results": [],
    "message": "Gotowe. Pobierz listę jazd, aby rozpocząć.",
    "mfa": False,
    "activities": [],
    "events": [],
}


def read(name, default=None):
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return default if default is not None else {}


def write(name, value):
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = DATA / name
    t = p.with_suffix(".tmp")
    t.write_text(json.dumps(value, ensure_ascii=False))
    t.chmod(0o600)
    t.replace(p)


def event(message):
    with LOCK:
        STATUS["message"] = message
        STATUS["events"] = (
            STATUS["events"] + [{"time": time.strftime("%H:%M:%S"), "message": message}]
        )[-50:]


def config():
    old = dotenv_values(ROOT / ".env")
    return {**{k: v for k, v in old.items() if v}, **read("settings.json")}


def settings_public():
    c = config()
    return {
        "garmin_email": c.get("GARMIN_USERNAME", ""),
        "garmin_ready": bool(
            c.get("GARMIN_USERNAME") and (c.get("GARMIN_PASSWORD") or (DATA / "garmin").exists())
        ),
        "whoosh_session": bool(read("whoosh.json").get("access_token")),
    }


def errtext(e):
    s = str(e)
    if "already logged in" in s.lower():
        return "MyWhoosh ma aktywną sesję gry. Zapisz jazdę, wyloguj się z gry i zamknij MyWhoosh. Po kilku minutach kliknij ponownie „Pobierz jazdy”."
    if "429" in s:
        return "Serwis ograniczył liczbę prób. Odczekaj kilka minut i spróbuj ponownie."
    if "401" in s or "403" in s:
        return "Serwis odrzucił logowanie. Sprawdź dane konta lub połącz konto ponownie."
    # Do not expose tokens, URLs, credentials or API response bodies.
    return f"Operacja nie powiodła się ({type(e).__name__}). Sprawdź połączenie i dane konta. " + (
        "Brak wymaganych danych konta." if isinstance(e, ValueError) else ""
    )


class Whoosh(MyWhooshService):
    def __init__(self, c):
        super().__init__(c.get("MYWHOOSH_EMAIL", ""), c.get("MYWHOOSH_PASSWORD", ""))
        cache = read("whoosh.json")
        self.device_id = cache.get("device_id") or str(__import__("uuid").uuid4())
        self.access_token = cache.get("access_token")
        self.whoosh_id = cache.get("whoosh_id")

    def authenticate(self):
        if self.access_token and self.whoosh_id:
            return
        if not self.email or not self.password:
            raise ValueError("credentials")
        event("Łączenie z MyWhoosh…")
        super().authenticate()
        write(
            "whoosh.json",
            {
                "device_id": self.device_id,
                "access_token": self.access_token,
                "whoosh_id": self.whoosh_id,
            },
        )

    def get_activities(self):
        """Read every page. Never label a partial/repeated page as a full history."""
        self.authenticate()
        activities, seen = [], set()
        for page in range(1, 10001):
            response = requests.post(
                "https://service14.mywhoosh.com/v2/rider/profile/activities",
                headers={"Authorization": "Bearer " + self.access_token},
                json={"page": page, "sortDate": "DESC"},
                timeout=30,
            )
            if response.status_code in (401, 403):
                write("whoosh.json", {})
                self.access_token = None
                raise PermissionError("401")
            response.raise_for_status()
            body = response.json()
            if isinstance(body, dict) and body.get("error"):
                raise RuntimeError("MyWhoosh activity response error")
            data = body.get("data", body) if isinstance(body, dict) else body
            total_pages = data.get("totalPages") if isinstance(data, dict) else None
            items = (
                data.get("results", data.get("activities", [])) if isinstance(data, dict) else data
            )
            if not isinstance(items, list):
                raise RuntimeError("Invalid activity response")
            if not items:
                if total_pages is not None and page < int(total_pages):
                    raise RuntimeError("Incomplete activity history")
                return activities
            new_count = 0
            for activity in items:
                if not isinstance(activity, dict):
                    raise RuntimeError("Invalid activity")
                ident = activity_id(activity)
                if not ident:
                    raise RuntimeError("Activity has no identifier")
                if ident not in seen:
                    activities.append(activity)
                    seen.add(ident)
                    new_count += 1
            event(f"Pobieranie historii MyWhoosh: {len(activities)} treningów (strona {page}).")
            if total_pages is not None and page >= int(total_pages):
                expected = data.get("totalCount")
                if expected is not None and len(activities) != int(expected):
                    raise RuntimeError("Incomplete activity history")
                return activities
            if not new_count:
                raise RuntimeError("MyWhoosh repeated a page; history may be incomplete")
        raise RuntimeError("Too many activity pages; history may be incomplete")


def validate_whoosh_session(token, uuid):
    """Verify a website token with MyWhoosh before replacing an existing session."""
    if (
        not isinstance(token, str)
        or not 30 < len(token) <= 16384
        or not isinstance(uuid, str)
        or not 0 < len(uuid) <= 512
    ):
        raise ValueError("Invalid session")
    response = requests.post(
        "https://service14.mywhoosh.com/v2/rider/profile/activities",
        headers={"Authorization": "Bearer " + token},
        json={"page": 1, "sortDate": "DESC"},
        timeout=30,
    )
    if response.status_code in (401, 403):
        raise PermissionError("401")
    response.raise_for_status()
    body = response.json()
    if isinstance(body, dict) and body.get("error"):
        raise PermissionError("401")
    data = body.get("data", body) if isinstance(body, dict) else body
    rows = data.get("results", data.get("activities")) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError("Invalid session response")


def prompt_mfa():
    global MFA_CODE
    MFA_CODE = ""
    MFA.clear()
    with LOCK:
        STATUS["mfa"] = True
    event("Garmin wymaga kodu weryfikacyjnego. Wpisz go w panelu (5 minut na odpowiedź).")
    if not MFA.wait(300):
        raise TimeoutError("MFA timeout")
    with LOCK:
        STATUS["mfa"] = False
    return MFA_CODE


def garmin(c):
    event("Łączenie z Garmin Connect…")
    g = Garmin(c.get("GARMIN_USERNAME"), c.get("GARMIN_PASSWORD"), prompt_mfa=prompt_mfa)
    token_dir = DATA / "garmin"
    token_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        g.login(str(token_dir))
    except Exception:
        if not c.get("GARMIN_USERNAME") or not c.get("GARMIN_PASSWORD"):
            raise ValueError("credentials")
        g.login()
    g.garth.dump(str(token_dir))
    return g


def normalize(a):
    ident = str(a.get("id") or a.get("_id") or a.get("activityFileId") or "")
    return {
        "id": ident,
        "name": a.get("name") or a.get("title") or "Jazda MyWhoosh",
        "duration": a.get("rideDuration"),
        "date": a.get("date")
        or a.get("startTime")
        or a.get("timestamp")
        or a.get("createdAt")
        or "",
        "distance": a.get("distance"),
        "power": a.get("watt"),
        "raw": a,
    }


def modify_fit(source, dest):
    f = FitFile.from_file(str(source))
    b = FitFileBuilder(auto_define=True)
    for record in f.records:
        m = record.message
        if getattr(m, "is_definition", False):
            continue
        if isinstance(m, FileIdMessage):
            m.manufacturer = 1
            m.product = 4024
        elif isinstance(m, DeviceInfoMessage) and m.device_index == 0:
            m.manufacturer = 1
            m.product = 4024
        b.add(m)
    b.build().to_file(str(dest))
    # Verify the output parses and preserve sensor records and the measured samples.
    out = FitFile.from_file(str(dest))
    before = [r.message.to_row() for r in f.records if getattr(r.message, "global_id", None) == 20]
    after = [r.message.to_row() for r in out.records if getattr(r.message, "global_id", None) == 20]
    if before != after:
        raise RuntimeError("FIT record mismatch")


WHOOSH = None
RAW = {}


SUCCESS = {"przesłano", "już istnieje"}


def activity_id(activity):
    return str(activity.get("id") or activity.get("_id") or activity.get("activityFileId") or "")


def history_key(ident):
    account = str(WHOOSH.whoosh_id) if WHOOSH else str(read("whoosh.json").get("whoosh_id", ""))
    identity = [account, config().get("GARMIN_USERNAME", "").strip().lower(), ident]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def load_activities():
    global WHOOSH, RAW
    with LOCK:
        STATUS["loaded"] = False
    WHOOSH = Whoosh(config())
    items = WHOOSH.get_activities()
    records = [normalize(a) for a in items]
    RAW = {a["id"]: a["raw"] for a in records}
    with LOCK:
        STATUS["activities"] = [{k: v for k, v in a.items() if k != "raw"} for a in records]
        STATUS["loaded"] = True
    event(f"Pobrano całą historię: {len(records)} treningów. Zaznacz treningi do Garmin Connect.")


def sync(payload):
    if WHOOSH is None or not STATUS.get("loaded"):
        raise ValueError("Najpierw pobierz historię treningów.")
    ids = payload.get("ids", [])
    if (
        not isinstance(ids, list)
        or not ids
        or any(not isinstance(i, str) or i not in RAW for i in ids)
    ):
        raise ValueError("Zaznacz poprawne treningi z listy.")
    ids = list(dict.fromkeys(ids))
    ledger = read("history.json")
    pending = [
        ident for ident in ids if ledger.get(history_key(ident), {}).get("garmin") not in SUCCESS
    ]
    with LOCK:
        STATUS["progress"] = {"current": 0, "total": len(ids)}
        STATUS["results"] = []
    client = garmin(config()) if pending else None
    for index, ident in enumerate(ids, 1):
        activity = RAW[ident]
        key = history_key(ident)
        entry = ledger.setdefault(
            key,
            {
                "activity_id": ident,
                "name": normalize(activity)["name"],
                "date": str(normalize(activity)["date"]),
            },
        )
        original = None
        event(f"Synchronizacja {index}/{len(ids)}: {entry['name']}")
        try:
            if entry.get("garmin") not in SUCCESS:
                original = WHOOSH.download_activity(activity)
                with tempfile.TemporaryDirectory() as temp:
                    fixed = Path(temp) / "garmin.fit"
                    modify_fit(original, fixed)
                    try:
                        client.upload_activity(str(fixed))
                        entry["garmin"] = "przesłano"
                    except Exception as exc:
                        if getattr(
                            getattr(exc, "response", None), "status_code", None
                        ) == 409 or "409" in str(exc):
                            entry["garmin"] = "już istnieje"
                        else:
                            raise
                entry.pop("error", None)
        except Exception as exc:
            entry["garmin"] = "błąd"
            entry["error"] = errtext(exc)
        finally:
            if original:
                Path(original).unlink(missing_ok=True)
            write("history.json", ledger)
            with LOCK:
                STATUS["progress"]["current"] = index
                STATUS["results"].append(
                    {
                        "id": ident,
                        "name": entry["name"],
                        "status": entry["garmin"],
                        "error": entry.get("error", ""),
                    }
                )
    failures = sum(r["status"] == "błąd" for r in STATUS["results"])
    event(
        f"Zakończono: {len(ids) - failures}/{len(ids)} treningów w Garmin Connect."
        + (f" Niepowodzenia: {failures}. Możesz ponowić tylko te treningi." if failures else "")
    )


def job(fn, *args):
    with LOCK:
        if STATUS["busy"]:
            return False
        STATUS["busy"] = True

    def run():
        try:
            fn(*args)
        except Exception as e:
            event(errtext(e))
        finally:
            with LOCK:
                STATUS["busy"] = False
                STATUS["mfa"] = False

    threading.Thread(target=run, daemon=True).start()
    return True


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj, status=200, ctype="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.valid_host():
            return self.reply({"error": "host"}, 403)
        u = urllib.parse.urlparse(self.path)
        if u.path == "/health":
            return self.reply({"app": "cadence-sync", "version": "0.3.1"})
        if u.path == "/":
            page = (ROOT / "index.html").read_text().replace("__KEY__", KEY)
            return self.reply(page.encode(), ctype="text/html")
        if u.path.startswith("/api/"):
            if self.headers.get("X-Cadence-Key") != KEY:
                return self.reply({"error": "auth"}, 403)
            if u.path == "/api/status":
                with LOCK:
                    out = json.loads(json.dumps(STATUS))
                ledger = read("history.json")
                for activity in out["activities"]:
                    saved = ledger.get(history_key(activity["id"]), {})
                    activity["garmin"] = saved.get("garmin", "")
                    activity["error"] = saved.get("error", "")
                out["settings"] = settings_public()
                out["history"] = list(read("history.json").values())[::-1]
                return self.reply(out)
        return self.reply({"error": "not found"}, 404)

    def do_POST(self):
        global MFA_CODE, WHOOSH
        if (
            not self.valid_host()
            or self.headers.get("X-Cadence-Key") != KEY
            or self.headers.get("Origin") not in (None, URL)
        ):
            return self.reply({"error": "auth"}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 32768:
                raise ValueError("size")
            p = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(p, dict):
                raise ValueError("payload")
            if STATUS["busy"] and self.path != "/api/mfa":
                return self.reply({"error": "Poczekaj na zakończenie operacji."}, 409)
            if self.path == "/api/whoosh-session":
                token = p.get("token", "")
                uuid = p.get("uuid", "")
                validate_whoosh_session(token, uuid)
                write(
                    "whoosh.json",
                    {
                        "access_token": token,
                        "whoosh_id": uuid,
                        "device_id": str(__import__("uuid").uuid4()),
                    },
                )
                WHOOSH = None
                event("MyWhoosh połączony. Pobieram historię treningów…")
                job(load_activities)
                return self.reply({"ok": True})
            if self.path == "/api/whoosh-login":
                import subprocess

                subprocess.Popen(
                    [str(ROOT / "MyWhooshLogin"), URL, KEY],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return self.reply({"ok": True})
            if self.path == "/api/mfa":
                MFA_CODE = str(p.get("code", "")).strip()
                MFA.set()
                return self.reply({"ok": True})
            if self.path == "/api/settings":
                if STATUS["busy"]:
                    return self.reply({"error": "Poczekaj na zakończenie operacji."}, 409)
                c = read("settings.json")
                old = config()
                for k in [
                    "MYWHOOSH_EMAIL",
                    "MYWHOOSH_PASSWORD",
                    "GARMIN_USERNAME",
                    "GARMIN_PASSWORD",
                ]:
                    if p.get(k):
                        c[k] = str(p[k]).strip() if "PASSWORD" not in k else str(p[k])
                if any(
                    c.get(k, old.get(k)) != old.get(k)
                    for k in ["MYWHOOSH_EMAIL", "MYWHOOSH_PASSWORD"]
                ):
                    write("whoosh.json", {})
                if any(
                    c.get(k, old.get(k)) != old.get(k)
                    for k in ["GARMIN_USERNAME", "GARMIN_PASSWORD"]
                ):
                    import shutil

                    shutil.rmtree(DATA / "garmin", ignore_errors=True)
                write("settings.json", c)
                WHOOSH = None
                return self.reply({"ok": True})
            if self.path == "/api/load":
                return self.reply({"ok": job(load_activities)})
            if self.path == "/api/sync":
                ids = p.get("ids", [])
                if (
                    not isinstance(ids, list)
                    or not ids
                    or not STATUS.get("loaded")
                    or any(not isinstance(i, str) or i not in RAW for i in ids)
                ):
                    return self.reply({"error": "Zaznacz treningi z pobranej listy."}, 400)
                return self.reply({"ok": job(sync, p)})
            return self.reply({"error": "not found"}, 404)
        except Exception as e:
            return self.reply({"error": errtext(e)}, 400)


def main():
    import logging

    logging.disable(logging.CRITICAL)  # Third-party libraries may log auth response contents.
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(0)
    if read("whoosh.json").get("access_token"):
        job(load_activities)
    server.serve_forever()


if __name__ == "__main__":
    main()
