FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir ".[realtime]"

EXPOSE 5070/udp
EXPOSE 10000-10100/udp
EXPOSE 8080/tcp

CMD ["python", "-m", "sip_to_ai"]
