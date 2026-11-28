"""Aszinkron kliens a saját backend karbantartási és olvasó végpontjaihoz."""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("maintenance.backend")


class BackendError(Exception):
    """A backend nem érhető el vagy hibát adott."""


class BackendClient:
    """Írási zár, próbaírás és adat-visszaolvasás a telepített backenden."""

    def __init__(self, base_url: str, token: str, timeout: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Maintenance-Token": token},
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> BackendClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise BackendError(f"Backend {method} {path}: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise BackendError(f"Backend {method} {path}: HTTP {response.status_code}")
        return response.json()

    async def health(self) -> bool:
        try:
            await self._call("GET", "/health")
            return True
        except BackendError:
            return False

    async def set_maintenance(self, enabled: bool, reason: str) -> dict:
        return await self._call("PUT", "/admin/maintenance",
                                json={"maintenance": enabled, "reason": reason})

    async def get_maintenance(self) -> dict:
        return await self._call("GET", "/admin/maintenance")

    async def probe(self, run_id: str) -> dict:
        return await self._call("POST", "/admin/probe", json={"run_id": run_id})

    async def rooms(self) -> list[dict]:
        return await self._call("GET", "/rooms")

    async def all_bookings(self) -> list[dict]:
        return await self._call("GET", "/bookings", params={"include_cancelled": "true"})
