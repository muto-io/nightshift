FROM node:25-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash ca-certificates git jq python3 python3-pytest python3-yaml ripgrep \
    && rm -rf /var/lib/apt/lists/*
# Pin for reproducible nights: --build-arg CLAUDE_CODE_VERSION=x.y.z
ARG CLAUDE_CODE_VERSION=latest
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force
RUN useradd --uid 10001 --create-home agent && mkdir -p /workspace /inputs /agent-config
ENV DISABLE_AUTOUPDATER=1
USER agent
WORKDIR /workspace
