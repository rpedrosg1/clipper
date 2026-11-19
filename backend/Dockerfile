# syntax=docker/dockerfile:1.7
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/data/media/models/hf HF_HUB_DISABLE_TELEMETRY=1 ORT_DISABLE_TELEMETRY=1
WORKDIR /srv

# ffmpeg: recording segmenter and clip extraction (Debian package); fonts: text of the clips
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Face detection model for the facecam (YuNet 2023mar, MIT licence, OpenCV Zoo); checked by its hash.
ADD --chmod=644 --checksum=sha256:8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 \
    https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
    /srv/models/face_detection_yunet_2023mar.onnx
RUN chmod 755 /srv/models

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

RUN useradd --system --uid 10001 clipper && mkdir -p /data/media && chown -R clipper /data
USER clipper

EXPOSE 8000
# Behind nginx: trust X-Forwarded-For so the login rate limit sees the real client address.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
