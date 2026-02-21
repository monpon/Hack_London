FROM python:3.11-slim AS vision

# OpenCV needs these system libs for V4L2 camera access
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 libsm6 libxrender1 libxext6 libgl1 \
    v4l-utils \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY tracker.py .
CMD ["python", "-u", "tracker.py"]

# vision/requirements.txt:
#   opencv-python-headless==4.9.*
#   mediapipe==0.10.*
#   websockets==12.*
