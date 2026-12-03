"""Trusted-proxy and webhook host validation tests.

These guard a real, proven defect: the deployed build accepted a webhook whose
signature was computed for an attacker-chosen host.

Two rules are tested here, and they pull in opposite directions:

  1. A forwarded host must never be honoured unless allowlisted.
  2. A direct request with no forwarded host must keep working exactly as before,
     because local callers, the Starlette test client and same-origin calls all
     rely on the request URL as-is.

Getting only the first right breaks every existing webhook test; getting only the
second right leaves the vulnerability open. Both are asserted.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from trusted_proxy import (
    allowed_hosts,
    host_is_trusted,
    safe_public_webhook_url,
)

PUBLIC = "https://apex-staging.harbourandmain.com"
REQ_LOCAL = "http://testserver/webhooks/signalwire/voice"
REQ_PUBLIC = "https://apex-staging.harbourandmain.com/webhooks/signalwire/voice"


class TestForwardedHostRejection:
    """A forwarded host is attacker-controlled and must be allowlisted."""

    def test_forged_forwarded_host_is_replaced_by_public_url(self):
        url = safe_public_webhook_url(
            REQ_LOCAL,
            {"x-forwarded-host": "attacker.example", "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert url == f"{PUBLIC}/webhooks/signalwire/voice"
        assert "attacker" not in url

    def test_forged_host_cannot_force_http(self):
        url = safe_public_webhook_url(
            REQ_LOCAL,
            {"x-forwarded-host": "attacker.example", "x-forwarded-proto": "http"},
            PUBLIC,
        )
        assert url.startswith("https://")
        assert "attacker" not in url

    def test_comma_list_attack(self):
        url = safe_public_webhook_url(
            REQ_LOCAL,
            {"x-forwarded-host": "attacker.example, " + "apex-staging.harbourandmain.com",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert "attacker" not in url

    def test_suffix_bypass_rejected(self):
        url = safe_public_webhook_url(
            REQ_LOCAL,
            {"x-forwarded-host": "apex-staging.harbourandmain.com.attacker.example",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert "attacker" not in url

    def test_forged_host_without_public_url_falls_back_to_request(self):
        url = safe_public_webhook_url(
            REQ_LOCAL, {"x-forwarded-host": "attacker.example"}, ""
        )
        assert "attacker" not in url

    def test_legitimate_forwarded_host_is_preserved(self):
        url = safe_public_webhook_url(
            REQ_LOCAL,
            {"x-forwarded-host": "apex-staging.harbourandmain.com",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert url == f"{PUBLIC}/webhooks/signalwire/voice"


class TestDirectRequestBehaviour:
    """No forwarded host means the request URL is authoritative. Must not change."""

    def test_local_request_url_is_unchanged(self):
        assert safe_public_webhook_url(REQ_LOCAL, {}, PUBLIC) == REQ_LOCAL

    def test_local_request_with_host_header_only_is_unchanged(self):
        assert safe_public_webhook_url(REQ_LOCAL, {"host": "testserver"}, PUBLIC) == REQ_LOCAL

    def test_public_request_url_is_unchanged(self):
        assert safe_public_webhook_url(REQ_PUBLIC, {}, PUBLIC) == REQ_PUBLIC

    def test_query_string_preserved_for_direct_request(self):
        url = safe_public_webhook_url(REQ_LOCAL + "?CallSid=abc&x=1", {}, PUBLIC)
        assert url.endswith("?CallSid=abc&x=1")

    def test_query_string_preserved_when_host_rewritten(self):
        url = safe_public_webhook_url(
            REQ_LOCAL + "?CallSid=abc&x=1",
            {"x-forwarded-host": "attacker.example", "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert "CallSid=abc" in url and "x=1" in url
        assert "attacker" not in url


class TestHostAllowlist:
    def test_production_hosts_allowed(self):
        assert host_is_trusted("apex.harbourandmain.com")
        assert host_is_trusted("apex-staging.harbourandmain.com")

    def test_unknown_host_rejected(self):
        assert not host_is_trusted("attacker.example")
        assert not host_is_trusted("")

    def test_port_tolerated_for_bare_entry(self):
        assert host_is_trusted("apex-staging.harbourandmain.com:443")

    def test_configured_extra_host_is_allowed(self, monkeypatch):
        """Deployment-specific hosts come from config, not code edits."""
        monkeypatch.setenv("APEX_ALLOWED_HOSTS", "voice.example.internal,10.0.0.5:8080")
        assert host_is_trusted("voice.example.internal")
        assert host_is_trusted("10.0.0.5:8080")

    def test_public_url_host_is_allowed(self, monkeypatch):
        monkeypatch.setenv("PUBLIC_URL", "https://configured.example.com")
        assert "configured.example.com" in allowed_hosts()


class TestDeploymentConfigurability:
    """The proxy peer differs per deployment and must not be baked in."""

    def test_dockerfile_proxy_setting_is_overridable(self):
        text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        # The value must come from an env var with a default, not a literal in CMD.
        assert "APEX_FORWARDED_ALLOW_IPS" in text
        assert '--forwarded-allow-ips", "*"' not in text
        assert '--forwarded-allow-ips "*"' not in text

    def test_no_hardcoded_bridge_only(self):
        """Loopback is included so a sidecar proxy or local check still works."""
        text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        assert "172.17.0.1" in text and "127.0.0.1" in text

    def test_all_webhook_routes_use_validated_helper(self):
        app = (Path(__file__).resolve().parents[1] / "app.py").read_text()
        assert "pub_url = reconstruct_public_webhook_url(" not in app
        # Every webhook route that verifies a signature uses the validated call.
        assert app.count("safe_public_webhook_url(str(request.url)") >= 3
