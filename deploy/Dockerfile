FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
EXPOSE 8080

ENV HOST=0.0.0.0 \
    PORT=8080 \
    DEPLOYMENT_MODE=onprem \
    DB_BACKEND=sqlite \
    DB_PATH=/data/erp.db \
    STORAGE_BACKEND=local \
    STORAGE_DIR=/data/storage

VOLUME ["/data"]
CMD ["python3", "erp_cli.py", "serve", "--host", "0.0.0.0", "--port", "8080", "--seed"]
