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
PORT = int(os.environ.get("CADENCE_PORT", "18764"))
URL = f"http://127.0.0.1:{PORT}"
KEY = secrets.token_urlsafe(32)
LOCK = threading.Lock()
MFA = threading.Event()
MFA_CODE = ""
STATUS = {
    "busy": False,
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
        "mywhoosh_email": c.get("MYWHOOSH_EMAIL", ""),
        "garmin_email": c.get("GARMIN_USERNAME", ""),
        "credentials": all(
            c.get(k)
            for k in ["MYWHOOSH_EMAIL", "MYWHOOSH_PASSWORD", "GARMIN_USERNAME", "GARMIN_PASSWORD"]
        ),
        "strava": bool(read("strava.json").get("access_token")),
        "whoosh_session": bool(read("whoosh.json").get("access_token")),
        "strava_client_id": c.get("STRAVA_CLIENT_ID", ""),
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

    def get_activities(self, limit=30):
        self.authenticate()
        r = requests.post(
            "https://service14.mywhoosh.com/v2/rider/profile/activities",
            headers={
                "Authorization": "Bearer " + self.access_token,
                "Content-Type": "application/json",
            },
            json={"page": 1, "limit": limit, "sortDate": "DESC"},
            timeout=30,
        )
        if r.status_code in (401, 403):
            write("whoosh.json", {})
            self.access_token = None
            raise PermissionError("401")
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict):
            data = data.get("data", data)
        if isinstance(data, dict):
            data = data.get("results", data.get("activities", []))
        if not isinstance(data, list):
            raise RuntimeError("Invalid activity response")
        return data[:limit]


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


def load_activities():
    global WHOOSH, RAW
    c = config()
    WHOOSH = Whoosh(c)
    items = WHOOSH.get_activities(30)
    records = [normalize(a) for a in items]
    RAW = {a["id"]: a["raw"] for a in records if a["id"]}
    with LOCK:
        STATUS["activities"] = [{k: v for k, v in a.items() if k != "raw"} for a in records]
    event(f"Pobrano {len(records)} jazd. Zaznacz jazdy do przesłania.")


def strava_token():
    s = read("strava.json")
    c = config()
    if not s.get("access_token"):
        raise ValueError("Strava not connected")
    if s.get("expires_at", 0) < time.time() + 120:
        r = requests.post(
            "https://www.strava.com/oauth/token",
            data={
                "client_id": c.get("STRAVA_CLIENT_ID"),
                "client_secret": c.get("STRAVA_CLIENT_SECRET"),
                "grant_type": "refresh_token",
                "refresh_token": s["refresh_token"],
            },
            timeout=30,
        )
        r.raise_for_status()
        s.update(r.json())
        write("strava.json", s)
    return s["access_token"]


def upload_strava(file, external_id, entry):
    token = strava_token()
    headers = {"Authorization": "Bearer " + token}
    if entry.get("strava_upload"):
        uid = entry["strava_upload"]
    else:
        with open(file, "rb") as f:
            r = requests.post(
                "https://www.strava.com/api/v3/uploads",
                headers=headers,
                files={"file": ("mywhoosh.fit", f, "application/octet-stream")},
                data={"data_type": "fit", "external_id": external_id, "trainer": "true"},
                timeout=90,
            )
        r.raise_for_status()
        data = r.json()
        uid = data["id"]
        entry["strava_upload"] = uid
    for _ in range(12):
        r = requests.get(
            f"https://www.strava.com/api/v3/uploads/{uid}", headers=headers, timeout=30
        )
        r.raise_for_status()
        data = r.json()
        if data.get("activity_id"):
            return "przesłano"
        if data.get("error"):
            if "duplicate" in data["error"].lower():
                return "już istnieje"
            raise RuntimeError("Strava rejected file")
        time.sleep(2)
    return "przetwarzanie"


