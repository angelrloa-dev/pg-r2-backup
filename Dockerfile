FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS builder

RUN pip install --upgrade pip==26.3.1 setuptools==84.2.1 wheel==0.48.0 packaging==26.4

COPY requirements.txt requirements.lock /app/

RUN pip install --prefix=/install -r /app/requirements.txt -c /app/requirements.lock

FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ENV PYTHONUNBUFFERED=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        wget \
        ca-certificates && \
    mkdir -p /etc/apt/keyrings && \
    wget -qO /etc/apt/keyrings/postgres.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc && \
    echo "deb [signed-by=/etc/apt/keyrings/postgres.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        postgresql-client-18=18.7-1.pgdg13+5 \
        gzip && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

COPY main.py config.py backup_validation.py backup_retention.py /app/

COPY requirements.txt requirements.lock /app/
COPY --chmod=0555 self_check.py /app/self_check.py

WORKDIR /app
RUN sha256sum main.py config.py backup_validation.py backup_retention.py \
    requirements.txt requirements.lock self_check.py \
    /usr/lib/postgresql/18/bin/pg_dump /usr/lib/postgresql/18/bin/pg_restore > build.sha256

RUN groupadd --gid 10001 backupapp && \
    useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin backupapp && \
    chown backupapp:backupapp /app

USER 10001:10001

RUN --network=none ["/app/self_check.py"]

CMD ["python", "main.py"]
