FROM python:3.11-slim AS bridge

RUN apt-get update && apt-get install -y --no-install-recommends \
    libserialport0 \
  && rm -rf /var/lib/apt/lists/*

# Serial group — lets container access /dev/ttyUSB0 without root
# Run `sudo usermod -aG dialout $USER` on the host too
RUN groupadd -g 20 dialout_compat || true

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bridge.py .
CMD ["python", "-u", "bridge.py"]

# bridge/requirements.txt:
#   pyserial==3.*
#   pyserial-asyncio==0.6
#   websockets==12.*
