"""Logins kept in a dict, for tests that run without a database (auth keeps them in the
sessions table, migration 012): patches auth's session functions while active."""
import time
from unittest import mock

from app import auth


class MemorySessions:
    def __init__(self):
        self.by_token: dict[str, auth.Session] = {}

    def add(self, token: str, session: auth.Session) -> None:
        self.by_token[token] = auth.Session(*[getattr(session, f) for f in
                                              ("user_id", "email", "name", "role", "tenant_id", "expiry")], token)

    def session_of(self, authorization: str):
        session = self.by_token.get(authorization.removeprefix("Bearer ").strip())
        return session if session and session.expiry > time.time() else None

    def log_out_user(self, user_id, keep=None):
        for token, session in list(self.by_token.items()):
            if str(session.user_id) == str(user_id) and (keep is None or session.token_hash != keep.token_hash):
                del self.by_token[token]

    def patches(self) -> list:
        return [mock.patch.object(auth, "session_of", self.session_of),
                mock.patch.object(auth, "log_out", lambda token: self.by_token.pop(token, None)),
                mock.patch.object(auth, "log_out_user", self.log_out_user)]
