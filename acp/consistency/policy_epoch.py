"""Monotonic observed generation for project security policy and authority.

This detects observed changes, including direct edits. It cannot detect an
edit-and-revert that occurs entirely between observations; server-side policy
protection is still required for that guarantee.
"""
from __future__ import annotations

from pathlib import Path

from acp.consistency.vector import ProjectStateVector
from acp.core import event
from acp.storage import ACPError, Storage, digest, utc


class PolicyEpoch:
    def __init__(self, s: Storage, repo: Path):
        self.s = s
        self.vector = ProjectStateVector(s, repo)

    def _observed(self) -> dict:
        entries = self.vector._entries(["policy:core", "policy:authority"])
        return {key: entries[key] for key in ("policy:core", "policy:authority")}

    def current(self) -> dict:
        if not self.s.doctor()["safe_writes"]:
            raise ACPError("policy epoch storage unavailable", 4)
        with self.s.guard("project-policy-epoch"):
            observed = self._observed()
            checksum = digest(observed)
            path = "consistency/policy-epoch.json"
            try: prior = self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                prior = None
            if prior and prior["sha256"] == checksum:
                return prior
            epoch = prior["epoch"] + 1 if prior else 1
            record = {"schema_version": 1, "epoch": epoch, "sha256": checksum,
                      "components": observed, "observed_at": utc(),
                      "previous_sha256": prior["sha256"] if prior else None}
            # Preserve history before advancing the current pointer. A crash in
            # between is reconciled idempotently on the next observation.
            historical = f"consistency/policy-epochs/{epoch}.json"
            try: self.s.publish(historical, record)
            except ACPError as exc:
                if exc.code != 3: raise
                recovered = self.s.read(historical)
                if (recovered.get("epoch") != epoch or recovered.get("sha256") != checksum
                        or recovered.get("previous_sha256") != record["previous_sha256"]):
                    raise ACPError("policy epoch history conflicts with current state", 4)
                record = recovered
            if prior: self.s.replace(path, record)
            else: self.s.publish(path, record)
        event(self.s, "POLICY_EPOCH_CHANGED", epoch=epoch, sha256=checksum)
        return record

    def validate(self, epoch: int, sha256: str | None = None) -> dict:
        if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1:
            raise ACPError("invalid policy epoch")
        current = self.current()
        if current["epoch"] != epoch or (sha256 is not None and current["sha256"] != sha256):
            raise ACPError("policy or authority generation changed", 5)
        return current
