# Ubuntu 24.04 ships Python 3.12, for which pyrealsense2 has arm64 wheels.
FROM ubuntu:24.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libudev1 libusb-1.0-0 python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /venv \
    && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /app
COPY app/ /app/

ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1
CMD ["python", "server.py"]
