"""Servidor de desenvolvimento, sem Docker e sem PostgreSQL.

    python backend/run_dev.py

Usa um SQLite local (backend/dev.db) só para mexer no frontend rapido. O alvo
de verdade continua sendo `docker compose up` com PostgreSQL -- este modo não
exercita o lock de linha usado na sincronização.
"""

from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)

# Caminho ABSOLUTO de propósito: com um caminho relativo, o Flask-SQLAlchemy
# resolve para dentro de backend/instance/ enquanto o Alembic usa o caminho
# literal -- e aí as migrations rodam num arquivo e a aplicação lê de outro.
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///" + (HERE / "dev.db").as_posix())
os.environ.setdefault("SECRET_KEY", "desenvolvimento-local-apenas")
os.environ.setdefault("LOG_LEVEL", "INFO")
# Desliga o cache dos arquivos estáticos enquanto se mexe no frontend.
os.environ.setdefault("M360_DEV", "1")

from app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    print("Mercado360 em http://localhost:8360")
    app.run(host="0.0.0.0", port=8360, debug=False)
