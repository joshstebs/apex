FROM python:3.12-slim

ARG GIT_COMMIT=unknown
ARG GIT_COMMIT_SHORT=unknown
ARG GIT_BRANCH=unknown
ARG BUILD_TIME=unknown
LABEL org.opencontainers.image.title="ApexVoice" \
      org.opencontainers.image.revision=$GIT_COMMIT \
      org.opencontainers.image.version=$GIT_COMMIT_SHORT \
      org.opencontainers.image.ref.name=$GIT_BRANCH \
      org.opencontainers.image.created=$BUILD_TIME

# Call state must survive a container restart. Without a mounted volume at
# DB_PATH, SQLite data disappears on redeploy, and MTProto-less setups silently
# lose every stored message.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/voice_agents.db \
    PORT=8000

ARG GIT_COMMIT=unknown
ARG GIT_COMMIT_SHORT=unknown
ARG GIT_BRANCH=unknown
ARG BUILD_TIME=unknown
ENV GIT_COMMIT=$GIT_COMMIT \
    GIT_COMMIT_SHORT=$GIT_COMMIT_SHORT \
    GIT_BRANCH=$GIT_BRANCH \
    BUILD_TIME=$BUILD_TIME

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

# Trust forwarded headers only from the Docker bridge, which is where cloudflared
# connects from (verified: container logs show 172.17.0.1). "*" let any client set
# X-Forwarded-Host, and that value is used to rebuild the URL checked by webhook
# signature verification. Override with APEX_FORWARDED_ALLOW_IPS if the proxy moves.
ENV APEX_FORWARDED_ALLOW_IPS="172.17.0.1,127.0.0.1"

CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"${APEX_FORWARDED_ALLOW_IPS:-172.17.0.1,127.0.0.1}\""]
