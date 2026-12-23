FROM python:3.12-slim

# Pull in OS security updates published since the base image was built.
# Docker caches this layer: build with --pull --no-cache to refresh it.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Secrets are never baked in — pass them at runtime:
#   docker run --env-file .env <image>
# or via docker-compose environment / secrets.

ENV PYTHONUNBUFFERED=1

CMD ["python", "bot.py"]
