FROM python:3.10-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates tzdata openssh-client && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir https://download.pytorch.org/whl/cpu/torch-2.5.1%2Bcpu-cp310-cp310-linux_x86_64.whl
RUN pip install --no-cache-dir transformers==4.46.3 yfinance==1.8.0 tzdata==2026.6
RUN useradd --create-home --shell /usr/sbin/nologin collector

ENV PYTHONUNBUFFERED=1 GIT_TERMINAL_PROMPT=0
COPY github_known_hosts /etc/ssh/ssh_known_hosts
COPY collect.py /opt/collector/collect.py
USER collector
ENTRYPOINT ["python", "/opt/collector/collect.py"]
