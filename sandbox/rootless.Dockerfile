# BASE is built from the vendored .claude-sandbox/Dockerfile.extended (see build.sh).
ARG BASE=claude-code-sandbox:extended
FROM ${BASE}
USER root
ARG CLAUDE_CODE_VERSION=latest
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force \
    && python3 -m pip install --break-system-packages pytest PyYAML \
    && mkdir -p /workspace /inputs /agent-config
ENV DISABLE_AUTOUPDATER=1
ENTRYPOINT []
CMD ["bash"]
USER 10001:10001
WORKDIR /workspace
