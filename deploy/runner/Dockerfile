FROM node:lts-bookworm-slim
ARG CODEX_VERSION
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates git \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g "@openai/codex@${CODEX_VERSION}" \
 && mkdir /codex && chown node /codex
COPY deploy/runner/requirements.toml /etc/codex/requirements.toml
COPY runner/runner.py /app/runner.py
ENV CODEX_HOME=/codex HOME=/tmp PYTHONUNBUFFERED=1
USER node
WORKDIR /tmp
CMD ["python3", "/app/runner.py"]
