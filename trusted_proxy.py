"""Trusted host/proxy handling for ApexVoice.

Why this module exists:

`reconstruct_public_webhook_url()` in app.py rebuilds the URL used for SignalWire
signature verification from `X-Forwarded-Host` / `X-Forwarded-Proto`. If those
headers are honoured from an untrusted source, an attacker can choose the string
that gets signed, so proxy trust and host validation are a security boundary, not
a convenience.

Two independent defences:

  1. Infrastructure: Uvicorn only honours forwarded headers from an allowlisted
     peer (`--forwarded-allow-ips 172.17.0.1`), i.e. the Docker bridge where
     cloudflared connects from.
  2. Application: even a valid proxy peer can be asked to pass an arbitrary
     `Host` header (Cloudflare forwards what the request asked for, and the
     origin can be reached directly on the loopback port). So the reconstructed
     host is checked against an explicit allowlist before it is used.

This is defence in depth: either control alone would be a single point of failure.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

# Hosts that may legitimately appear in a signed webhook URL.
DEFAULT_ALLOWED_HOSTS = (
    "apex.harbourandmain.com",
    "apex-staging.harbourandmain.com",
    "127.0.0.1:8100",
    "localhost:8100",
)


def allowed_hosts() -> set[str]:
    """Configured allowlist, plus the hostname of PUBLIC_URL when set."""
    hosts = {h.strip().lower() for h in DEFAULT_ALLOWED_HOSTS}
    extra = os.getenv("APEX_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        item = item.strip().lower()
        if item:
            hosts.add(item)
    public = os.getenv("PUBLIC_URL", "").strip()
    if public:
        host = urlsplit(public).netloc.lower()
        if host:
            hosts.add(host)
    return hosts


def host_is_trusted(host: str | None) -> bool:
    """True only for an allowlisted host, ignoring port and a trailing slash."""
    if not host:
        return False
    candidate = host.split(",")[0].strip().lower().rstrip("/")
    if not candidate:
        return False
    # Strip a port for comparison against bare hostnames, but keep it for entries
    # that deliberately include one (localhost:8100 style).
    bare = candidate.rsplit(":", 1)[0] if candidate.count(":") == 1 else candidate
    allow = allowed_hosts()
    return candidate in allow or bare in allow


def safe_public_webhook_url(
    request_url: str,
    headers: dict[str, str],
    fallback_public_url: str = "",
) -> str:
    """Reconstruct the webhook URL without trusting attacker-controlled headers.

    Order of preference:
      1. The configured PUBLIC_URL path, when the forwarded host is not trusted.
      2. The forwarded host, only when it is allowlisted.
      3. The original request URL unchanged.
    """
    norm = {k.lower(): v for k, v in (headers or {}).items()}
    proto = (norm.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    host = (norm.get("x-forwarded-host") or norm.get("host") or "").split(",")[0].strip()

    parsed = urlsplit(request_url)
    path_and_query = parsed.path + (f"?{parsed.query}" if parsed.query else "")

    if host and host_is_trusted(host):
        scheme = proto if proto in ("http", "https") else (parsed.scheme or "https")
        return f"{scheme}://{host}{path_and_query}"

    if fallback_public_url:
        base = urlsplit(fallback_public_url)
        if base.netloc:
            return f"{base.scheme}://{base.netloc}{path_and_query}"

    return request_url
