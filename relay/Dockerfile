FROM python:3.13-slim

WORKDIR /app
COPY relay/requirements.txt /app/relay/requirements.txt
RUN pip install --no-cache-dir -r /app/relay/requirements.txt

COPY relay /app/relay

ENV RELAY_DATA_DIR=/data
EXPOSE 8080

CMD ["uvicorn", "relay.app:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
