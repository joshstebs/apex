FROM python:3.12-slim

# Call state must survive a container restart. Without a mounted volume at
# DB_PATH, SQLite data disappears on redeploy, and MTProto-less setups silently
# lose every stored message.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/voice_agents.db \
    PORT=8000

# Build metadata: the commit this image was built from, so a running container can
# be traced to source. Pass with --build-arg when building.
ARG GIT_COMMIT=unknown
ARG GIT_BRANCH=unknown
ARG BUILD_TIME=unknown
LABEL org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.ref.name="${GIT_BRANCH}" \
      org.opencontainers.image.created="${BUILD_TIME}" \
      org.opencontainers.image.title="ApexVoice" \
      org.opencontainers.image.source="https://github.com/joshstebs/apex"

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Writable state directory for the SQLite fallback and local TTS clips.
RUN mkdir -p /data && useradd --create-home --uid 10001 apex \
    && chown -R apex:apex /app /data
USER apex

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

# Trusted proxy: only these peers may set X-Forwarded-For / X-Forwarded-Host /
# X-Forwarded-Proto. Those headers feed the public URL used to verify SignalWire
# webhook signatures and the client address used by the login throttle, so a
# wildcard would let any caller choose either.
#
# The default is the Docker bridge gateway, because that is where the tunnel
# actually arrives from: the container is published on the host's 127.0.0.1, so
# cloudflared connects through the bridge (172.17.0.1), not container loopback. A
# default of 127.0.0.1 would distrust every proxied request and collapse all
# clients onto one address, which makes the per-address login limit useless.
# Trusted proxy boundary. This is deployment-specific, so it is configuration with
# a safe default rather than a constant baked into the image:
#   - default covers the measured path on arm-free-1 (cloudflared -> Docker bridge
#     -> container, peer 172.17.0.1)
#   - loopback is included so a proxy sidecar in the same pod/namespace works
#   - a compose network, rootless Docker or remote proxy sets APEX_FORWARDED_ALLOW_IPS
#     to its own peer address; nothing else needs to change
# Overriding with a wider range (or "*") re-opens header spoofing, so the app-level
# check in trusted_proxy.py stays in place regardless of this value.
ENV APEX_FORWARDED_ALLOW_IPS="172.17.0.1,127.0.0.1"

CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"${APEX_FORWARDED_ALLOW_IPS:-172.17.0.1,127.0.0.1}\""]

# ^ single CMD: different proxy layouts override APEX_FORWARDED_ALLOW_IPS only.
