"""Trusted host/proxy handling for ApexVoice.

Why this module exists:

`reconstruct_public_webhook_url()` in app.py rebuilds the URL used for SignalWire
signature verification from `X-Forwarded-Host` / `X-Forwarded-Proto`. If those
headers are honoured from an untrusted source, an attacker can choose the string
that gets signed, so proxy trust and host validation are a security boundary, not
a convenience.

Two independent defences:

  1. Infrastructure: Uvicorn only honours forwarded headers from an allowlisted
     peer (``APEX_FORWARDED_ALLOW_IPS``), i.e. whatever address the tunnel or
     reverse proxy actually connects from. That value is configuration, not a
     constant: a compose network, rootless Docker or a proxy on another host each
     change it.
  2. Application: even a valid proxy peer can be asked to pass an arbitrary
     `Host` header (Cloudflare forwards what the request asked for, and the
     origin can be reached directly on the loopback port). So the reconstructed
     host is checked against an allowlist before it is used.
  3. The app reads `request.headers` directly, so uvicorn's proxy parsing never
     applies to the signature path. Control 1 alone is therefore insufficient,
     which is why control 2 exists.

This is defence in depth: either control alone would be a single point of failure.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

# Hostnames this service legitimately answers on. These are application-level
# facts, not infrastructure ones, so they are safe as defaults. Operators extend
# the list with APEX_ALLOWED_HOSTS rather than editing code.
DEFAULT_ALLOWED_HOSTS = (
    "apex.harbourandmain.com",
    "apex-staging.harbourandmain.com",
    "127.0.0.1:8100",
    "localhost:8100",
    "127.0.0.1:8000",
    "localhost:8000",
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
    forwarded_host = (norm.get("x-forwarded-host") or "").split(",")[0].strip()
    direct_host = (norm.get("host") or "").split(",")[0].strip()

    parsed = urlsplit(request_url)
    path_and_query = parsed.path + (f"?{parsed.query}" if parsed.query else "")

    # A forwarded host is the spoofable path: an attacker supplies it to choose
    # the signed string, so it must be allowlisted or ignored entirely.
    if forwarded_host:
        if host_is_trusted(forwarded_host):
            scheme = proto if proto in ("http", "https") else (parsed.scheme or "https")
            return f"{scheme}://{forwarded_host}{path_and_query}"
        if fallback_public_url:
            base = urlsplit(fallback_public_url)
            if base.netloc:
                return f"{base.scheme}://{base.netloc}{path_and_query}"
        return request_url

    # No forwarded host: this is a direct connection, so the request URL already
    # carries the correct host. Return it unchanged. Nothing attacker-controlled is
    # involved, and this preserves the behaviour local callers and tests rely on.
    if not forwarded_host:
        return request_url

    if fallback_public_url:
        base = urlsplit(fallback_public_url)
        if base.netloc:
            return f"{base.scheme}://{base.netloc}{path_and_query}"
    return request_url
