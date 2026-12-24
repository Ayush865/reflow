"""Nessie references. The publish step is a compare-and-swap; see `publish`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from reflow.domain.errors import InfrastructureError, NotFoundError, ReflowError, StaleHeadError


@dataclass(frozen=True)
class Reference:
    name: str
    hash: str
    type: str


def _ref(name: str) -> str:
    """Branch names contain slashes, which would otherwise split the URL path."""
    return quote(name, safe="")


class NessieClient:
    def __init__(self, base_url: str, timeout: float = 15) -> None:
        self._http = httpx.Client(base_url=f"{base_url.rstrip('/')}/api/v2", timeout=timeout)

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise InfrastructureError(f"Nessie is unreachable: {exc}") from exc
        if response.status_code >= 500:
            raise InfrastructureError(f"Nessie returned {response.status_code} for {path}.")
        return response

    @staticmethod
    def _message(response: httpx.Response) -> str:
        try:
            return str(response.json().get("message", response.text))
        except ValueError:
            return response.text

    def ping(self) -> dict[str, Any]:
        response = self._call("GET", "/config")
        response.raise_for_status()
        return dict(response.json())

    def find(self, name: str) -> Reference | None:
        response = self._call("GET", f"/trees/{_ref(name)}")
        if response.status_code == 404:
            return None
        if response.is_error:
            raise ReflowError(f"Nessie: {self._message(response)}")
        ref = response.json()["reference"]
        return Reference(ref["name"], ref["hash"], ref["type"])

    def head(self, name: str) -> str:
        found = self.find(name)
        if found is None:
            raise NotFoundError(f"Catalog reference '{name}' does not exist.", ref=name)
        return found.hash

    def branches(self) -> list[Reference]:
        response = self._call("GET", "/trees")
        response.raise_for_status()
        return [Reference(r["name"], r["hash"], r["type"]) for r in response.json()["references"]]

    def create_branch(self, name: str, source: str, source_hash: str) -> str:
        response = self._call(
            "POST",
            "/trees",
            params={"name": name, "type": "BRANCH"},
            json={"type": "BRANCH", "name": source, "hash": source_hash},
        )
        if response.is_error:
            raise ReflowError(f"Could not create branch '{name}': {self._message(response)}")
        return str(response.json()["reference"]["hash"])

    def delete_branch(self, name: str, expected_hash: str) -> None:
        response = self._call(
            "DELETE", f"/trees/{_ref(name)}@{expected_hash}", params={"type": "BRANCH"}
        )
        if response.is_error and response.status_code != 404:
            raise ReflowError(f"Could not delete branch '{name}': {self._message(response)}")

    def publish(self, target: str, expected: str, candidate: str, candidate_hash: str) -> str:
        """Atomically move `target` from `expected` to `candidate_hash`, or fail.

        This uses Nessie's *assign*, which answers 409 unless `target` is exactly at `expected`.
        *Merge* is not a substitute: given a stale expected hash it succeeds whenever the two sides
        touched different tables, silently combining a certified candidate with production data it
        was never checked against. tests/integration/test_catalog_semantics.py pins both behaviors.
        """
        response = self._call(
            "PUT",
            f"/trees/{_ref(target)}@{expected}",
            params={"type": "BRANCH"},
            json={"type": "BRANCH", "name": candidate, "hash": candidate_hash},
        )
        if response.status_code == 409:
            raise StaleHeadError(
                f"'{target}' moved after this plan was made, so nothing was published.",
                expected=expected,
            )
        if response.is_error:
            raise ReflowError(f"Publish failed: {self._message(response)}")
        return str(response.json()["reference"]["hash"])

    def contains(self, ref: str, commit: str, limit: int = 1000) -> bool:
        """Whether `commit` is in the recent history of `ref`."""
        params: dict[str, Any] = {"max-records": 250}
        seen = 0
        while seen < limit:
            response = self._call("GET", f"/trees/{_ref(ref)}/history", params=params)
            if response.is_error:
                raise ReflowError(f"Nessie: {self._message(response)}")
            body = response.json()
            entries = body["logEntries"]
            if any(e["commitMeta"]["hash"] == commit for e in entries):
                return True
            if not body.get("hasMore"):
                return False
            seen += len(entries)
            params["page-token"] = body["token"]
        return False

    def changed_tables(self, base_hash: str, candidate_hash: str) -> set[str]:
        """Names of every content key that differs between two commits."""
        out: set[str] = set()
        params: dict[str, Any] = {}
        while True:
            response = self._call(
                "GET", f"/trees/@{base_hash}/diff/@{candidate_hash}", params=params
            )
            if response.is_error:
                raise ReflowError(f"Nessie: {self._message(response)}")
            body = response.json()
            out |= {".".join(d["key"]["elements"]) for d in body["diffs"]}
            if not body.get("hasMore"):
                return out
            params["page-token"] = body["token"]
