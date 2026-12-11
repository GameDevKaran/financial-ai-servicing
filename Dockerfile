FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /workspace
COPY requirements.txt requirements-dev.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng poppler-utils fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
RUN python -m pip install -r requirements-dev.txt
RUN useradd --create-home --uid 10001 appuser
COPY --chown=appuser:appuser app app
COPY --chown=appuser:appuser scripts scripts
COPY --chown=appuser:appuser tests tests
COPY --chown=appuser:appuser knowledge knowledge
COPY --chown=appuser:appuser evidence/fixtures evidence/fixtures
RUN mkdir -p data evidence published && chown -R appuser:appuser data evidence published
USER appuser
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
