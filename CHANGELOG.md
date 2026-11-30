# Changelog

## 0.3.1

- Open the current MyWhoosh `/auth/login` route instead of the events fallback.
- Start sign-in with temporary website storage and provide a visible reset button.
- Keep the login window open until the backend verifies the session with MyWhoosh.
- Preserve the previous local session when a new session is rejected.
- Cover accepted, rejected, and malformed session responses in offline tests.

## 0.3.0

- Open the full interface inside the macOS app window, without an external browser.
- Fetch all MyWhoosh history pages automatically on startup/sign-in.
- Add workout search, individual/bulk selection, Garmin statuses and progress.
- Continue exporting after an individual workout fails; retain confirmed successes.
- Remove direct Strava upload, OAuth routes and configuration.
- Use a free loopback port and stop the owned backend when quitting the app.

## 0.2.0

- Initial public source release with native macOS launcher and local browser UI.
- MyWhoosh website session capture, Garmin uploads and MFA, optional Strava OAuth.
- Self-contained PyInstaller build; removed dependency on a previous installation.
- Preserved FIT measurements and external sensor identities during Garmin conversion.
- Added offline regression tests, CI, repository secret guardrails and documentation.
- Direct Strava integration remains unverified against a real Strava account.
