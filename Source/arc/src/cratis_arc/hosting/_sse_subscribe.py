# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Admission and wire decoding for an initial SSE subscription."""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from collections.abc import Sequence
from ipaddress import IPv6Address
from typing import Any, NoReturn
from urllib.parse import urlsplit

from starlette.requests import Request

_MAX_INITIAL_SUBSCRIPTION_BYTES = 4 * 1024
_BASE64_WHITESPACE = str.maketrans("", "", " \t\r\n")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_DNS_HOST = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.?")
_NON_ORIGIN_CHARACTERS = re.compile(r"[\s\x00-\x1f,?#\\]")


def trusts_initial_subscription(request: Request, allowed_origins: Sequence[str] | None) -> bool:
    """Mirror the WebSocket-origin trust rule used by Arc on .NET, with the SSE Fetch Metadata check first."""
    origins = request.headers.getlist("origin")
    if not origins:
        return ",".join(request.headers.getlist("sec-fetch-site")).lower() != "cross-site"

    # Use all header values, as in .NET: duplicate Origin (or Host) headers are not a single origin.
    configured = (allowed_origins,) if isinstance(allowed_origins, str) else (allowed_origins or ())
    configured = tuple(entry.strip() for entry in configured if entry is not None)
    if "*" in configured:
        return True
    origin = _normalize_origin(",".join(origins))
    if origin is None:
        return False
    if any(_normalize_origin(entry) == origin for entry in configured):
        return True

    # Trust the ASGI scheme and Host as seen by the app, not raw forwarded headers.
    scheme = "https" if request.scope.get("scheme") == "https" else "http"
    host = ",".join(request.headers.getlist("host")).strip()
    return _normalize_origin(f"{scheme}://{host}") == origin


def _normalize_origin(value: str) -> tuple[str, str, int] | None:
    # urlsplit itself accepts some non-origin inputs and silently drops certain control characters.
    if _NON_ORIGIN_CHARACTERS.search(value):
        return None
    try:
        url = urlsplit(value)
        if url.username is not None or url.path not in ("", "/"):
            return None
        default_port = _DEFAULT_PORTS.get(url.scheme)
        if default_port is None or not url.hostname:
            return None
        port = url.port
        host = _normalize_host(url.hostname, url.netloc)
        if host is None:
            return None
        return url.scheme, host, default_port if port is None else port
    except ValueError:
        return None


def _normalize_host(host: str, authority: str) -> str | None:
    if authority.startswith("["):
        suffix = authority.partition("]")[2]
        if suffix and not suffix.startswith(":"):
            return None
        return IPv6Address(host).compressed.lower()

    # Compare internationalized names in their ASCII form. Avoid IDNA 2003 mappings that can
    # turn distinct domains (such as faß.de and fass.de) into the same origin.
    labels = unicodedata.normalize("NFC", host).lower().split(".")
    ascii_host = ".".join(label if label.isascii() else "xn--" + label.encode("punycode").decode() for label in labels)
    return ascii_host if _DNS_HOST.fullmatch(ascii_host) else None


def initial_subscription_too_large(encoded: str) -> bool:
    """Count encoded bytes for base64url, matching .NET's UTF-16 length even for malformed input."""
    if len(encoded) > _MAX_INITIAL_SUBSCRIPTION_BYTES:
        return True
    return not encoded.isascii() and len(encoded.encode("utf-16-le")) > _MAX_INITIAL_SUBSCRIPTION_BYTES * 2


def decode_initial_subscription(encoded: str) -> Any:
    """Decode UTF-8 JSON using .NET Base64Url's alphabet, optional padding, and canonical trailing bits."""
    token = encoded.translate(_BASE64_WHITESPACE)
    digits = token.rstrip("=%")
    padding = -len(digits) % 4
    if len(token) - len(digits) > padding:
        return None
    try:
        decoded = base64.b64decode(digits + "=" * padding, altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(decoded).decode().rstrip("=") != digits:
            return None
        return json.loads(decoded.decode("utf-8"), parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        # Do not log the payload or parsing error: query arguments can be sensitive.
        return None


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError("Non-finite JSON number")
