FROM python:3.11-slim

# Install Docker CLI so the container can query logs and trigger postmap via mailcow's docker compose
RUN apt-get update && apt-get install -y docker.io && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY auto_discard.py .
RUN chmod +x auto_discard.py

CMD ["python3", "-u", "auto_discard.py"]
