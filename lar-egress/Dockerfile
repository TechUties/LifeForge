FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app
RUN pip install --no-cache-dir pyyaml==6.0.2
COPY policy.py events.py proxy.py detect.py /app/
EXPOSE 3128
ENTRYPOINT ["python", "/app/proxy.py"]
