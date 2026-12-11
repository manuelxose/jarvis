"""The contract for an optional remote execution node (the Contabo VPS), implemented and tested locally.

Nothing here opens a socket or touches the VPS. :class:`RemoteNode` is the reference implementation
of what the node must enforce; the transport (a WireGuard/Tailscale tunnel, never a public port) is
chosen when deployment is authorised. The node never gets desktop tools: only the agents in
``REMOTE_AGENTS``, in their own job workspace.

Guarantees, each covered by tests/test_remote_contract.py:
- Authenticated submission: HMAC-SHA256 over the canonical body with a key shared out of band.
- Replay protection: a signed timestamp within ``MAX_SKEW`` and a nonce seen at most once.
- Idempotency: the same ``job_id`` with the same body returns the existing job (a client that lost
  the network just resubmits); a different body under that id is a conflict.
- Scoped permissions and quotas: allowed agents and scopes only, bounded runtime and concurrency.
- Cancellation, status and an append-only audit trail that records hashes, never the prompt.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

MAX_SKEW = 120.0
REMOTE_AGENTS = frozenset({"codex", "claude", "hermes"})
REMOTE_SCOPES = frozenset({"read_only", "workspace_write"})


class ContractError(Exception):
    """A refused request; ``code`` is what the node would return over the wire."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def canonical(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(key: bytes, body: dict[str, Any]) -> str:
    return hmac.new(key, canonical(body), hashlib.sha256).hexdigest()


def job_request(key: bytes, *, job_id: str, agent: str, prompt: str, repository: str, scope: str = "read_only",
                max_seconds: int = 1800, nonce: str, now: Optional[float] = None) -> dict[str, Any]:
    """What the local Core sends: the body plus its signature."""
    body = {"job_id": job_id, "agent": agent, "prompt": prompt, "repository": repository, "scope": scope,
            "max_seconds": max_seconds, "nonce": nonce, "ts": round(now if now is not None else time.time(), 3)}
    return {"body": body, "signature": sign(key, body)}


@dataclass
class Job:
    job_id: str
    digest: str
    agent: str
    scope: str
    max_seconds: int
    state: str = "queued"  # queued | running | completed | failed | cancelled
    submitted_at: float = 0.0
    started_at: float = 0.0
    result: str = ""


@dataclass
class RemoteNode:
    key: bytes
    audit_path: Path
    max_concurrent: int = 2
    max_seconds: int = 3600
    clock: Callable[[], float] = time.time
    jobs: dict[str, Job] = field(default_factory=dict)
    _nonces: dict[str, float] = field(default_factory=dict)

    def submit(self, request: dict[str, Any]) -> Job:
        body, signature = request.get("body"), request.get("signature")
        if not isinstance(body, dict) or not isinstance(signature, str):
            raise self._refuse("malformed", "request needs body and signature")
        if not hmac.compare_digest(sign(self.key, body), signature):
            raise self._refuse("unauthenticated", "bad signature")
        now = self.clock()
        if not isinstance(body.get("ts"), (int, float)) or abs(now - body["ts"]) > MAX_SKEW:
            raise self._refuse("stale", "timestamp outside the allowed skew")
        digest = hashlib.sha256(canonical({k: v for k, v in body.items() if k not in ("nonce", "ts")})).hexdigest()
        job_id = str(body.get("job_id") or "")
        existing = self.jobs.get(job_id)
        if existing is not None:  # idempotent retry after a network cut, even with a fresh nonce
            if existing.digest != digest:
                raise self._refuse("conflict", "job_id reused with a different body")
            return existing
        nonce = str(body.get("nonce") or "")
        self._nonces = {n: t for n, t in self._nonces.items() if now - t <= MAX_SKEW}
        if not nonce or nonce in self._nonces:
            raise self._refuse("replay", "nonce already used")
        self._nonces[nonce] = now
        if body.get("agent") not in REMOTE_AGENTS or body.get("scope") not in REMOTE_SCOPES:
            raise self._refuse("forbidden", "agent or scope not allowed on the remote node")
        seconds = body.get("max_seconds")
        if not isinstance(seconds, int) or not 0 < seconds <= self.max_seconds:
            raise self._refuse("quota", "max_seconds outside the node quota")
        if sum(j.state in ("queued", "running") for j in self.jobs.values()) >= self.max_concurrent:
            raise self._refuse("busy", "concurrency quota reached")
        job = Job(job_id, digest, body["agent"], body["scope"], seconds, submitted_at=now)
        self.jobs[job_id] = job
        self._audit("submitted", job_id=job_id, agent=job.agent, scope=job.scope, body_sha256=digest)
        return job

    def claim(self) -> Optional[Job]:
        """The node's worker takes the oldest queued job."""
        job = next((j for j in self.jobs.values() if j.state == "queued"), None)
        if job is not None:
            job.state, job.started_at = "running", self.clock()
            self._audit("started", job_id=job.job_id)
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.status(job_id)
        if job.state in ("queued", "running"):
            job.state = "cancelled"
            self._audit("cancelled", job_id=job_id)
        return job

    def status(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise ContractError("not_found", "unknown job")
        if job.state == "running" and self.clock() - job.started_at > job.max_seconds:
            job.state = "failed"
            job.result = "runtime quota exceeded"
            self._audit("timed_out", job_id=job_id)
        return job

    def _refuse(self, code: str, message: str) -> ContractError:
        self._audit("refused", code=code)
        return ContractError(code, message)

    def _audit(self, event: str, **fields: Any) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"ts": round(self.clock(), 3), "event": event, **fields}) + "\n")
