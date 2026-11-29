"""Trusted-proxy regression tests.

These exist because the vulnerability regressed once already: a fix applied to a
running container was never committed, so the next deploy silently reintroduced
`--forwarded-allow-ips "*"` and the app-level validation disappeared.

The invariant: a caller must never be able to choose the host that is used to
verify a webhook signature.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from trusted_proxy import allowed_hosts, host_is_trusted, safe_public_webhook_url

PUBLIC = "https://apex-staging.harbourandmain.com"
REQ = "http://127.0.0.1:8000/webhooks/signalwire/voice"


class TestHostValidation:
    def test_known_production_host_is_trusted(self):
        assert host_is_trusted("apex.harbourandmain.com")

    def test_known_staging_host_is_trusted(self):
        assert host_is_trusted("apex-staging.harbourandmain.com")

    def test_unknown_host_is_not_trusted(self):
        assert not host_is_trusted("evil.example.com")

    def test_attacker_subdomain_is_not_trusted(self):
        # A suffix match would be a classic bypass.
        assert not host_is_trusted("apex-staging.harbourandmain.com.evil.com")

    def test_empty_and_none_are_not_trusted(self):
        assert not host_is_trusted("")
        assert not host_is_trusted(None)

    def test_port_is_tolerated_for_known_host(self):
        assert host_is_trusted("apex-staging.harbourandmain.com:443")

    def test_env_extension_is_honoured(self, monkeypatch):
        monkeypatch.setenv("APEX_ALLOWED_HOSTS", "extra.example.com")
        assert host_is_trusted("extra.example.com")

    def test_public_url_host_is_allowed(self, monkeypatch):
        monkeypatch.setenv("PUBLIC_URL", "https://public.example.com")
        assert "public.example.com" in allowed_hosts()


class TestWebhookUrlReconstruction:
    def test_forged_host_falls_back_to_public_url(self):
        url = safe_public_webhook_url(
            REQ, {"x-forwarded-host": "evil.example.com", "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert url == f"{PUBLIC}/webhooks/signalwire/voice"
        assert "evil" not in url

    def test_forged_host_and_proto_cannot_downgrade_to_http(self):
        url = safe_public_webhook_url(
            REQ, {"x-forwarded-host": "evil.example.com", "x-forwarded-proto": "http"},
            PUBLIC,
        )
        assert url.startswith("https://")
        assert "evil" not in url

    def test_comma_list_attack_takes_the_real_host(self):
        url = safe_public_webhook_url(
            REQ,
            {"x-forwarded-host": "evil.example.com, apex-staging.harbourandmain.com",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert "evil" not in url

    def test_legitimate_host_is_preserved(self):
        url = safe_public_webhook_url(
            REQ,
            {"x-forwarded-host": "apex-staging.harbourandmain.com",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert url == f"{PUBLIC}/webhooks/signalwire/voice"

    def test_no_headers_uses_public_url(self):
        url = safe_public_webhook_url(REQ, {}, PUBLIC)
        assert url == f"{PUBLIC}/webhooks/signalwire/voice"

    def test_query_string_is_preserved(self):
        url = safe_public_webhook_url(
            "http://x/webhooks/signalwire/voice?CallSid=abc&foo=1",
            {"x-forwarded-host": "apex-staging.harbourandmain.com",
             "x-forwarded-proto": "https"},
            PUBLIC,
        )
        assert "CallSid=abc" in url and "foo=1" in url

    def test_no_public_url_and_untrusted_host_returns_request_url(self):
        url = safe_public_webhook_url(REQ, {"x-forwarded-host": "evil.example.com"}, "")
        assert "evil" not in url


class TestProxyTrustConfiguration:
    def test_dockerfile_does_not_trust_all_proxies(self):
        """The wildcard is what made the header spoofing exploitable."""
        dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
        text = dockerfile.read_text()
        assert '--forwarded-allow-ips", "*"' not in text
        assert '--forwarded-allow-ips "*"' not in text

    def test_dockerfile_trusts_the_measured_docker_bridge(self):
        text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        assert "172.17.0.1" in text

    def test_app_uses_validated_reconstruction_for_webhooks(self):
        app = (Path(__file__).resolve().parents[1] / "app.py").read_text()
        # No webhook may call the raw reconstruction helper.
        assert "pub_url = reconstruct_public_webhook_url(" not in app
        assert "safe_public_webhook_url(" in app


class TestBuildProvenance:
    def test_health_reports_build_block(self):
        """A rollback verification command reads this; its absence raises KeyError."""
        app = (Path(__file__).resolve().parents[1] / "app.py").read_text()
        assert '"build": {' in app
        for key in ("commit", "commit_short", "branch", "built_at"):
            assert f'"{key}"' in app

    def test_dockerfile_accepts_provenance_args(self):
        text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        for arg in ("GIT_COMMIT", "GIT_COMMIT_SHORT", "GIT_BRANCH", "BUILD_TIME"):
            assert f"ARG {arg}" in text
        assert "org.opencontainers.image.revision" in text
