"""Mercado360 -- monolito modular em Flask.

O backend também serve a PWA. Uma origem só significa: sem CORS, escopo de
Service Worker na raiz e um único certificado para validar no iOS 12.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from flask import Flask, jsonify, send_from_directory

from .config import Config
from .errors import register_error_handlers
from .extensions import db

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

# Arquivos que nunca podem ficar em cache do navegador, senao o aparelho
# trava numa versão antiga da aplicação.
NO_CACHE_FILES = {"index.html", "sw.js", "manifest.webmanifest"}


def create_app(config_object=Config) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.from_object(config_object)

    if not app.config.get("SECRET_KEY"):
        if app.config.get("TESTING"):
            app.config["SECRET_KEY"] = "test-secret"
        else:
            raise RuntimeError(
                "SECRET_KEY não definida. Gere uma com "
                '`python -c "import secrets; print(secrets.token_urlsafe(48))"` '
                "e coloque no .env."
            )

    logging.basicConfig(level=app.config.get("LOG_LEVEL", "INFO"))

    db.init_app(app)
    register_error_handlers(app)

    from . import aliases, auth, sync  # noqa: F401  (registra os modelos e as rotas)

    app.register_blueprint(auth.bp)
    app.register_blueprint(sync.bp)
    app.register_blueprint(aliases.bp)

    frontend_dir = Path(os.environ.get("FRONTEND_DIR", FRONTEND_DIR))

    @app.get("/api/v1/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/")
    def index():
        return _send(frontend_dir, "index.html")

    @app.get("/<path:filename>")
    def static_files(filename: str):
        candidate = (frontend_dir / filename).resolve()
        try:
            candidate.relative_to(frontend_dir.resolve())
        except ValueError:
            # Tentativa de sair do diretorio do frontend.
            return jsonify({"error": {"code": "not_found", "message": "Não encontrado."}}), 404
        if not candidate.is_file():
            # Rota desconhecida: a PWA e single-page, devolve o shell.
            return _send(frontend_dir, "index.html")
        return _send(frontend_dir, filename)

    return app


def _send(frontend_dir: Path, filename: str):
    response = send_from_directory(frontend_dir, filename)
    name = Path(filename).name

    # Sem charset explícito, um script externo herda a codificação do documento
    # -- e o Safari antigo nem sempre acerta. Como o texto da interface está em
    # português acentuado, dizer utf-8 aqui evita "alteraÃ§Ãµes" na tela.
    suffix = Path(filename).suffix.lower()
    if suffix in {".js", ".css", ".html", ".webmanifest", ".json", ".svg"}:
        content_type = response.headers.get("Content-Type", "")
        if "charset" not in content_type.lower():
            base = content_type.split(";")[0] or "text/plain"
            response.headers["Content-Type"] = base + "; charset=utf-8"

    # Em desenvolvimento nada fica em cache: senão cada ajuste no frontend
    # exige limpar o cache do navegador e do Service Worker.
    if name in NO_CACHE_FILES or os.environ.get("M360_DEV") == "1":
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    else:
        response.headers["Cache-Control"] = "public, max-age=300"
    if name == "sw.js":
        # Permite que o Service Worker controle toda a origem.
        response.headers["Service-Worker-Allowed"] = "/"
    return response
