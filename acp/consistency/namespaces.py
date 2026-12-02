"""Atomic project-wide identifier reservations with generation fencing."""
from __future__ import annotations

import hashlib
import time
import unicodedata
import uuid

from acp.core import audit, event, identity
from acp.storage import ACPError, Storage, safe_id, utc


class Namespaces:
    def __init__(self, s: Storage): self.s = s

    def _session(self, sid: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(sid)}.json")
        if session["principal"] != identity() or session["status"] in (
                "OFFLINE", "STALE", "TERMINATED", "QUARANTINED"):
            raise ACPError("namespace session not authorized", 5)
        return session

    @staticmethod
    def _key(namespace: str, identifier: str) -> str:
        if not namespace or not identifier or len(namespace) > 128 or len(identifier) > 128:
            raise ACPError("invalid namespace or identifier")
        if any(ord(c) < 32 for c in namespace + identifier):
            raise ACPError("control character in namespace")
        canonical = (unicodedata.normalize("NFKC", namespace).casefold() + "\0"
                     + unicodedata.normalize("NFKC", identifier).casefold())
        return hashlib.sha256(canonical.encode()).hexdigest()

    def reserve(self, namespace: str, identifier: str, session_id: str, *,
                task_id: str | None = None, case_id: str | None = None, ttl: int = 3600) -> dict:
        session = self._session(session_id)
        if not isinstance(ttl, int) or not 1 <= ttl <= 86400: raise ACPError("invalid reservation TTL")
        key = self._key(namespace, identifier)
        path = f"consistency/namespaces/{key}.json"
        now = time.time()
        with self.s.guard("namespace-" + key[:24]):
            try: prior = self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                prior = None
            if prior:
                if prior["state"] == "USED": raise ACPError("identifier already published", 3)
                if prior["state"] == "RELEASED":
                    raise ACPError("released identifier requires explicit reuse policy", 5)
                if prior["expires_epoch"] > now:
                    if prior["session_id"] == session_id: return prior
                    raise ACPError("identifier reserved by another session", 3)
            record = {"reservation_id": str(uuid.uuid4()), "namespace": namespace,
                      "identifier": identifier, "principal": identity(), "session_id": session_id,
                      "runtime_id": session["runtime"]["instance_id"],
                      "task_id": task_id, "case_id": case_id,
                      "fence": prior["fence"] + 1 if prior else 1,
                      "state": "RESERVED", "created_at": utc(),
                      "expires_epoch": now + ttl, "revision": (prior or {}).get("revision", 0) + 1}
            self.s.replace(path, record)
        audit(self.s, session["agent_id"], "namespace.reserve", "ok", namespace=namespace,
              identifier=identifier)
        event(self.s, "NAMESPACE_RESERVED", reservation_id=record["reservation_id"])
        return record

    def inspect(self, namespace: str, identifier: str) -> dict:
        return self.s.read(f"consistency/namespaces/{self._key(namespace, identifier)}.json")

    def mark_used(self, namespace: str, identifier: str, session_id: str, fence: int,
                  reference: str) -> dict:
        session = self._session(session_id)
        if not reference or len(reference) > 512: raise ACPError("published reference required")
        key = self._key(namespace, identifier)
        with self.s.guard("namespace-" + key[:24]):
            path = f"consistency/namespaces/{key}.json"
            record = self.s.read(path)
            if (record["state"] != "RESERVED" or record["session_id"] != session_id
                    or record["runtime_id"] != session["runtime"]["instance_id"]
                    or record["fence"] != fence or record["expires_epoch"] <= time.time()):
                raise ACPError("namespace reservation lost authority", 5)
            record.update({"state": "USED", "reference": reference, "used_at": utc(),
                           "revision": record["revision"] + 1})
            self.s.replace(path, record)
        event(self.s, "NAMESPACE_IDENTIFIER_USED", reservation_id=record["reservation_id"])
        return record

    def release(self, namespace: str, identifier: str, session_id: str, fence: int) -> dict:
        session = self._session(session_id)
        key = self._key(namespace, identifier)
        with self.s.guard("namespace-" + key[:24]):
            path = f"consistency/namespaces/{key}.json"
            record = self.s.read(path)
            if (record["state"] != "RESERVED" or record["session_id"] != session_id
                    or record["fence"] != fence or record["runtime_id"] != session["runtime"]["instance_id"]):
                raise ACPError("reservation cannot be released", 5)
            record.update({"state": "RELEASED", "released_at": utc(),
                           "revision": record["revision"] + 1})
            self.s.replace(path, record)
        audit(self.s, session["agent_id"], "namespace.release", "ok", namespace=namespace,
              identifier=identifier)
        return record
