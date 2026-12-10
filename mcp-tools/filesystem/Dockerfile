FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498

RUN npm install -g @modelcontextprotocol/server-filesystem@2.4.2 supergateway@4.4.0

RUN mkdir -p /shared

EXPOSE 3001

CMD ["npx", "supergateway", \
     "--stdio", "npx @modelcontextprotocol/server-filesystem /shared", \
     "--port", "3001"]
