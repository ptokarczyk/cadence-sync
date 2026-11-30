# Security policy

This is an experimental local application, not a multi-user service. Do not expose
its listener through port forwarding, a public tunnel, or a reverse proxy.

## Report a problem

For vulnerabilities, use this repository's GitHub **Security → Report a vulnerability**
option when available. If it is unavailable, open an issue asking for a private
contact channel without including exploitation details or private account data.
Never attach passwords, tokens, FIT files, browser exports, or raw account responses.

## Local data

- The HTTP server binds only to `127.0.0.1` and validates the Host header.
- Embedded-window API calls use a process-local random key; state-changing requests also
  validate the Origin header.
- Settings, service tokens, and the upload ledger are stored in
  `~/Library/Application Support/CadenceSync` by default. `CADENCE_DATA` can override it.
- JSON files are written with mode `0600` in a directory created with mode `0700`.
  These are filesystem permissions, **not encryption** or macOS Keychain storage.
- The native MyWhoosh login uses a nonpersistent WKWebView data store. Website
  cookies are temporary; the API session is saved locally only after MyWhoosh's
  activities endpoint accepts it. Failed verification preserves the old session.
- Local software running as the same user can access local account data.
- Secrets and training files are excluded from Git and from build inputs. Error
  messages intentionally omit raw service responses, tokens, and signed URLs.

To reset, quit the app and stop any running backend, revoke access at the services,
and remove the local data directory. Do not put account data inside the repository.
