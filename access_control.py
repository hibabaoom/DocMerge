from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import deque


ACCESS_CODE_ENV = "DOCMERGE_UPLOAD_ACCESS_CODE"
SESSION_SECRET_ENV = "DOCMERGE_SESSION_SECRET"
SESSION_COOKIE_NAME = "docmerge_upload_session"
SESSION_TTL_SECONDS = 15 * 60
MIN_ACCESS_CODE_LENGTH = 12
MIN_SESSION_SECRET_LENGTH = 32


def create_session_cookie(
    session_id: str,
    expires_at: int,
    signing_secret: str,
) -> str:
    payload = f"{expires_at}.{session_id}"
    signature = hmac.new(
        signing_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{signature}"


def issue_upload_session(
    signing_secret: str,
    now: int | None = None,
) -> tuple[str, str, int]:
    session_id = secrets.token_hex(16)
    expires_at = (int(time.time()) if now is None else now) + SESSION_TTL_SECONDS
    return create_session_cookie(session_id, expires_at, signing_secret), session_id, expires_at


def validate_upload_session(
    cookie_value: str | None,
    signing_secret: str | None,
    now: int | None = None,
) -> str | None:
    if not cookie_value or not signing_secret or len(signing_secret) < MIN_SESSION_SECRET_LENGTH:
        return None

    parts = cookie_value.split(".")
    if len(parts) != 3:
        return None

    expires_text, session_id, signature = parts
    if (
        not expires_text.isdecimal()
        or len(session_id) != 32
        or any(character not in "0123456789abcdef" for character in session_id)
        or len(signature) != 64
    ):
        return None

    expires_at = int(expires_text)
    current_time = int(time.time()) if now is None else now
    if expires_at <= current_time or expires_at > current_time + SESSION_TTL_SECONDS + 1:
        return None

    expected = create_session_cookie(session_id, expires_at, signing_secret).rsplit(".", 1)[1]
    if not hmac.compare_digest(signature, expected):
        return None
    return session_id


class WindowRateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: int,
        max_clients: int = 4096,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._attempts: dict[str, deque[float]] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        current_time = time.monotonic() if now is None else now
        attempts = self._attempts.get(key)
        if attempts is None:
            if len(self._attempts) >= self.max_clients:
                self._remove_expired(current_time)
            if len(self._attempts) >= self.max_clients:
                return False
            attempts = self._attempts[key] = deque()

        cutoff = current_time - self.window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if not attempts:
            self._attempts.pop(key, None)
            attempts = self._attempts[key] = deque()
        if len(attempts) >= self.limit:
            return False

        attempts.append(current_time)
        return True

    def _remove_expired(self, current_time: float) -> None:
        cutoff = current_time - self.window_seconds
        for key, attempts in list(self._attempts.items()):
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if not attempts:
                self._attempts.pop(key, None)
