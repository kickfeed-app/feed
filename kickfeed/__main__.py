"""Aufruf:
  python -m kickfeed run      # einsammeln, auswerten, Website bauen (so läuft es in GitHub Actions)
  python -m kickfeed build    # nur Website neu bauen (ohne Abruf), z. B. nach einer Korrektur
  python -m kickfeed squads   # Spielerliste sofort neu laden
  python -m kickfeed demo     # Vorschau mit erfundenen Beispieldaten
  python -m kickfeed monitor  # Quellenausfälle als GitHub-Issue melden (im Workflow)
  python -m kickfeed backupcheck ok|failed   # Sicherung/Schlüssel-Ablauf melden (im Workflow)
  python -m kickfeed korrektur # Korrektur-Formular (Issue) übernehmen (im Workflow "Korrektur übernehmen")
  python -m kickfeed bskyscan  # Bluesky-Konten je Verein suchen und bewerten (Workflow "Bluesky-Konten suchen")
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path

from . import config, db, demo, monitor, pipeline
from .timeutil import now_utc

DB_PATH = Path(os.environ.get("KICKFEED_DB", config.ROOT / "data" / "kickfeed.db"))
OUT_DIR = Path(os.environ.get("KICKFEED_OUT", config.ROOT / "site"))


def main() -> None:
    parser = argparse.ArgumentParser(prog="kickfeed")
    parser.add_argument("command", choices=["run", "build", "squads", "demo", "monitor", "backupcheck", "korrektur",
                                                      "bskyscan", "mastoscan", "quellencheck"])
    parser.add_argument("status", nargs="?", default="ok", choices=["ok", "failed"])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.command == "run":
        result = pipeline.run(DB_PATH, OUT_DIR, fetch=True)
    elif args.command == "build":
        result = pipeline.run(DB_PATH, OUT_DIR, fetch=False)
    elif args.command == "squads":
        conn = db.connect(DB_PATH)
        pipeline.refresh_players(conn, config.load_clubs(), now_utc(), force=True)
        conn.commit()
        result = {"spieler": conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]}
        conn.close()
    elif args.command == "monitor":
        result = monitor.run(DB_PATH)
    elif args.command == "backupcheck":
        result = monitor.backup_check(args.status == "ok")
    elif args.command == "korrektur":
        from . import correction_form
        conn = db.connect(DB_PATH)
        repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
        lookup = (lambda user: correction_form.github_permission(repo, user, token)) if repo and token else None
        res = correction_form.run(os.environ["GITHUB_EVENT_PATH"], conn, config.load_rules(),
                                  config.ROOT / "config" / "korrekturen.yaml", Path("korrektur-ergebnis.json"),
                                  permission_lookup=lookup)
        conn.close()
        result = {"ok": res.ok, "nachricht": res.message}
    elif args.command == "bskyscan":
        from . import bskyscan
        from .players import Index
        conn = db.connect(DB_PATH)
        clubs = config.load_clubs()
        index = Index(clubs, pipeline.load_players(conn))
        result = bskyscan.run(clubs, index, config.load_rules(), Path("scan"))
        conn.close()
    elif args.command == "mastoscan":
        from . import bskyscan
        from .players import Index
        conn = db.connect(DB_PATH)
        index = Index(config.load_clubs(), pipeline.load_players(conn))
        result = bskyscan.run_mastodon(index, config.load_rules(), Path("scan"))
        conn.close()
    elif args.command == "quellencheck":
        from . import quellencheck
        from .players import Index
        conn = db.connect(DB_PATH)
        index = Index(config.load_clubs(), pipeline.load_players(conn))
        result = quellencheck.run(index, config.load_rules(), Path("scan"))
        conn.close()
    else:
        result = demo.build(OUT_DIR, config.ROOT / "data" / "demo.db")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
