# Base: the extended image published by ZPascal/claude-code-rootless-sandbox.
# Pinned by tag and digest; Dependabot proposes updates.
FROM ghcr.io/zpascal/claude-code-sandbox:1.1.3-extended@sha256:43110f77ee69f86b99f13e97fd4e36415684e7a411ddf45e30b67c01ee23aa5f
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
