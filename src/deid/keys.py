"""Study-scoped pseudonyms and date shifts from versioned secret keys.

* ``pseudonym(study, kind, key)``: HMAC-SHA256 over ``study|kind|internal key``. Scoped by study, so two
  releases to different studies cannot be joined on patient id; scoped by kind, so an encounter
  pseudonym never collides with a patient's. Not derived from anything about the person (45 CFR
  164.514(c): a re-identification code must not be derived from individual information).
* ``date_shift(study, patient)``: a per-patient, per-study offset in ``[-max, -1] U [1, max]`` days. The
  same patient shifts the same way in every table of one release (intervals preserved) and
  differently in another study.
* Keys are versioned (``DEID_KEYS="v1:<base64>,v2:<base64>"``, ``DEID_ACTIVE_KEY=v2``); a release
  records the version it used, so a rotation never silently re-keys a running study.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class KeyRing:
    keys: dict[str, bytes]
    active: str

    @classmethod
    def from_env(cls) -> KeyRing:
        raw = os.environ.get("DEID_KEYS")
        if not raw:
            raise RuntimeError("DEID_KEYS is not set (format: v1:<base64>,v2:<base64>); keys come from the secret store, never the repo")
        keys = {}
        for part in raw.split(","):
            version, b64 = part.split(":", 1)
            key = base64.b64decode(b64)
            if len(key) < 32:
                raise RuntimeError(f"key {version} shorter than 256 bits")
            keys[version.strip()] = key
        active = os.environ.get("DEID_ACTIVE_KEY") or sorted(keys)[-1]
        if active not in keys:
            raise RuntimeError(f"DEID_ACTIVE_KEY={active} not in DEID_KEYS")
        return cls(keys, active)

    def _mac(self, msg: str, version: str | None) -> bytes:
        return hmac.new(self.keys[version or self.active], msg.encode(), hashlib.sha256).digest()

    def pseudonym(self, study: str, kind: str, internal: object, version: str | None = None) -> str:
        digest = self._mac(f"{study}|{kind}|{internal}", version)
        return kind[0].upper() + base64.b32encode(digest[:10]).decode().rstrip("=")

    def date_shift(self, study: str, patient: object, max_days: int, version: str | None = None) -> int:
        if max_days < 1:
            raise ValueError("max_days must be >= 1")
        n = int.from_bytes(self._mac(f"shift|{study}|{patient}", version)[:8], "big")
        magnitude = 1 + n % max_days
        return magnitude if (n >> 32) & 1 else -magnitude

    def sign(self, payload: bytes, version: str | None = None) -> str:
        return hmac.new(self.keys[version or self.active], payload, hashlib.sha256).hexdigest()
