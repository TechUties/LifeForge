# LifeForge workshop sandbox base — unprivileged coding/runtime space.
# No docker.sock. Builds of *custom* images are operator HITL (v2: tighter runtime).
FROM python:3.12-alpine
RUN apk add --no-cache bash curl git jq ca-certificates \
    && adduser -D -u 10001 workshop
WORKDIR /workspace
USER workshop
CMD ["sleep", "infinity"]
