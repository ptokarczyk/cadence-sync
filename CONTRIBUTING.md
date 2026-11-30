# Contributing

Use Python 3.11+ and a dedicated virtual environment. Install `requirements-dev.txt`.
Run `python -m ruff check .`, `python -m ruff format --check .`,
`python -m pytest`, and `python scripts/check_repository.py` before submitting a PR.

Tests must use synthetic activities and mocked account services. Never commit
personal FIT files, screenshots of real accounts, tokens, passwords, or populated
configuration. Keep the listener local and preserve activity measurements when
changing device metadata. Document service limitations and distinguish a confirmed
upload from an incomplete export or a partially fetched workout history.

Changes should include meaningful regression tests and a short explanation of the
user-visible behavior. Preserve upstream attribution and the GPL license.
