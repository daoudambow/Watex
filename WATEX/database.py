import os
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
SQLITE_PATH = INSTANCE_DIR / "watex.sqlite"

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres() -> bool:
    return bool(get_database_url())


class DBConnectionWrapper:
    """Unifie l'interface execute / commit / close entre SQLite et PostgreSQL."""

    def __init__(self, conn, postgres: bool):
        self._conn = conn
        self._postgres = postgres

    def _adapt_query(self, query: str) -> str:
        if not self._postgres:
            return query
        return query.replace("?", "%s")

    def execute(self, query: str, params=()):
        sql = self._adapt_query(query)
        cur = self._conn.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_db() -> DBConnectionWrapper:
    db_url = get_database_url()
    if db_url:
        if psycopg is None:
            raise RuntimeError("psycopg est requis lorsque DATABASE_URL est défini.")
        conn = psycopg.connect(db_url, row_factory=dict_row)
        return DBConnectionWrapper(conn, postgres=True)

    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    return DBConnectionWrapper(conn, postgres=False)


def init_db():
    db = get_db()
    if is_postgres():
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                brand TEXT NOT NULL,
                category TEXT NOT NULL,
                specs TEXT NOT NULL,
                price_fcfa INTEGER NOT NULL,
                badge_type TEXT NOT NULL DEFAULT 'stock_dakar',
                image_url TEXT NOT NULL DEFAULT '/static/img/default-network.png',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS quotes (
                id SERIAL PRIMARY KEY,
                company_name TEXT NOT NULL,
                contact_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT,
                equipment_needed TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                urgency TEXT NOT NULL DEFAULT 'Standard',
                notes TEXT,
                status TEXT NOT NULL DEFAULT 'Nouveau',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    else:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                brand TEXT NOT NULL,
                category TEXT NOT NULL,
                specs TEXT NOT NULL,
                price_fcfa INTEGER NOT NULL,
                badge_type TEXT NOT NULL DEFAULT 'stock_dakar',
                image_url TEXT NOT NULL DEFAULT '/static/img/default-network.png',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS quotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                contact_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT,
                equipment_needed TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                urgency TEXT NOT NULL DEFAULT 'Standard',
                notes TEXT,
                status TEXT NOT NULL DEFAULT 'Nouveau',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    # Catalogue initial B2B si la table est vide
    row = db.execute("SELECT COUNT(*) AS cnt FROM products").fetchone()
    count = row["cnt"] if isinstance(row, dict) else row[0]
    if count == 0:
        seed_products = [
            (
                "Cisco Catalyst 2960-X 24 Ports PoE+",
                "Cisco",
                "Switchs Managés",
                "24x GbE PoE+ (370W), 4x SFP 1G, Stackable, Rack 1U",
                385000,
                "stock_dakar",
                "/static/img/cisco-2960x.png",
            ),
            (
                "MikroTik CCR2004-1G-12S+2XS",
                "MikroTik",
                "Routeurs Core / BGP",
                "12x SFP+ 10G, 2x SFP28 25G, Double alimentation redondante",
                490000,
                "grade_a",
                "/static/img/mikrotik-ccr2004.png",
            ),
            (
                "Soudeuse Fibre Optique Signal Fire AI-9",
                "Signal Fire",
                "Fibre Optique & FTTH",
                "Alignement cœur à cœur 6 moteurs, épissure 5s, OTDR/VFL intégré",
                650000,
                "stock_dakar",
                "/static/img/signalfire-ai9.png",
            ),
            (
                "Cisco ISR 4331 Security Bundle",
                "Cisco",
                "Routeurs Entreprise",
                "3x GE, 2x NIM, Throughput 100-300 Mbps, VPN IPsec",
                540000,
                "express_europe",
                "/static/img/cisco-isr4331.png",
            ),
        ]
        for prod in seed_products:
            db.execute(
                """
                INSERT INTO products (name, brand, category, specs, price_fcfa, badge_type, image_url)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                prod,
            )

    db.commit()
    db.close()