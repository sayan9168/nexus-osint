"""SSRF-preflighted HTTP for Phase 5 adapters.

Every outbound request — including fixed provider APIs — goes through
:func:`safe_get`:

1. scheme must be http/https and a hostname must be present;
2. the hostname is resolved and **every** resolved address must be public
   (no private, loopback, link-local, reserved, multicast or cloud-metadata
   ranges) — the same rule as ``osint_core.collectors.collect_url``;
3. redirects are followed manually (max 3 hops) and **each hop is
   re-preflighted**, so a provider redirect cannot bounce us onto an
   internal address;
4. bodies are streamed and capped at ``max_bytes``;
5. provider 429/Retry-After semantics are surfaced to callers as plain
   status codes — adapters must treat them as rate limits, never retry in a
   loop.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

USER_AGENT = "NEXUS-OSINT/5.0 (+authorized-security-research)"
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_REDIRECTS = 3


class SafeFetchError(Exception):
    """Raised when a request is blocked by preflight or bounds checks."""


def _public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
        return not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    except ValueError:
        return False


async def preflight(url: str) -> set[str]:
    """Resolve ``url``'s host and require every address to be public."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SafeFetchError("only http/https URLs with a hostname are allowed")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(
                parsed.hostname, port, type=socket.SOCK_STREAM
            ),
            timeout=5.0,
        )
    except (socket.gaierror, asyncio.TimeoutError, OSError) as exc:
        raise SafeFetchError(f"host resolution failed ({type(exc).__name__})") from exc
    addresses = {item[4][0] for item in infos}
    if not addresses:
        raise SafeFetchError("host did not resolve")
    if not all(_public_ip(address) for address in addresses):
        raise SafeFetchError("hostname resolves to a non-public address")
    return addresses


@dataclass
class SafeResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes
    url: str

    def json(self) -> Any:
        import json as _json

        return _json.loads(self.content.decode("utf-8", errors="replace"))


async def safe_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    max_bytes: int = 512_000,
    redirects: int = MAX_REDIRECTS,
) -> SafeResponse:
    """Preflighted, bounded GET. Raises SafeFetchError when blocked."""
    current = url
    hop_params = params
    for _hop in range(redirects + 1):
        await preflight(current)
        request_headers = {"User-Agent": USER_AGENT, **(headers or {})}
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                async with client.stream(
                    "GET", current, params=hop_params, headers=request_headers
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            return SafeResponse(
                                status_code=response.status_code,
                                headers={k.lower(): v for k, v in response.headers.items()},
                                content=b"",
                                url=current,
                            )
                        current = urljoin(current, location)
                        hop_params = None  # never replay params across hops
                        continue
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            raise SafeFetchError(
                                f"response exceeds the {max_bytes}-byte bound"
                            )
                    return SafeResponse(
                        status_code=response.status_code,
                        headers={k.lower(): v for k, v in response.headers.items()},
                        content=bytes(body),
                        url=str(response.url),
                    )
        except httpx.TimeoutException as exc:
            raise SafeFetchError("request timed out") from exc
        except httpx.HTTPError as exc:
            raise SafeFetchError(f"transport error ({type(exc).__name__})") from exc
    raise SafeFetchError(f"too many redirects (max {redirects})")


async def safe_post(
    url: str,
    *,
    json: dict[str, Any] | None = None,
    content: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    max_bytes: int = 512_000,
    redirects: int = MAX_REDIRECTS,
) -> SafeResponse:
    """Preflighted, bounded POST (webhooks / integration exports).

    Same trust rules as :func:`safe_get`: every hop (including redirects)
    is re-preflighted, and the body is only replayed across 307/308 —
    301/302/303 responses are returned as-is so a target cannot downgrade
    the method or silently replay the payload elsewhere.
    """
    current = url
    for _hop in range(redirects + 1):
        await preflight(current)
        request_headers = {"User-Agent": USER_AGENT, **(headers or {})}
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                send_kwargs: dict[str, Any] = {"headers": request_headers}
                if content is not None:
                    send_kwargs["content"] = content  # exact bytes (signatures!)
                else:
                    send_kwargs["json"] = json
                async with client.stream("POST", current, **send_kwargs) as response:
                    if response.status_code in (307, 308):
                        location = response.headers.get("location")
                        if not location:
                            return SafeResponse(
                                status_code=response.status_code,
                                headers={k.lower(): v for k, v in response.headers.items()},
                                content=b"",
                                url=current,
                            )
                        current = urljoin(current, location)
                        continue
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            raise SafeFetchError(
                                f"response exceeds the {max_bytes}-byte bound"
                            )
                    return SafeResponse(
                        status_code=response.status_code,
                        headers={k.lower(): v for k, v in response.headers.items()},
                        content=bytes(body),
                        url=str(response.url),
                    )
        except httpx.TimeoutException as exc:
            raise SafeFetchError("request timed out") from exc
        except httpx.HTTPError as exc:
            raise SafeFetchError(f"transport error ({type(exc).__name__})") from exc
    raise SafeFetchError(f"too many redirects (max {redirects})")
