# Cadence Sync

Local macOS app for transferring MyWhoosh indoor cycling activities to Garmin
Connect and, optionally, directly to Strava. Open the app, select rides in the
browser panel, and sync. The interface is currently in Polish.

**Status: experimental.** Garmin upload has been exercised against a real account.
Direct Strava OAuth/upload is implemented but has **not** been verified end to end
with a real Strava account. Offline tests cover important local behavior; they do
not certify Garmin or Strava service compatibility.

## Features

- Native macOS launcher and local browser panel at `http://127.0.0.1:18764`.
- MyWhoosh sign-in on the official website inside a native WKWebView window.
- Selective sync of the most recent activity page returned by MyWhoosh.
- Garmin session caching and MFA code entry in the panel.
- Optional direct Strava uploads using your own OAuth application registration.
- Per-destination history, confirmed-upload skipping, and retryable Strava polling.
- Original MyWhoosh FIT sent to Strava; a copy with Garmin device metadata sent to Garmin.
- Local account data excluded from the app bundle and source repository.

## Requirements

For a packaged app: macOS 12+ on the CPU architecture for which the app was built.
The app includes its Python backend; an existing MyWhoosh Python installation is
not required. Internet access and your own service accounts are required.

To build from source: macOS, Xcode Command Line Tools (`swiftc` and `codesign`),
Python 3.11+, and the dependencies below. Builds use ad-hoc signing; they are not
Apple Developer ID signed or notarized. Do not disable macOS security protections.

## Build a native app

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python build_app.py
```

The result is `dist/CadenceSync.app`. Double-click it and use **Otwórz panel**.
Once built, routine use does not require Terminal. Build separately for Intel and
Apple Silicon; a build is not a universal binary.

## First use

1. Open **Cadence Sync** and select **Połącz MyWhoosh**. Sign in on the official
   MyWhoosh page. A local session is saved after successful sign-in.
2. Open **Ustawienia kont i Stravy**, enter your Garmin Connect account details,
   and save. If Garmin requests MFA, enter the code in the panel.
3. Click **Pobierz jazdy**, select rides, choose destinations, then click
   **Synchronizuj zaznaczone**. Check the per-destination history for confirmation.
4. Sync your Garmin device with Connect and check its training metrics separately.

The fallback MyWhoosh password API can refuse a login while the game has another
active session. Prefer website sign-in; if necessary, save the ride, log out of
the game, close it, and try again after the service releases its session lock.
A saved website session may expire and require another sign-in.

## Strava: choose one route

### Existing MyWhoosh → Strava integration

If already linked in MyWhoosh, new rides may be sent by MyWhoosh itself. Leave the
app's direct-Strava checkbox off. Cadence Sync cannot confirm uploads performed
by that separate integration, and it does not use it to backfill selected old rides.

### Direct upload from Cadence Sync

1. Register your own application at <https://www.strava.com/settings/api>.
2. Use `http://localhost` as the website and `127.0.0.1` as the Authorization
   Callback Domain. The callback is `http://127.0.0.1:18764/oauth/strava`.
3. Enter **Client ID** and **Client Secret** in the panel, save settings, and click
   **Połącz Stravę**. Authorize the `activity:write` scope on Strava.
4. Enable **Strava (bezpośrednio)** when syncing.

Strava uploads are asynchronous. **Przetwarzanie** means pending, not successful;
retry the same ride to poll the existing upload. Disable overlapping routes to
Strava (for example Garmin → Strava or MyWhoosh → Strava) if using direct upload.
Strava's own duplicate detection remains a backstop, not a guarantee.

## Garmin training metrics: important limitation

A normal FIT import is not equivalent to a supported Garmin partner integration.
This app changes the **file identity and primary recording device** in the Garmin
copy to **Garmin Edge 840**. External sensor identities and measurement records are
preserved. This is an unofficial workaround, not a guarantee of Training Effect,
training load, recovery, FTP, or VO₂max calculations on any device or firmware.
The app never calculates or inserts those proprietary metrics. Verify the result
in Garmin Connect and on your watch; a successful upload alone does not prove
that training metrics were generated.

The validation suite compares measurement records before and after conversion.
Retain original activities at MyWhoosh. Upstream API changes can break this app.

## Local data and configuration

Default private directory: `~/Library/Application Support/CadenceSync`.
It contains local JSON settings, cached service tokens, and upload history. Files
are permission-restricted but are not encrypted or stored in Keychain. WKWebView
also keeps website cookies in its macOS-managed storage. See [SECURITY.md](SECURITY.md).

For development, copy `.env.example` to `.env` or configure accounts in the UI.
No credentials from older installations are automatically imported.

| Variable | Purpose |
| --- | --- |
| `CADENCE_DATA` | Override the private data directory; do not use a tracked directory. |
| `CADENCE_PORT` | Override the loopback port; default `18764`. |

The `.env` file supports the optional account/OAuth fields listed in `.env.example`.
The native packaged app should be configured through its settings panel.

## Development and validation

```sh
python bootstrap.py  # starts the local development server and opens the panel
python -m pytest
python -m ruff check .
python -m ruff format --check .
python scripts/check_repository.py  # scans tracked Git files only
```

Tests use synthetic FIT files and mocked account services. They cover preservation
of samples and sensor metadata, upload idempotency, partial destination failure,
private-file permissions, Host/Origin checks, OAuth state rejection, secret-free
status output, and Strava refresh identity preservation. GitHub Actions also builds
and verifies the macOS app; artifacts become available after a successful workflow.
The binary is ad-hoc signed, not notarized.

## Source map

| File | Responsibility |
| --- | --- |
| `server.py` | Local HTTP API, service sessions, synchronization and FIT copy preparation |
| `mywhoosh_base.py` | Minimal MyWhoosh authentication/download client |
| `index.html` | Browser interface |
| `Launcher.swift` | Native macOS launcher |
| `Auth.swift` | Official MyWhoosh website sign-in window |
| `build_app.py` | Swift compilation and PyInstaller app packaging |
| `tests/` | Offline regression tests |

## License and attribution

[GNU GPL v3](LICENSE). Portions of the MyWhoosh client are adapted from
[marcelorodrigo/mywhoosh-to-garmin](https://github.com/marcelorodrigo/mywhoosh-to-garmin).
See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Independent project; not
affiliated with MyWhoosh, Garmin, Strava, or Apple.
