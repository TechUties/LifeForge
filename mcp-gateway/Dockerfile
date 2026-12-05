FROM python:3.12-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# Pre-install AFFiNE MCP server to avoid fetching packages at runtime.
RUN npm install -g affine-mcp-server

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py /app/app.py
COPY personal_os.py /app/personal_os.py
COPY lar_registry.py lar_policy.py lar_proposals.py lar_gate.py lar_identity.py lar_memory.py lar_connectors.py lar_bus.py lar_failure.py lar_audience.py lar_delegation.py /app/
COPY n8n_node_types.json /app/n8n_node_types.json

ENV PYTHONUNBUFFERED=1
EXPOSE 9002

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9002"]
