FROM python:3.12-slim

ARG SPACY_MODEL_SIZE=lg
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SPACY_MODEL_SIZE=${SPACY_MODEL_SIZE} \
    APP_PORT=47860

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt \
 && python -m spacy download pt_core_news_${SPACY_MODEL_SIZE} \
 && python -m spacy download en_core_web_${SPACY_MODEL_SIZE}

COPY app ./app
COPY tests ./tests

RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 47860
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"APP_PORT\"]}/health')" || exit 1

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${APP_PORT} --workers ${WORKERS:-1}"]
