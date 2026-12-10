# LifeForge workshop sandbox base — unprivileged coding/runtime space.
# No docker.sock. Builds of *custom* images are operator HITL (v2: tighter runtime).
FROM python:3.12-alpine@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612
RUN apk add --no-cache bash curl git jq ca-certificates \
    && adduser -D -u 10001 workshop
WORKDIR /workspace
USER workshop
CMD ["sleep", "infinity"]
