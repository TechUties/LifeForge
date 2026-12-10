# Digest-pinned. Packages are installed at build time so container start
# does not fetch from the network. Pip pins are current as of 2026-12-10.
# docker-cli is taken from this Alpine image's repos at build time; a later
# rebuild can move those apk versions. Runtime start does not reinstall them.
FROM python:3-alpine@sha256:bbd1ee7fbacaa4773bb3043ab007801c98685f4b0098083e75e85b5a155e49cb

RUN apk add --no-cache docker-cli docker-cli-compose curl \
    && pip install --no-cache-dir --break-system-packages \
        flask==3.1.3 \
        requests==2.34.2 \
        requests-unixsocket==0.4.1

WORKDIR /app
# The helper stays root: see the comment on helper_index in docker-compose.yml.
CMD ["python", "-B", "-u", "/app/uploader.py"]
