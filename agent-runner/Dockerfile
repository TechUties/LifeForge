FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py policy.py events.py identity_token.py ids.py /app/
ENV PYTHONPATH=/app
ENV LAR_GATE_MODE=enforce
# compose/lar/proxy-env.sh is mounted at /lar/proxy-env.sh. The image does not
# embed a second copy of that frozen wrapper.
ENTRYPOINT ["/lar/proxy-env.sh", "python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8091"]
