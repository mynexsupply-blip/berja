FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus tesseract-ocr-uzb && rm -rf /var/lib/apt/lists/*
ENV OMP_THREAD_LIMIT=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd -r berja && useradd -r -g berja -u 10001 berja
COPY --chown=berja:berja berja ./berja
COPY --chown=berja:berja migrations ./migrations
RUN mkdir -p /var/lib/berja-settings && chown berja:berja /var/lib/berja-settings && chmod 700 /var/lib/berja-settings
USER berja
EXPOSE 8000
CMD ["uvicorn","berja.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
