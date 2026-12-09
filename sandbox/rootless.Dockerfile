# Base: the extended image published by ZPascal/claude-code-rootless-sandbox.
# Pinned by tag and digest; Dependabot proposes updates.
FROM ghcr.io/zpascal/claude-code-sandbox:1.2.0-extended@sha256:64983912dcd64359304f52367d724c848fabd8c77d079278f0d6ca5658d1e339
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
