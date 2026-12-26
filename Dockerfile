# استخدام بيئة بايثون رسمية وخفيفة
FROM python:3.13-slim

# منع بايثون من كتابة ملفات مؤقتة وتفعيل إخراج السجلات مباشرة
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV YT_DLP_POT_PROVIDER_URL=http://127.0.0.1:4416

# تحديث النظام وتثبيت FFmpeg والأدوات المساعدة بشكل إجباري
RUN apt-get update && \
    apt-get install -y ffmpeg aria2 nodejs npm git && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# تحديد مسار العمل داخل السيرفر
WORKDIR /app

# نسخ ملفات البوت أولاً ثم تثبيت أحدث إصدار من المكتبات لمنع تجميد yt-dlp في الكاش
COPY . .
RUN pip install --no-cache-dir -U -r requirements.txt

# تثبيت وبناء مزوّد PO Token المحلي (bgutil) لتجاوز فحص البوت على السيرفرات
RUN git clone --depth 1 https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /app/bgutil_pot || true && \
    if [ -d /app/bgutil_pot/server ]; then cd /app/bgutil_pot/server && npm ci && npx tsc || true; fi

# أمر تشغيل مزود PO Token والبوت والموقع معاً
CMD sh -c "if [ -f /app/bgutil_pot/server/build/main.js ]; then node /app/bgutil_pot/server/build/main.js --port 4416 & sleep 2; fi; PORT=9999 python main.py & uvicorn web_app:app --host 0.0.0.0 --port ${PORT:-8080}"