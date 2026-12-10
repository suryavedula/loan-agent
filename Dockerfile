FROM python:3.12-slim

# Node 20 (official binary) is needed for the Notion MCP server. Pre-install the pinned package so first
# use does not download it. Keep the version in step with NOTION_MCP_PACKAGE in lab/workspace/notion_mcp.py.
ARG NODE_VERSION=20.18.1
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates xz-utils \
    && arch="$(dpkg --print-architecture)" \
    && case "$arch" in amd64) n=x64 ;; arm64) n=arm64 ;; *) echo "unsupported arch $arch" >&2; exit 1 ;; esac \
    && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${n}.tar.xz" \
       | tar -xJ -C /usr/local --strip-components=1 \
    && apt-get purge -y curl xz-utils && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* \
    && npm i -g @notionhq/notion-mcp-server@1.9.1

# Hugging Face Spaces runs containers as uid 1000.
RUN useradd -m -u 1000 user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH LAB_ROOT=/app
WORKDIR /app

# Editable install keeps the package in /app/lab so it sits next to skills/ and data/ (also see LAB_ROOT).
COPY pyproject.toml ./
COPY lab ./lab
RUN pip install --no-cache-dir -e .

COPY app ./app
COPY skills ./skills
COPY data ./data
COPY runs ./runs
RUN mkdir -p /app/out /app/runs/replays && chown -R user:user /app

USER user
EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
