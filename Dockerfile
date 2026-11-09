FROM python:3.11-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*
ENV PATH=/root/.local/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app

FROM base AS runners
COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt
COPY . .

FROM base AS site
COPY site/requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt
COPY database/ /app/database/
COPY constants/ /app/constants/
COPY site/ /app/site/
ENV PYTHONPATH=/app
WORKDIR /app/site
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM base AS gpu_runners
COPY requirements-gpu.txt .
RUN pip install --no-cache-dir --user -r requirements-gpu.txt
COPY . .
