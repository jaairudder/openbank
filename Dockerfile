FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OPENBANK_CLOUD_PREVIEW=1 OPENBANK_DATA_DIR=/tmp/openbank-data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY openbank ./openbank
USER 65532:65532
CMD ["sh", "-c", "exec uvicorn openbank.app:app --host 0.0.0.0 --port \"${PORT:-8080}\" --proxy-headers"]
