FROM python:3.12-slim

# Node is needed for the Notion MCP server; pre-install the pinned package so first use does not download it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && npm i -g @notionhq/notion-mcp-server@1.9.1

# Hugging Face Spaces runs containers as uid 1000.
RUN useradd -m -u 1000 user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH
WORKDIR /app

COPY pyproject.toml ./
COPY lab ./lab
RUN pip install --no-cache-dir .

COPY app ./app
COPY skills ./skills
COPY data ./data
COPY runs ./runs
RUN mkdir -p /app/out /app/runs/replays && chown -R user:user /app

USER user
EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
