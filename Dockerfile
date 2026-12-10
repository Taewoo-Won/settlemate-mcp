# SettleMate MCP — Streamable HTTP MCP server (Be My Agent Builder: Git source build)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY settlemate ./settlemate
COPY LICENSE README.md ./

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin settlemate \
    && chown -R settlemate:settlemate /app
USER settlemate

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'), timeout=4).status == 200 else 1)"

# FastMCP runs uvicorn on 0.0.0.0:$PORT, MCP at /mcp, health at /health
CMD ["python", "-m", "settlemate.server"]
