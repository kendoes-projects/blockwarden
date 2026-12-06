FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
# Runs as an ordinary user. Compose and the Unraid installer pick the user that owns the Minecraft files.
USER 1000:1000
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8787/healthz',timeout=4)"
# app.hub signs people in and starts one copy of the panel (app.main) per Minecraft server
CMD ["python", "-m", "uvicorn", "app.hub:app", "--host", "0.0.0.0", "--port", "8787", "--no-server-header"]
