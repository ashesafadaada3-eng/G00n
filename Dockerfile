FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/srv

WORKDIR /srv

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# constraints.txt przypina wszystkie wersje (pip freeze sprawdzonego obrazu). Bez niego
# kazda przebudowa sciagala najnowsze wszystko, takze wydania z przelomowymi zmianami.
COPY pyproject.toml constraints.txt ./
RUN pip install --upgrade pip \
    && pip install -c constraints.txt -e .[dev,analysis]

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

EXPOSE 8000
