FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/data/media/models/hf HF_HUB_DISABLE_TELEMETRY=1 ORT_DISABLE_TELEMETRY=1
WORKDIR /srv

# ffmpeg: recording segmenter and clip extraction (Debian package); fonts: text of the clips
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

RUN useradd --system --uid 10001 clipper && mkdir -p /data/media && chown -R clipper /data
USER clipper

EXPOSE 8000
# Behind nginx: trust X-Forwarded-For so the login rate limit sees the real client address.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
