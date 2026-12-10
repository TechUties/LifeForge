FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498

RUN apk add --no-cache python3 py3-pip && \
    pip install --break-system-packages mcp-server-fetch==2026.12.5 && \
    npm install -g supergateway@4.4.0

EXPOSE 3002

CMD ["npx", "supergateway", \
     "--stdio", "python3 -m mcp_server_fetch", \
     "--port", "3002"]
