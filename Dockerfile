FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && useradd --system --create-home worker && mkdir data && chown worker data
COPY main.py ask.py indexer.py scrape.py prompt.txt ./
USER worker
CMD ["python", "main.py"]
