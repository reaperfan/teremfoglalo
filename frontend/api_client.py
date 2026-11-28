"""A saját FastAPI-backend HTTP-kliense (a felület ezen keresztül éri el az adatokat)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import requests

logger = logging.getLogger("frontend.api")


class ApiError(Exception):
    """Sikertelen API-hívás felhasználónak megjeleníthető üzenettel."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


@dataclass
class ApiClient:
    """Vékony, időkorlátos kliens a backend végpontjaihoz."""

    base_url: str
    timeout: float = 10.0

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url.rstrip('/')}{path}"
        try:
            response = requests.request(method, url, timeout=self.timeout, **kwargs)
        except requests.Timeout as exc:
            logger.warning("Időtúllépés: %s %s", method, path)
            raise ApiError(
                "A backend nem válaszolt időben (ingyenes csomagnál az első indulás ~1 perc)."
            ) from exc
        except requests.ConnectionError as exc:
            logger.warning("Kapcsolódási hiba: %s %s", method, path)
            raise ApiError("A backend nem érhető el.") from exc
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            detail = payload.get("detail") if isinstance(payload, dict) else None
            message = (
                detail.get("message") if isinstance(detail, dict) else detail
            ) or f"HTTP {response.status_code}"
            if isinstance(detail, list):
                message = "; ".join(str(d.get("msg", d)) for d in detail)
            raise ApiError(str(message), response.status_code, detail)
        return response.json()

    def rooms(self) -> list[dict]:
        return self._request("GET", "/rooms")

    def create_room(self, data: dict) -> dict:
        return self._request("POST", "/rooms", json=data)

    def bookings(self, **params: Any) -> list[dict]:
        clean = {k: v for k, v in params.items() if v is not None}
        return self._request("GET", "/bookings", params=clean)

    def check_booking(self, data: dict) -> dict:
        return self._request("POST", "/bookings/check", json=data)

    def create_booking(self, data: dict) -> dict:
        return self._request("POST", "/bookings", json=data)

    def cancel_booking(self, booking_id: int) -> dict:
        return self._request("DELETE", f"/bookings/{booking_id}")

    def utilization(self, date_from: str, date_to: str) -> list[dict]:
        return self._request(
            "GET", "/stats/utilization", params={"date_from": date_from, "date_to": date_to}
        )
