"""The trusted-proxy boundary must not be defeated by a container env override.

Two reviews disagreed about the login throttle. Both were right about their own
evidence:

- Reading the code, the peer allowlist is correct: the Dockerfile sets
  `APEX_FORWARDED_ALLOW_IPS=172.17.0.1`, the Docker bridge where cloudflared
  connects, so only that peer's `X-Forwarded-For` is honoured.
- Testing the deployment, the limit still collapsed into one shared bucket.

The cause was the deploy, not the code: the running container had been started with
`-e APEX_FORWARDED_ALLOW_IPS=127.0.0.1`, which overrides the image ENV. Uvicorn then
distrusts the bridge peer, every request keeps `request.client.host = 172.17.0.1`,
and the per-address allowance becomes global.

These tests pin the invariant so the two cannot silently diverge again.
"""
import re
from pathlib import Path

ROOT = Path(__file__).parent


def _dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_image_default_trusts_the_docker_bridge_not_a_wildcard():
    text = _dockerfile()
    env_values = re.findall(r'ENV APEX_FORWARDED_ALLOW_IPS="?([^"\n]+)"?', text)
    assert env_values, "the image must set APEX_FORWARDED_ALLOW_IPS explicitly"
    for value in env_values:
        peers = [p.strip() for p in value.split(",") if p.strip()]
        assert "*" not in peers, "a wildcard would let any client choose the signed URL"
        # cloudflared reaches the container over the Docker bridge, so that peer must
        # be trusted; listing extra loopback peers alongside it is harmless.
        assert "172.17.0.1" in peers, (
            f"the bridge gateway must be trusted or every client collapses to one "
            f"address; found {value!r}")
        assert peers != ["127.0.0.1"], (
            "trusting only container loopback collapses every client to one address")


def test_uvicorn_uses_the_configured_peer_without_a_wildcard_fallback():
    cmd = _dockerfile()
    match = re.search(r'CMD \[.*?forwarded-allow-ips.*?\]', cmd, re.S)
    assert match, "the container command must pass --forwarded-allow-ips"
    command = match.group(0)
    assert "--proxy-headers" in command
    assert '"*"' not in command and "'*'" not in command
    # The default fallback inside the command must match the safe ENV value.
    assert "172.17.0.1" in command


def test_deployment_doc_does_not_advertise_a_wildcard():
    doc = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "--forwarded-allow-ips *" not in doc, (
        "the doc previously advertised a wildcard, which is the opposite of the code")
    assert "172.17.0.1" in doc, "the doc should name the peer the image actually trusts"
