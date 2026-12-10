# Digest-pinned. docker-cli is baked in so start does not apk-add on every boot.
FROM python:3-alpine@sha256:bbd1ee7fbacaa4773bb3043ab007801c98685f4b0098083e75e85b5a155e49cb

RUN apk add --no-cache docker-cli

WORKDIR /app
CMD ["python", "-u", "/app/rotator.py"]
