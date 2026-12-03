# Contexto de build = raiz do repositorio (precisamos de backend/ e frontend/).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install -r backend/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend

WORKDIR /app/backend

EXPOSE 8000

# Migrations rodam no boot: o schema e pequeno e a stack e de uso familiar.
CMD ["sh", "-c", "alembic upgrade head && gunicorn -w 2 -b 0.0.0.0:8000 --access-logfile - wsgi:app"]
