FROM python:3.13-alpine

# tzdata makes TZ work for log timestamps and expiry dates.
RUN apk add --no-cache tzdata

ARG VERSION=dev
ENV APP_VERSION=${VERSION} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY mailcow_auto_discard/ ./mailcow_auto_discard/

CMD ["python", "-m", "mailcow_auto_discard"]
