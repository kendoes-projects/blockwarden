FROM python:3.12-slim
# Standard library only. Runs as root inside the container solely so it can open the Docker
# socket; it accepts a handful of requests about the servers Blockwarden runs (see helper.py).
WORKDIR /helper
COPY helper.py /helper/helper.py
ENV PYTHONUNBUFFERED=1
CMD ["python", "-I", "/helper/helper.py"]
