"""Aszinkron Render API-kliens korlátozott újrapróbálkozással.

Dokumentáció: https://api-docs.render.com/reference
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from maintenance.decisions import (
    InstanceStatus,
    backoff_delay,
    classify_http_status,
    parse_time,
)

logger = logging.getLogger("maintenance.render")


class ProviderError(Exception):
    """Végleges szolgáltatói hiba (jogosultság, kvóta, hibás kérés)."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class TransientProviderError(ProviderError):
    """Átmeneti hiba, amely az újrapróbálkozások után is fennmaradt."""


class NotFound(ProviderError):
    """A kért erőforrás nem létezik."""


class RenderClient:
    """A Render REST API-jának a cseréhez szükséges műveletei."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.render.com/v1",
        timeout: float = 20.0,
        max_retries: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )
        self.max_retries = max_retries
        self._sleep = sleep

    async def __aenter__(self) -> RenderClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """HTTP-kérés időkorláttal; átmeneti hibánál (429/5xx/időtúllépés) korlátozott újrapróbálás."""
        last_error = ""
        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.request(method, path, **kwargs)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}"
                logger.warning("Render %s %s hálózati hiba (%s), kísérlet %d",
                               method, path, last_error, attempt + 1)
                if attempt < self.max_retries:
                    await self._sleep(backoff_delay(attempt))
                continue
            kind = classify_http_status(response.status_code)
            if kind == "ok":
                return response.json() if response.content else None
            if kind == "not_found":
                raise NotFound(f"Nem található: {path}", 404)
            if kind == "fatal":
                logger.error("Render %s %s végleges hiba: HTTP %d", method, path, response.status_code)
                raise ProviderError(
                    f"Render API hiba HTTP {response.status_code}: {response.text[:200]}",
                    response.status_code,
                )
            last_error = f"HTTP {response.status_code}"
            retry_after = response.headers.get("Retry-After")
            logger.warning("Render %s %s átmeneti hiba (%s), kísérlet %d",
                           method, path, last_error, attempt + 1)
            if attempt < self.max_retries:
                await self._sleep(
                    backoff_delay(attempt, retry_after=float(retry_after) if retry_after else None)
                )
        raise TransientProviderError(
            f"Render {method} {path}: újrapróbálkozások kimerültek ({last_error})"
        )

    # --- munkaterület és szolgáltatás ----------------------------------------------
    async def get_owner(self, owner_id: str) -> dict:
        return await self.request("GET", f"/owners/{owner_id}")

    async def get_service(self, service_id: str) -> dict:
        return await self.request("GET", f"/services/{service_id}")

    # --- PostgreSQL --------------------------------------------------------------------
    @staticmethod
    def to_status(data: dict) -> InstanceStatus:
        return InstanceStatus(
            id=data["id"],
            name=data.get("name", ""),
            status=data.get("status", "unknown"),
            plan=data.get("plan", ""),
            expires_at=parse_time(data.get("expiresAt")),
        )

    async def get_postgres(self, postgres_id: str) -> InstanceStatus:
        return self.to_status(await self.request("GET", f"/postgres/{postgres_id}"))

    async def list_postgres(self, owner_id: str) -> tuple[InstanceStatus, ...]:
        items = await self.request("GET", "/postgres", params={"ownerId": owner_id, "limit": 100})
        return tuple(self.to_status(item.get("postgres", item)) for item in items or [])

    async def get_connection_info(self, postgres_id: str) -> dict:
        """Kapcsolati adatok (titok! – nem naplózzuk)."""
        return await self.request("GET", f"/postgres/{postgres_id}/connection-info")

    async def create_postgres(self, *, name: str, owner_id: str, plan: str, region: str,
                              version: str, ip_allow_cidr: str) -> InstanceStatus:
        body = {
            "name": name,
            "ownerId": owner_id,
            "plan": plan,
            "region": region,
            "version": version,
            "databaseName": "teremfoglalo",
            "databaseUser": "teremfoglalo",
            "ipAllowList": [{"cidrBlock": ip_allow_cidr, "description": "maintenance controller"}],
        }
        return self.to_status(await self.request("POST", "/postgres", json=body))

    async def delete_postgres(self, postgres_id: str) -> None:
        await self.request("DELETE", f"/postgres/{postgres_id}")

    # --- környezeti változó és telepítés ------------------------------------------
    async def update_env_var(self, service_id: str, key: str, value: str) -> None:
        """Egyetlen kulcs frissítése – a többi beállítás érintetlen marad."""
        await self.request("PUT", f"/services/{service_id}/env-vars/{key}", json={"value": value})

    async def trigger_deploy(self, service_id: str) -> str:
        data = await self.request(
            "POST", f"/services/{service_id}/deploys", json={"clearCache": "do_not_clear"}
        )
        return data["id"]

    async def get_deploy(self, service_id: str, deploy_id: str) -> str:
        data = await self.request("GET", f"/services/{service_id}/deploys/{deploy_id}")
        return data.get("status", "unknown")
