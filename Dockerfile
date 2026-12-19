FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN apt-get update && \
    apt-get install -y ffmpeg aria2 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY . .
RUN pip install --no-cache-dir -U -r requirements.txt

CMD ["sh", "-c", "PORT=9999 python main.py & BOT_PID=$!; uvicorn web_app:app --host 0.0.0.0 --port ${PORT:-8080} & WEB_PID=$!; trap 'kill -TERM $BOT_PID $WEB_PID 2>/dev/null; wait' TERM INT; wait"]