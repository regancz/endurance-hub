FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY endurance_hub ./endurance_hub
COPY skill ./skill
COPY ownership.yaml config.example.json ./

RUN pip install --no-cache-dir ".[garmin,mcp,zwift]"

VOLUME ["/data"]
EXPOSE 8787

# Run from the volume so a relative "db" path in config.json lands in /data.
WORKDIR /data

ENV ENDURANCE_HUB_CONFIG=/data/config.json \
    ENDURANCE_HUB_OWNERSHIP=/app/ownership.yaml

# Put config.json in ./data and point its "db" at /data/endurance-hub.db.
ENTRYPOINT ["endurance", "--config", "/data/config.json", "--ownership", "/app/ownership.yaml"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8787"]
