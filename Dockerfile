FROM python:3.11-slim

WORKDIR /app/server

RUN apt-get update && \
    apt-get install -y gcc tesseract-ocr && \
    rm -rf /var/lib/apt/lists/*

COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server/ .

RUN groupadd --system auralis && useradd --system --gid auralis --create-home auralis
USER auralis

EXPOSE 8000

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "16384"]
