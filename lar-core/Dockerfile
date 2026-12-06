FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS model_fetch
WORKDIR /models
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "huggingface_hub==0.27.1"
ENV HF_HOME=/models/cache
RUN python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id="sentence-transformers/all-MiniLM-L6-v2",
    revision="c9745ed1d9f207416be6d2b49de4de265573626c",
    local_dir="/models/all-MiniLM-L6-v2",
)
PY

FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY lar_migrate /app/lar_migrate
COPY stages /app/stages
COPY routers /app/routers
COPY app.py classify.py identity.py lar_bus.py llm.py redact.py route_check.py route_decide.py secrets.py projector.py dispatcher.py attention_queue.py memory.py namespaces.py persona.py activity.py confidence.py calibrate.py pwa_push.py canary.py capture.py onboard_source.py scheduler.py interrupt.py budget.py circadian.py route_policy.py deepwork.py model_select.py intake.py provenance.py crossref.py envprofile.py location.py place.py export.py artifacts.py correction.py dissent.py urgency.py lar_delegation.py values.py limits.py health.py diagnose.py ritual.py loadshed.py rhythm.py semdiff.py lang.py storage.py backup.py delivery.py witness.py net.py simulate.py prep.py attention.py watch.py bootstrap.py road.py /app/
COPY selfimprove /app/selfimprove
ENV PYTHONPATH=/app
ENV HF_HOME=/models/cache
ENV HF_HUB_OFFLINE=1
ENV TRANSFORMERS_OFFLINE=1
COPY --from=model_fetch /models /models

ENTRYPOINT ["python", "-m", "lar_migrate"]