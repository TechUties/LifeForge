FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498

RUN npm install -g @modelcontextprotocol/server-memory@2.2.3 supergateway@4.4.0

RUN mkdir -p /data

ENV MEMORY_FILE_PATH=/data/memory.json

EXPOSE 3003

CMD ["npx", "supergateway", \
     "--stdio", "npx @modelcontextprotocol/server-memory", \
     "--port", "3003"]
