"""Small admin CLI: python -m app.cli <command>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import get_settings
from .db import SessionLocal, init_db
from .logging_conf import setup_logging
from .security import generate_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="TownTube backend CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen", help="Génère une clé Fernet pour TOKEN_ENCRYPTION_KEY")
    sub.add_parser("init-db", help="Crée les tables de la base de données")
    p_csv = sub.add_parser("import-csv", help="Importe un export CSV de publications (ex: Buffer)")
    p_csv.add_argument("path")
    sub.add_parser("serve", help="Lance l'API FastAPI (uvicorn)")
    sub.add_parser("worker", help="Lance le worker d'upload")
    args = parser.parse_args(argv)

    if args.cmd == "keygen":
        print(generate_key())
        return 0
    if args.cmd == "init-db":
        init_db()
        print("Base de données initialisée:", get_settings().database_url.split("@")[-1])
        return 0
    if args.cmd == "import-csv":
        from . import services

        setup_logging()
        init_db()
        raw = Path(args.path).read_bytes()
        with SessionLocal() as session:
            result = services.import_csv(session, raw)
        print(f"Import terminé: {result['imported']} ajoutée(s), {result['skipped']} ignorée(s).")
        return 0
    if args.cmd == "serve":
        import os

        import uvicorn

        # Render (and most PaaS) inject PORT; locally it defaults to 8000.
        port = int(os.environ.get("PORT", "8000"))
        uvicorn.run(
            "app.main:app",
            host="0.0.0.0",
            port=port,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
        return 0
    if args.cmd == "worker":
        from .worker import run_worker

        run_worker()
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
