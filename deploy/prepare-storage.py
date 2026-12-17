"""Bootstrap the dedicated Compose database and limited app role."""

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "voice_pilot"
ADMIN = "voice_pilot_admin"
RUNTIME = "voice_pilot"
HEX_PASSWORD = re.compile(r"[a-fA-F0-9]{32,128}")


def prepare(migrate: Callable[[], int]) -> int:
    url = os.environ.get("DATABASE_URL", "")
    password = os.environ.get("VOICE_DB_RUNTIME_PASSWORD", "")
    parsed = urlsplit(url)
    if (
        parsed.username != ADMIN
        or parsed.path != f"/{DATABASE}"
        or not HEX_PASSWORD.fullmatch(password)
        or password == parsed.password
    ):
        raise ValueError("Specify dedicated Compose admin and runtime credentials.")
    with psycopg.connect(url, connect_timeout=5) as db:
        if db.execute("SELECT current_user, current_database()").fetchone() != (
            ADMIN,
            DATABASE,
        ):
            raise ValueError("Refusing to prepare a database outside the pilot stack.")
    applied = migrate()
    with psycopg.connect(url, connect_timeout=5) as db:
        db.execute("SELECT pg_advisory_xact_lock(2846197102)")
        role = db.execute(
            """SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication
                      OR rolbypassrls OR EXISTS (
                          SELECT 1 FROM pg_auth_members WHERE member = pg_roles.oid
                      )
               FROM pg_roles WHERE rolname = %s""",
            (RUNTIME,),
        ).fetchone()
        if role and role[0]:
            raise ValueError("Refusing to use an existing privileged runtime role.")
        if role is None:
            db.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(RUNTIME), sql.Literal(password)
                )
            )
        else:
            db.execute(
                sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(RUNTIME), sql.Literal(password)
                )
            )
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("GRANT CONNECT ON DATABASE voice_pilot TO voice_pilot")
        db.execute("GRANT USAGE ON SCHEMA public TO voice_pilot")
        db.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO voice_pilot"
        )
        db.execute(
            "REVOKE INSERT, UPDATE, DELETE ON TABLE schema_migrations FROM voice_pilot"
        )
    return applied


def main() -> int:
    sys.path.insert(0, str(ROOT / "services" / "api"))
    from database import DatabaseError, migrate

    try:
        applied = prepare(migrate)
    except (DatabaseError, psycopg.Error, ValueError):
        print(
            "Could not prepare private pilot storage. Check the admin and runtime configuration.",
            file=sys.stderr,
        )
        return 1
    print(f"Pilot storage ready; {applied} migration(s) applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
