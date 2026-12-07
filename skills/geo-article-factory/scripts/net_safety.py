#!/usr/bin/env python3
"""Shared SSRF-safe HTTP validation & redirect-checked urllib opener."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse
import urllib.error
import urllib.request


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_http_url(url: str, allow_private: bool = False) -> str:
    """Validate scheme and resolved IP addresses to prevent SSRF to private/link-local targets."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Disallowed URL scheme '{parsed.scheme}' in '{url}'")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"Missing hostname in URL '{url}'")

    if allow_private:
        return url

    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise ValueError(f"Blocked private/local host '{host}' (pass --allow-private-network to override)")

    # Direct IP literal check first (works even offline without DNS)
    try:
        ip_lit = ipaddress.ip_address(host)
    except ValueError:
        ip_lit = None
    if ip_lit is not None:
        if _is_disallowed_ip(ip_lit):
            raise ValueError(f"Blocked private/link-local IP '{host}' (pass --allow-private-network to override)")
        return url

    # Resolve DNS and check every returned IP
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Let caller's HTTP client surface DNS failure cleanly
        return url

    for info in infos:
        addr = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            continue
        if _is_disallowed_ip(ip_obj):
            raise ValueError(f"Blocked host '{host}' resolving to private/link-local IP '{ip_obj}' (pass --allow-private-network to override)")
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private: bool = False) -> None:
        super().__init__()
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        validate_http_url(target, allow_private=self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, target)


def build_safe_opener(allow_private: bool = False) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_SafeRedirectHandler(allow_private=allow_private))


def safe_urlopen(req: urllib.request.Request, timeout: int = 15, allow_private: bool = False):
    validate_http_url(req.full_url, allow_private=allow_private)
    opener = build_safe_opener(allow_private=allow_private)
    return opener.open(req, timeout=timeout)
