from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from typing import Any, Protocol
from urllib import error, request


class GetgemsError(RuntimeError):
    """Base error for Getgems CLI."""


class ApiResponseError(GetgemsError):
    """Raised when the API returns an unsuccessful response."""


class Transport(Protocol):
    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, Any]]:
        """Perform a JSON request."""


class RetryableRequestError(GetgemsError):
    """Raised for timeouts and 5xx responses where the request can be retried."""


class JsonTransport:
    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, Any]]:
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")

        req = request.Request(url=url, method=method, headers=headers, data=data)
        try:
            with request.urlopen(req, timeout=timeout) as response:
                payload = response.read().decode("utf-8")
                status = response.status
        except error.HTTPError as exc:
            payload = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            if status >= 500:
                raise RetryableRequestError(
                    f"HTTP {status} from Getgems: {payload}"
                ) from exc
        except (error.URLError, TimeoutError, socket.timeout) as exc:
            raise RetryableRequestError(f"Network error calling Getgems: {exc}") from exc

        try:
            json_payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise GetgemsError(f"Non-JSON response. HTTP {status}: {payload}") from exc

        return status, json_payload


@dataclass(slots=True)
class GetgemsClient:
    host: str
    collection_address: str
    authorization: str
    transport: Transport | None = None

    def __post_init__(self) -> None:
        self.host = self.host.rstrip("/")
        self.transport = self.transport or JsonTransport()

    @property
    def base_url(self) -> str:
        return f"{self.host}/public-api/minting/{self.collection_address}"

    @property
    def headers(self) -> dict[str, str]:
        return {
            "accept": "application/json",
            "authorization": self.authorization,
            "content-type": "application/json",
        }

    def wallet_balance(self) -> dict[str, Any]:
        return self._request("GET", f"{self.base_url}/wallet-balance")

    def mint(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", self.base_url, body=payload)

    def status(self, request_id: str) -> dict[str, Any]:
        return self._request("GET", f"{self.base_url}/{request_id}")

    def _request(
        self, method: str, url: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        assert self.transport is not None
        status, payload = self.transport.request_json(
            method, url, headers=self.headers, body=body
        )
        if status >= 500:
            raise RetryableRequestError(
                f"HTTP {status} from Getgems: {json.dumps(payload, ensure_ascii=True)}"
            )
        if status >= 400:
            raise ApiResponseError(
                f"HTTP {status}: {json.dumps(payload, ensure_ascii=True)}"
            )
        if payload.get("success") is False:
            raise ApiResponseError(json.dumps(payload, ensure_ascii=True))
        return payload.get("response", payload)