def sync(payload):
    if WHOOSH is None:
        raise ValueError("reload activities")
    ids = payload.get("ids", [])
    to_g = bool(payload.get("garmin"))
    to_s = bool(payload.get("strava"))
    if not ids or not (to_g or to_s):
        raise ValueError("selection")
    c = config()
    ledger = read("history.json")
    g = None
    if to_s and not read("strava.json").get("access_token"):
        raise ValueError("Strava not connected")
    if to_g:
        g = garmin(c)
    for ident in ids:
        a = RAW.get(ident)
        if not a:
            raise ValueError("reload activities")
        key = hashlib.sha256(
            (
                str(WHOOSH.whoosh_id)
                + c.get("GARMIN_USERNAME", "")
                + str(read("strava.json").get("athlete", {}).get("id", ""))
                + ident
            ).encode()
        ).hexdigest()
        entry = ledger.setdefault(
            key, {"name": normalize(a)["name"], "date": str(normalize(a)["date"])}
        )
        event("Synchronizacja: " + entry["name"])
        # Do not download an activity already confirmed in all selected destinations.
        if (not to_g or entry.get("garmin") in ("przesłano", "już istnieje")) and (
            not to_s or entry.get("strava") in ("przesłano", "już istnieje")
        ):
            event("Pominięto wcześniej przesłaną jazdę: " + entry["name"])
            continue
        original = None
        try:
            original = WHOOSH.download_activity(a)
            with tempfile.TemporaryDirectory() as tmp:
                fixed = Path(tmp) / "garmin.fit"
                modify_fit(original, fixed)
                if to_g and entry.get("garmin") not in ("przesłano", "już istnieje"):
                    try:
                        g.upload_activity(str(fixed))
                        entry["garmin"] = "przesłano"
                    except Exception as e:
                        if getattr(
                            getattr(e, "response", None), "status_code", None
                        ) == 409 or "409" in str(e):
                            entry["garmin"] = "już istnieje"
                        else:
                            raise
                    write("history.json", ledger)
                    event("Garmin: " + entry["garmin"])
                if to_s and entry.get("strava") not in ("przesłano", "już istnieje"):
                    try:
                        entry["strava"] = upload_strava(original, "mywhoosh-" + ident, entry)
                    finally:
                        write("history.json", ledger)
                    event("Strava: " + entry["strava"])
        finally:
            if original:
                Path(original).unlink(missing_ok=True)
    event(
        "Zakończono. Status każdego serwisu znajdziesz w historii. Zsynchronizuj zegarek z Garmin Connect, aby sprawdzić wskaźniki treningowe."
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
            return self.reply({"app": "cadence-sync", "version": "0.2.0"})
        if u.path == "/":
            page = (ROOT / "index.html").read_text().replace("__KEY__", KEY)
            return self.reply(page.encode(), ctype="text/html")
        if u.path == "/oauth/strava":
            q = urllib.parse.parse_qs(u.query)
            c = config()
            saved = read("oauth.json")
            state = q.get("state", [""])[0]
            if (
                not state
                or not saved.get("state")
                or saved.get("expires_at", 0) < time.time()
                or not secrets.compare_digest(state, saved["state"])
            ):
                return self.reply({"error": "Invalid state"}, 403)
            write("oauth.json", {})
            try:
                if not q.get("code") or "activity:write" not in q.get("scope", [""])[0]:
                    raise ValueError("scope")
                r = requests.post(
                    "https://www.strava.com/oauth/token",
                    data={
                        "client_id": c["STRAVA_CLIENT_ID"],
                        "client_secret": c["STRAVA_CLIENT_SECRET"],
                        "code": q["code"][0],
                        "grant_type": "authorization_code",
                    },
                    timeout=30,
                )
                r.raise_for_status()
                write("strava.json", r.json())
                write("oauth.json", {})
                self.send_response(303)
                self.send_header("Location", "/")
                self.end_headers()
                return
            except Exception as e:
                return self.reply({"error": errtext(e)}, 400)
        if u.path.startswith("/api/"):
            if self.headers.get("X-Cadence-Key") != KEY:
                return self.reply({"error": "auth"}, 403)
            if u.path == "/api/status":
                with LOCK:
                    out = json.loads(json.dumps(STATUS))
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
                token = str(p.get("token", ""))
                uuid = str(p.get("uuid", ""))
                if len(token) < 30 or not uuid:
                    raise ValueError("session")
                write(
                    "whoosh.json",
                    {
                        "access_token": token,
                        "whoosh_id": uuid,
                        "device_id": str(__import__("uuid").uuid4()),
                    },
                )
                WHOOSH = None
                event("MyWhoosh połączony. Możesz pobrać jazdy.")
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
                    "STRAVA_CLIENT_ID",
                    "STRAVA_CLIENT_SECRET",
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
            if self.path == "/api/strava-connect":
                c = config()
                if not c.get("STRAVA_CLIENT_ID") or not c.get("STRAVA_CLIENT_SECRET"):
                    raise ValueError("Strava client")
                state = secrets.token_urlsafe(32)
                write("oauth.json", {"state": state, "expires_at": time.time() + 600})
                query = urllib.parse.urlencode(
                    {
                        "client_id": c["STRAVA_CLIENT_ID"],
                        "redirect_uri": URL + "/oauth/strava",
                        "response_type": "code",
                        "approval_prompt": "auto",
                        "scope": "activity:write",
                        "state": state,
                    }
                )
                return self.reply({"url": "https://www.strava.com/oauth/authorize?" + query})
            if self.path == "/api/load":
                return self.reply({"ok": job(load_activities)})
            if self.path == "/api/sync":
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
    server.serve_forever()


if __name__ == "__main__":
    main()
