# SPDX-License-Identifier: GPL-3.0-only
"""Minimal MyWhoosh client adapted from marcelorodrigo/mywhoosh-to-garmin.

See THIRD_PARTY_NOTICES.md and LICENSE for attribution and license terms.
"""

import logging
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlparse

import requests

MAX_FIT_BYTES = 128 * 1024 * 1024


class MyWhooshService:
    """Authenticate and download activity FIT files without logging credentials."""

    def __init__(self, email: str, password: str):
        self.email = email
        self.password = password
        self.access_token = None
        self.refresh_token = None
        self.whoosh_id = None
        self.device_id = str(uuid.uuid4())
        self.logger = logging.getLogger(__name__)

    def authenticate(self) -> None:
        response = requests.post(
            "https://services.mywhoosh.com/http-service/api/login",
            json={
                "Username": self.email,
                "Password": self.password,
                "Platform": "Android",
                "Action": 1001,
                "CorrelationId": str(uuid.uuid4()),
                "DeviceId": self.device_id,
                "Authorization": "",
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("Success"):
            # Only preserve the known, non-sensitive session-conflict message.
            if "already logged in" in str(data.get("Message", "")).lower():
                raise RuntimeError("You are already logged in from another device.")
            raise PermissionError("MyWhoosh authentication failed (401)")
        self.access_token = data.get("AccessToken")
        self.whoosh_id = data.get("WhooshId")
        self.refresh_token = data.get("RefreshToken")
        if not self.access_token or not self.whoosh_id:
            raise ValueError("Incomplete MyWhoosh authentication response")

    def download_activity(self, activity: dict) -> str:
        if not self.access_token or not self.whoosh_id:
            raise PermissionError("MyWhoosh is not connected")
        file_id = activity.get("activityFileId")
        if not file_id:
            raise ValueError("Activity has no FIT file")
        response = requests.post(
            "https://service14.mywhoosh.com/v2/rider/profile/download-activity-file",
            json={"key": self.whoosh_id, "fileId": file_id},
            headers={"Authorization": f"Bearer {self.access_token}"},
            timeout=30,
        )
        response.raise_for_status()
        url = response.json().get("data")
        parsed = urlparse(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Invalid activity download URL")
        if not parsed.hostname.endswith((".amazonaws.com", ".mywhoosh.com")):
            raise ValueError("Unexpected activity download host")
        path = None
        try:
            with requests.get(url, stream=True, timeout=60, allow_redirects=False) as download:
                download.raise_for_status()
                if download.is_redirect:
                    raise ValueError("Unexpected activity download redirect")
                with tempfile.NamedTemporaryFile(
                    prefix="cadence-", suffix=".fit", delete=False
                ) as out:
                    path = Path(out.name)
                    size = 0
                    for chunk in download.iter_content(65536):
                        size += len(chunk)
                        if size > MAX_FIT_BYTES:
                            raise ValueError("Activity file is too large")
                        out.write(chunk)
            with path.open("rb") as handle:
                header = handle.read(12)
            if len(header) < 12 or header[8:12] != b".FIT":
                raise ValueError("Downloaded file is not FIT")
            return str(path)
        except Exception:
            if path is not None:
                path.unlink(missing_ok=True)
            raise
