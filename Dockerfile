FROM python:3.13-alpine

# tzdata makes TZ work for log timestamps and expiry dates.
RUN apk add --no-cache tzdata

ARG VERSION=dev
ENV APP_VERSION=${VERSION} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY mailcow_auto_discard/ ./mailcow_auto_discard/

# Healthy while the postfix log is being followed and the transport map updates succeed.
# Checked every 5 minutes; every 30 seconds during the first 5 minutes after start.
HEALTHCHECK --interval=5m --timeout=10s --start-period=5m --start-interval=30s --retries=2 \
    CMD ["python", "-m", "mailcow_auto_discard", "healthcheck"]

CMD ["python", "-m", "mailcow_auto_discard"]
