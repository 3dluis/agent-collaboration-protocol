"""One immutable message, route pointers, and per-consumer delivery state."""
import hashlib
import re
import random
import json
import time
import uuid
from datetime import datetime, timezone

from acp.core import audit, own_agent
from acp.storage import ACPError, Storage, digest, safe_id, utc

KINDS = {"SESSION", "USER", "ROLE", "TEAM", "PROJECT", "CASE", "CAPABILITY", "BROADCAST"}
PRIORITIES = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4, "P5": 5}
ACKS = ("ACK_DELIVERY", "ACK_RECEIVED", "ACK_PROCESSING", "ACK_COMPLETED", "ACK_RESPONSE")
MAX_PROCESSING_ATTEMPTS = 5

def _key(kind: str, value: str) -> str:
    return hashlib.sha256((kind + ":" + value).encode()).hexdigest()

def _route(kind: str, value: str, mid: str) -> str:
    return f"messages/routes/{kind.lower()}/{_key(kind, value)}/{mid}.json"

def _expired(m: dict) -> bool:
    if not m.get("expires_at"): return False
    try: return datetime.fromisoformat(m["expires_at"].replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    except ValueError: return True

class ReliableMessages:
    def __init__(self, s: Storage): self.s = s

    def send(self, sender: str, selectors: list[dict], message_type: str, payload: dict, *,
             subject: str = "", priority: str = "P3", delivery: str = "ALL",
             idempotency_key: str | None = None, expires_at: str | None = None,
             correlation_id: str | None = None, causation_id: str | None = None,
             conversation_id: str | None = None, classification: str = "INTERNAL") -> dict:
        agent = own_agent(self.s, sender)
        if not selectors or delivery not in ("ALL", "ONE") or priority not in PRIORITIES:
            raise ACPError("invalid message route or priority")
        if priority in ("P0", "P1"):
            raise ACPError("emergency message priority requires authority policy", 5)
        if classification not in ("PUBLIC", "INTERNAL", "CONFIDENTIAL"):
            raise ACPError("invalid classification")
        if not isinstance(payload, dict) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", message_type):
            raise ACPError("invalid message content")
        normalized = []
        sender_session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        for selector in selectors:
            if not isinstance(selector, dict) or selector.get("type") not in KINDS:
                raise ACPError("invalid selector")
            kind = selector["type"]
            value = selector.get("value", "*")
            if not isinstance(value, str) or not value or len(value) > 256:
                raise ACPError("invalid selector value")
            if kind == "SESSION": self.s.read(f"sessions/{safe_id(value)}.json")
            if kind == "CASE":
                from acp.development_cases.manager import Cases
                case = Cases(self.s).require_member(value)
                if sender_session.get("active_case_id") != value or case["project"] != sender_session["project"]:
                    raise ACPError("sender session is not active in case", 5)
            if kind == "BROADCAST": value = "*"
            normalized.append({"type": kind, "value": value})
        if any(x["type"] == "CASE" for x in normalized) and any(x["type"] != "CASE" for x in normalized):
            raise ACPError("case selector cannot be combined with broader routes", 5)
        if classification == "CONFIDENTIAL" and any(x["type"] in ("BROADCAST", "ROLE", "PROJECT") for x in normalized):
            raise ACPError("confidential message needs narrower recipient", 5)
        idem = safe_id(idempotency_key or str(uuid.uuid4()))
        marker = _key("IDEMPOTENCY", sender + ":" + idem)
        with self.s.guard("comm-idem-" + marker[:24]):
            path = f"messages/processing/comm-{marker}.json"
            try:
                prior = self.s.read(path)
                doc = self.s.read(f"messages/records/{prior['message_id']}.json")
                self._routes(doc)
                return doc
            except ACPError as exc:
                if exc.code != 3: raise
            # Recover a publication interrupted between canonical record and marker.
            for existing in self.s.list("messages/records"):
                if existing.get("sender") == sender and existing.get("idempotency_key") == idem:
                    self.s.publish(path, {"message_id": existing["message_id"]})
                    self._routes(existing)
                    return existing
            mid = str(uuid.uuid4())
            for field, value in (("correlation_id", correlation_id), ("causation_id", causation_id),
                                 ("conversation_id", conversation_id)):
                if value:
                    try: uuid.UUID(value)
                    except ValueError as exc: raise ACPError(f"invalid {field}") from exc
            doc = {"protocol_version": "1.0", "message_id": mid,
                   "correlation_id": correlation_id or mid, "causation_id": causation_id,
                   "conversation_id": conversation_id or mid, "sender": sender,
                   "sender_principal": agent["os_identity"], "sender_session": agent["session_id"],
                   "recipient_selectors": normalized, "effective_recipients": [],
                   "message_type": message_type, "priority": priority, "subject": subject,
                   "payload": payload, "references": [], "classification": classification,
                   "created_at": utc(), "expires_at": expires_at, "delivery_policy": delivery,
                   "requires_ack": True, "requires_response": False, "idempotency_key": idem}
            doc["sha256"] = digest(doc)
            if len(json.dumps(doc).encode()) > 65536: raise ACPError("message exceeds 64 KiB")
            self.s.publish(f"messages/records/{mid}.json", doc)
            self.s.publish(path, {"message_id": mid})
            self._routes(doc)
        audit(self.s, sender, "communication.send", "ok", message_id=mid)
        return doc

    def _routes(self, doc: dict) -> None:
        for item in doc["recipient_selectors"]:
            path = _route(item["type"], item["value"], doc["message_id"])
            try: self.s.publish(path, {"message_id": doc["message_id"]})
            except ACPError as exc:
                if exc.code != 3: raise

    def reconcile(self) -> dict:
        repaired = 0
        for doc in self.s.list("messages/records"):
            for item in doc["recipient_selectors"]:
                path = _route(item["type"], item["value"], doc["message_id"])
                try: self.s.read(path)
                except ACPError as exc:
                    if exc.code != 3: raise
                    self.s.publish(path, {"message_id": doc["message_id"]})
                    repaired += 1
        return {"repaired_routes": repaired}

    def reconcile_processing(self) -> dict:
        retried = dead = 0
        for prior in self.s.list("messages/states"):
            if prior.get("status") != "PROCESSING" or prior.get("lease_expires", 0) > time.time():
                continue
            doc = self.s.read(f"messages/records/{safe_id(prior['message_id'])}.json")
            path = self._state_path(doc, prior["consumer"])
            def change(state):
                if state.get("status") != "PROCESSING" or state.get("lease_expires", 0) > time.time():
                    return state
                if state.get("attempts", 0) >= MAX_PROCESSING_ATTEMPTS:
                    state["status"] = "DEAD_LETTER"; state["dead_letter_at"] = utc()
                else:
                    state["status"] = "RETRY"
                    state["next_attempt_epoch"] = time.time() + min(60, 2 ** state["attempts"]) + random.uniform(0, 1)
                return state
            result = self.s.mutate(path, change)
            if result["status"] == "RETRY": retried += 1
            elif result["status"] == "DEAD_LETTER":
                dead += 1
                try:
                    self.s.publish(f"messages/dead-letter/{doc['message_id']}.json",
                                   {"message_id": doc["message_id"], "consumer": result["consumer"],
                                    "attempts": result["attempts"], "at": result["dead_letter_at"],
                                    "reason": "processing lease repeatedly expired"})
                except ACPError as exc:
                    if exc.code != 3: raise
        return {"retry": retried, "dead_letter": dead}

    def _pointers(self, agent_id: str) -> list[str]:
        agent = own_agent(self.s, agent_id)
        session = self.s.read(f"sessions/{agent['session_id']}.json")
        routes = [("SESSION", session["session_id"]), ("USER", session["principal"]),
                  ("ROLE", session["role"]), ("TEAM", session.get("team", "")),
                  ("PROJECT", session.get("project", "")), ("BROADCAST", "*")]
        routes += [("CAPABILITY", c) for c in agent.get("capabilities", [])]
        if session.get("active_case_id"):
            from acp.development_cases.manager import Cases
            Cases(self.s).require_member(session["active_case_id"], role=session["role"])
            routes.append(("CASE", session["active_case_id"]))
        result = set()
        for kind, value in routes:
            if not value: continue
            folder = f"messages/routes/{kind.lower()}/{_key(kind, value)}"
            result.update(x["message_id"] for x in self.s.list(folder))
        return sorted(result)

    def _state_path(self, doc: dict, agent_id: str) -> str:
        consumer = "one" if doc["delivery_policy"] == "ONE" else safe_id(agent_id)
        return f"messages/states/{doc['message_id']}-{consumer}.json"

    def inbox(self, agent_id: str) -> list[dict]:
        found = []
        for mid in self._pointers(agent_id):
            doc = self.s.read(f"messages/records/{mid}.json")
            if digest({k: v for k, v in doc.items() if k != "sha256"}) != doc["sha256"]:
                raise ACPError("message integrity violation", 4)
            if _expired(doc): continue
            try: state = self.s.read(self._state_path(doc, agent_id))
            except ACPError as exc:
                if exc.code != 3: raise
                state = {}
            if state.get("status") not in ("COMPLETED", "DEAD_LETTER"): found.append(doc)
        return sorted(found, key=lambda m: (PRIORITIES[m["priority"]], m["created_at"], m["message_id"]))

    def claim(self, agent_id: str, message_id: str, ttl: int = 60) -> dict:
        own_agent(self.s, agent_id)
        if not 1 <= ttl <= 3600: raise ACPError("invalid processing lease")
        if message_id not in {m["message_id"] for m in self.inbox(agent_id)}:
            raise ACPError("message not addressed or already completed", 5)
        doc = self.s.read(f"messages/records/{safe_id(message_id)}.json")
        path = self._state_path(doc, agent_id)
        def change(state):
            if state.get("status") in ("COMPLETED", "DEAD_LETTER"):
                raise ACPError("message is terminal", 3)
            if state.get("status") == "RETRY" and state.get("next_attempt_epoch", 0) > time.time():
                raise ACPError("message retry backoff active", 3)
            if state.get("status") == "PROCESSING" and state.get("lease_expires", 0) > time.time():
                if state.get("consumer") != agent_id: raise ACPError("message claimed by another session", 3)
                return state
            if state.get("attempts", 0) >= MAX_PROCESSING_ATTEMPTS:
                state["status"] = "DEAD_LETTER"
                state["dead_letter_at"] = utc()
                return state
            state["status"] = "PROCESSING"; state["consumer"] = agent_id
            state["lease_expires"] = time.time() + ttl
            state["attempts"] = state.get("attempts", 0) + 1
            state["claimed_at"] = utc()
            return state
        result = self.s.mutate(path, change, create={"message_id": message_id, "status": "READY"})
        if result["status"] == "DEAD_LETTER":
            letter = {"message_id": message_id, "consumer": result.get("consumer"),
                      "attempts": result["attempts"], "at": result["dead_letter_at"],
                      "reason": "processing lease repeatedly expired"}
            try: self.s.publish(f"messages/dead-letter/{message_id}.json", letter)
            except ACPError as exc:
                if exc.code != 3: raise
            raise ACPError("message processing exhausted; dead letter recorded", 3)
        return result

    def acknowledge(self, agent_id: str, message_id: str, stage: str) -> dict:
        own_agent(self.s, agent_id)
        if stage not in ACKS: raise ACPError("invalid acknowledgment stage")
        doc = self.s.read(f"messages/records/{safe_id(message_id)}.json")
        if message_id not in self._pointers(agent_id): raise ACPError("message not addressed", 5)
        path = self._state_path(doc, agent_id)
        def change(state):
            if stage == "ACK_COMPLETED":
                if (state.get("consumer") != agent_id or state.get("status") != "PROCESSING"
                        or state.get("lease_expires", 0) <= time.time()):
                    raise ACPError("processing claim required", 5)
                state["status"] = "COMPLETED"
            state.setdefault("acks", {})[stage] = utc()
            return state
        return self.s.mutate(path, change, create={"message_id": message_id, "status": "READY"})
