"""Consented Nmap adapter — the platform's only active network scan.

Triple gate before a single packet leaves the host:

1. ``NEXUS_NMAP_ENABLED`` must be a truthy switch (default **off**) —
   checked here and again by the API layer;
2. the request must carry ``authorized: true`` (explicit operator consent,
   audited as ``active_scan``);
3. the target must be a public address (literal IP or hostname resolving
   exclusively to public addresses) — private, loopback, link-local,
   reserved and multicast ranges are refused.

Execution: ``subprocess`` with an argument list (never a shell), a
connect scan (``-sT``), bounded ``--top-ports`` (≤1000), ``--host-timeout``
and a hard subprocess timeout. Output is XML parsed with the stdlib
``xml.etree`` — never ``eval``/``yaml`` on provider output.
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import shutil
import subprocess
from typing import Any
from xml.etree import ElementTree

from .base import AdapterSpec, degraded, guess_target_type, ok
from .http import preflight

DEFAULT_TOP_PORTS = 100
MAX_TOP_PORTS = 1000
SUBPROCESS_TIMEOUT_S = 110
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def parse_nmap_xml(xml_text: str) -> dict[str, Any]:
    """Parse ``nmap -oX -`` output into a bounded, plain dict."""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise ValueError(f"nmap produced unparseable XML ({exc})") from exc
    hosts: list[dict[str, Any]] = []
    open_ports: list[dict[str, Any]] = []
    for host in root.findall("host"):
        addr_el = host.find("address")
        address = addr_el.get("addr") if addr_el is not None else None
        status_el = host.find("status")
        ports_out: list[dict[str, Any]] = []
        for port in host.findall("ports/port"):
            state_el = port.find("state")
            state = state_el.get("state") if state_el is not None else None
            service_el = port.find("service")
            record = {
                "port": int(port.get("portid", 0)),
                "proto": port.get("protocol", "tcp"),
                "state": state,
                "service": service_el.get("name") if service_el is not None else None,
            }
            ports_out.append(record)
            if state == "open":
                open_ports.append({"address": address, **record})
        hosts.append({
            "address": address,
            "state": status_el.get("state") if status_el is not None else None,
            "ports": ports_out[:64],
        })
    return {
        "hosts": hosts[:8],
        "open_ports": open_ports[:256],
        "open_port_count": len(open_ports),
        "command": (root.findtext("command") or "").strip()[:200],
    }


async def _resolve_public(target: str) -> None:
    import socket

    try:
        ipaddress.ip_address(target)
        addresses = {target}
    except ValueError:
        if not _HOSTNAME_RE.match(target) or "." not in target or target.startswith("-"):
            raise ValueError("nmap target must be an IP address or a hostname") from None
        try:
            infos = await asyncio.wait_for(
                asyncio.get_running_loop().getaddrinfo(target, None, type=socket.SOCK_STREAM),
                timeout=5.0,
            )
        except (socket.gaierror, asyncio.TimeoutError, OSError) as exc:
            raise ValueError(f"target host could not be resolved ({type(exc).__name__})") from None
        addresses = {item[4][0] for item in infos}
    if not addresses:
        raise ValueError("target did not resolve")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            raise ValueError("target resolved to an invalid address") from None
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ValueError(
                "refused: scan target resolves to a non-public address "
                "(private/loopback/link-local ranges are out of scope)"
            )


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    if target_type not in {"ip", "domain"}:
        raise ValueError("nmap supports ip and domain targets only")
    if os.getenv("NEXUS_NMAP_ENABLED", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return degraded(SPEC, target, target_type,
                        "active scanning disabled — set NEXUS_NMAP_ENABLED=true")
    nmap = shutil.which("nmap")
    if not nmap:
        return degraded(SPEC, target, target_type, "nmap binary not found on this host")
    await _resolve_public(target)
    try:
        top_ports = int(params.get("ports", DEFAULT_TOP_PORTS))
    except (TypeError, ValueError):
        raise ValueError("params.ports must be an integer") from None
    top_ports = max(1, min(top_ports, MAX_TOP_PORTS))
    cmd = [
        nmap, "-Pn", "-sT", "-T3", "--top-ports", str(top_ports),
        "--max-retries", "1", "--host-timeout", "90s",
        "--max-rtt-timeout", "2s", "-oX", "-", target,
    ]
    try:
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, timeout=SUBPROCESS_TIMEOUT_S,
            text=True, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("nmap scan timed out") from None
    if not (proc.stdout or "").strip():
        stderr = (proc.stderr or "").strip().splitlines()
        detail = stderr[-1][:160] if stderr else f"exit {proc.returncode}"
        raise ValueError(f"nmap produced no output ({detail})")
    parsed = parse_nmap_xml(proc.stdout)
    parsed["top_ports"] = top_ports
    parsed["consent"] = "authorized=true; NEXUS_NMAP_ENABLED=true; public targets only"
    return ok(SPEC, target, target_type, parsed, 0.9)


SPEC = AdapterSpec(
    name="nmap",
    title="Nmap (consented)",
    description="Consented connect-scan of a public target: top ports only, env-gated (NEXUS_NMAP_ENABLED), audited as active_scan.",
    category="active",
    source_id="nmap",
    provider="Nmap Project (local binary)",
    terms="https://nmap.org/book/man.html",
    entity_types=frozenset({"ip", "domain"}),
    env_truthy=("NEXUS_NMAP_ENABLED",),
    run=run,
)
