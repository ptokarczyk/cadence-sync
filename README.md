# Cadence Sync

A local macOS desktop app for selecting MyWhoosh workouts and exporting them to
Garmin Connect. Open the app from Applications, choose the workouts, and click
**Synchronizuj do Garmin Connect**. The interface is in Polish.

## What changed in 0.3

- The complete interface opens inside the app's own window, using WKWebView.
- No external browser or Terminal is needed for normal use.
- A saved MyWhoosh session automatically loads the full history at startup.
- All pages are fetched, deduplicated by activity ID, and checked against the
  server's total count when available. Incomplete history is reported as an error.
- Search workouts, select individual rows or all unexported workouts, then sync.
- Each row shows the Garmin export result; a failed item does not prevent later
  selected items from being attempted. Confirmed successes are skipped on retry.
- Direct Strava integration and its OAuth configuration have been removed.

## Install and use

Copy a built `CadenceSync.app` into `~/Applications` (for your account) or
`/Applications` (all users). Open it from Finder, Spotlight, or the applications
list. The app contains its own Python backend. Installing Python or the older
MyWhoosh sync script is not required.

1. Open **Cadence Sync**.
2. For first use, select **Połącz MyWhoosh** and sign in on the official website
   in the authentication window. It opens `/auth/login`, with email, password,
   and MyWhoosh's reCAPTCHA. Complete the reCAPTCHA yourself when requested.
   **Pokaż formularz logowania** opens a fresh form if needed. The window closes
   only after MyWhoosh accepts the session; the app then saves it locally and
   fetches the full workout history automatically. A rejected session leaves
   the previous saved session intact.
3. Select **Ustaw konto Garmin**, enter the destination account, and save.
   Garmin MFA codes are entered inside the app when requested.
4. Select the workouts to export. **Zaznacz nieprzesłane** selects the currently
   visible workouts without a confirmed export; search narrows that list.
5. Click **Synchronizuj do Garmin Connect**. Check row statuses and the batch
   result. Failed workouts remain selected for retry.

Closing the last main window quits the app and stops its own backend. Exports
confirmed before quitting remain in the local ledger. Do not quit during export
if you want the entire selected batch to finish. Reopening the app restores the
local accounts/history and reloads MyWhoosh.

The app uses a free loopback port for its internal window. It never publishes a
network-accessible website. Other account integrations configured in Garmin
Connect are independent of this app.

## Requirements and build

macOS 12+ on the CPU architecture for which the app was built; internet access
and your own MyWhoosh/Garmin accounts are required. To build from source, install
Python 3.11+ and Xcode Command Line Tools (`swiftc` and `codesign`):

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python build_app.py
```

The result is `dist/CadenceSync.app`. Build separately on Intel and Apple Silicon;
the package is not a universal binary. Builds use ad-hoc signing, not Apple
Developer ID signing/notarization. Do not disable macOS security protections.
GitHub Actions builds and verifies a downloadable app artifact for each push/PR.

## Garmin training metrics

The app exports a FIT copy with the recording identity changed to **Garmin Edge
840**. It preserves the measured samples and external sensor metadata. This is
an unofficial workaround for Garmin import behavior. A successful upload does
not guarantee Training Effect, training load, recovery, FTP, or VO₂max calculations
on a particular watch/firmware. The app never calculates or inserts those metrics.
Sync your device with Connect and inspect the metrics separately.

Original activities remain at MyWhoosh. Changes to the services' unofficial APIs
can break sign-in, pagination, or uploads. Website sessions may expire and require
a new sign-in. The fallback MyWhoosh password API can reject login while another
game session is active; prefer website sign-in.

## Local data

Settings, service sessions and confirmed-upload history are stored in
`~/Library/Application Support/CadenceSync`. Files use `0600` permissions and the
directory is created with `0700`; they are not encrypted or stored in Keychain.
The MyWhoosh sign-in window uses a temporary WKWebView data store; its cookies
are not retained between sign-in windows. The verified API session is saved
in the local data directory so normal app launches do not require another login.
See [SECURITY.md](SECURITY.md). No account data is part of the source or app bundle.

For development, copy `.env.example` to `.env` or use the app settings.
`CADENCE_DATA` overrides the data directory. Standalone development server default
port is `18765`; `CADENCE_PORT` overrides it. The native app allocates its own free
port. Credentials from older installations are not imported by repository code.

## Development and checks

```sh
python bootstrap.py  # browser-based development harness only
python -m pytest
python -m ruff check .
python -m ruff format --check .
python scripts/check_repository.py
```

Tests use synthetic FIT files and mocked services. They cover measurement/sensor
preservation, complete pagination, incomplete/repeated-page rejection, batch
continuation after a failure, account-scoped idempotency, private permissions and
local HTTP protection. No personal FIT files are used in tests or committed.

| Source | Responsibility |
| --- | --- |
| `Launcher.swift` | Native app window, embedded WKWebView, backend lifecycle |
| `Auth.swift` | Official MyWhoosh website sign-in window |
| `server.py` | Loopback API, full history, Garmin uploads and local state |
| `mywhoosh_base.py` | MyWhoosh authentication and FIT downloads |
| `index.html` | Workout selection, search, status, settings and MFA |
| `build_app.py` | Swift compilation and bundled Python packaging |
| `tests/` | Offline regression tests |

## License

[GNU GPL v3](LICENSE). The MyWhoosh client is adapted from
[marcelorodrigo/mywhoosh-to-garmin](https://github.com/marcelorodrigo/mywhoosh-to-garmin).
See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Independent project, not
endorsed by MyWhoosh, Garmin, or Apple.
