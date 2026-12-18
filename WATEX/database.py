"""
WATEX - Couche base de données
Compatible SQLite (développement local) et Neon PostgreSQL (production).

Variables d'environnement :
    DATABASE_URL = URL PostgreSQL Neon (recommandé en production)
    WATEX_SQLITE_PATH = chemin SQLite facultatif pour le développement local

Dépendance PostgreSQL :
    pip install "psycopg[binary]>=3.2"
"""

import os
import sqlite3
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SQLITE = BASE_DIR / "instance" / "watex.sqlite"

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


# ---------------------------------------------------------------------------
# Compatibilité des lignes : accès par nom (row["id"]) et par index (row[0])
# ---------------------------------------------------------------------------
class Row(dict):
    def __init__(self, values):
        super().__init__(values)
        self._values = list(values.values())

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class Cursor:
    def __init__(self, cursor, is_postgres=False):
        self._cursor = cursor
        self._is_postgres = is_postgres
        self.rowcount = cursor.rowcount
        self.lastrowid = getattr(cursor, "lastrowid", None)

    def _convert(self, row):
        if self._is_postgres and row is not None and isinstance(row, dict):
            return Row(row)
        return row

    def fetchone(self):
        return self._convert(self._cursor.fetchone())

    def fetchall(self):
        rows = self._cursor.fetchall()
        if self._is_postgres:
            return [self._convert(row) for row in rows]
        return rows


class Database:
    def __init__(self, connection, is_postgres=False):
        self.connection = connection
        self.is_postgres = is_postgres

    def _sql(self, statement):
        # L'application utilise ? dans toutes ses requêtes.
        return statement.replace("?", "%s") if self.is_postgres else statement

    def execute(self, statement, params=()):
        cursor = self.connection.cursor()
        cursor.execute(self._sql(statement), params)
        return Cursor(cursor, self.is_postgres)

    def executemany(self, statement, sequence):
        cursor = self.connection.cursor()
        cursor.executemany(self._sql(statement), sequence)
        return Cursor(cursor, self.is_postgres)

    def insert(self, statement, params=()):
        """Exécute un INSERT et renvoie l'identifiant généré."""
        if self.is_postgres:
            sql = statement.rstrip().rstrip(";")
            if "RETURNING" not in sql.upper():
                sql += " RETURNING id"
            row = self.execute(sql, params).fetchone()
            return row["id"]
        return self.execute(statement, params).lastrowid

    def executescript(self, script):
        """
        Exécute un script de création simple.
        Les scripts utilisés ici contiennent des instructions SQL séparées
        par des points-virgules, sans fonctions/procédures PostgreSQL.
        """
        if not self.is_postgres:
            self.connection.executescript(script)
            return

        cursor = self.connection.cursor()
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                cursor.execute(statement)

    def commit(self):
        self.connection.commit()

    def rollback(self):
        self.connection.rollback()

    def close(self):
        self.connection.close()


# ---------------------------------------------------------------------------
# Connexion
# ---------------------------------------------------------------------------
def _database_url():
    url = (os.getenv("DATABASE_URL") or "").strip()
    if not url:
        return ""

    # Neon fournit généralement postgres:// ou postgresql://.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]

    # Accepte aussi les URL SQLAlchemy si elles ont été copiées telles quelles.
    if url.startswith("postgresql+psycopg://"):
        url = "postgresql://" + url[len("postgresql+psycopg://"):]

    # Neon exige TLS. On conserve les paramètres existants et on ajoute
    # sslmode=require uniquement s'il n'est pas déjà indiqué.
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.setdefault("sslmode", "require")
    url = urlunparse(parsed._replace(query=urlencode(query)))
    return url


def get_db(path=None):
    url = _database_url()

    if url:
        if psycopg is None:
            raise RuntimeError(
                'Le pilote PostgreSQL manque. Ajoutez '
                '"psycopg[binary]>=3.2" dans requirements.txt.'
            )
        connection = psycopg.connect(
            url,
            row_factory=dict_row,
            connect_timeout=10,
        )
        return Database(connection, is_postgres=True)

    sqlite_path = Path(
        path or os.getenv("WATEX_SQLITE_PATH") or DEFAULT_SQLITE
    )
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(sqlite_path), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return Database(connection, is_postgres=False)


# ---------------------------------------------------------------------------
# Schéma et migrations
# ---------------------------------------------------------------------------
# Les tables de base sont créées avant les colonnes additionnelles.
# Les migrations sont idempotentes : elles peuvent être relancées au démarrage.
NEW_COLUMNS = {
    "products": [
        ("image", "TEXT DEFAULT 'mikrotik-rb5009.jpg'"),
        ("badge", "TEXT DEFAULT 'stock_dakar'"),
        ("etat", "TEXT DEFAULT ''"),
        ("price_from", "INTEGER"),
        ("specs", "TEXT DEFAULT ''"),
        ("datasheet_url", "TEXT DEFAULT ''"),
        ("product_url", "TEXT DEFAULT ''"),
    ],
    "users": [
        ("is_verified", "INTEGER DEFAULT 0"),
        ("last_seen", "TIMESTAMP"),
        ("ninea", "TEXT DEFAULT ''"),
    ],
    "quotations": [
        ("user_id", "INTEGER"),
        ("status", "TEXT DEFAULT 'Nouveau'"),
        ("admin_note", "TEXT DEFAULT ''"),
        ("reference", "TEXT"),
        ("client_type", "TEXT DEFAULT ''"),
        ("items_json", "TEXT DEFAULT ''"),
        ("delay", "TEXT DEFAULT ''"),
        ("condition_pref", "TEXT DEFAULT ''"),
        ("consent_at", "TIMESTAMP"),
    ],
}


def _table_exists(db, table_name, is_postgres):
    if is_postgres:
        row = db.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_name = ?
            ) AS present
            """,
            (table_name,),
        ).fetchone()
        return bool(row["present"])

    row = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _existing_columns(db, table_name, is_postgres):
    if is_postgres:
        rows = db.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = ?
            """,
            (table_name,),
        ).fetchall()
        return {row["column_name"] for row in rows}

    rows = db.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _add_missing_columns(db, is_postgres):
    for table_name, columns in NEW_COLUMNS.items():
        if not _table_exists(db, table_name, is_postgres):
            raise RuntimeError(
                f"La table {table_name} n'existe pas après la création du schéma."
            )

        existing = _existing_columns(db, table_name, is_postgres)
        for column_name, definition in columns:
            if column_name in existing:
                continue

            if is_postgres:
                db.execute(
                    f"ALTER TABLE {table_name} "
                    f"ADD COLUMN IF NOT EXISTS {column_name} {definition}"
                )
            else:
                db.execute(
                    f"ALTER TABLE {table_name} "
                    f"ADD COLUMN {column_name} {definition}"
                )
            existing.add(column_name)


def _create_indexes(db):
    # Index utiles pour les recherches, connexions et pages d'administration.
    db.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_products_category
            ON products(category);
        CREATE INDEX IF NOT EXISTS idx_products_badge
            ON products(badge);
        CREATE INDEX IF NOT EXISTS idx_users_email
            ON users(email);
        CREATE INDEX IF NOT EXISTS idx_quotations_created_at
            ON quotations(created_at);
        CREATE INDEX IF NOT EXISTS idx_quotations_status
            ON quotations(status);
        CREATE INDEX IF NOT EXISTS idx_quotations_user_id
            ON quotations(user_id);
        CREATE INDEX IF NOT EXISTS idx_rate_limits_key_ts
            ON rate_limits(key, ts);
        """
    )


def _seed_demo_products(db):
    count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count:
        return

    demo_products = [
        (
            "MikroTik RouterBOARD RB5009UG+S+IN",
            "Routage & switching",
            "Routeur haute performance avec ports Gigabit, 2.5G et 10G SFP+.",
            "MikroTik",
            "mikrotik-rb5009.jpg",
            "stock_dakar",
        ),
        (
            "MikroTik CCR2004",
            "Routage & switching",
            "Routeur cœur de réseau professionnel.",
            "MikroTik",
            "mikrotik-ccr2004.jpg",
            "grade_a",
        ),
        (
            "Cisco Catalyst 2960-X 24-Port PoE+",
            "Routage & switching",
            "Switch administrable 24 ports Gigabit PoE+.",
            "Cisco",
            "cisco-2960x.jpg",
            "grade_a",
        ),
        (
            "Cisco Catalyst 9200L 48-Port PoE+",
            "Routage & switching",
            "Commutateur entreprise 48 ports PoE+.",
            "Cisco",
            "cisco-c9200l.jpg",
            "express_europe",
        ),
        (
            "MikroTik CRS326",
            "Routage & switching",
            "Switch 24 ports Gigabit et deux cages 10G SFP+.",
            "MikroTik",
            "mikrotik-crs326.jpg",
            "stock_dakar",
        ),
        (
            "Soudeuse Signal Fire AI-9",
            "Fibre optique & FTTH",
            "Soudeuse fibre optique professionnelle.",
            "Signal Fire",
            "signalfire-ai9.jpg",
            "stock_dakar",
        ),
        (
            "OTDR Portable",
            "Fibre optique & FTTH",
            "Appareil de test et localisation de défauts fibre.",
            "Multi-marques",
            "otdr-fibre.jpg",
            "express_europe",
        ),
        (
            "Module SFP+ 10Gbps",
            "Fibre optique & FTTH",
            "Transceiver optique 10G.",
            "Multi-marques",
            "module-sfp-10g.jpg",
            "stock_dakar",
        ),
        (
            "Câble Fibre G.652D",
            "Fibre optique & FTTH",
            "Câble optique pour backbone et FTTH.",
            "Multi-marques",
            "cable-fibre-ftth.jpg",
            "stock_dakar",
        ),
        (
            "Ubiquiti UniFi U6 Pro",
            "Wi-Fi & radio",
            "Point d’accès Wi-Fi 6.",
            "Ubiquiti",
            "unifi-u6-pro.jpg",
            "stock_dakar",
        ),
        (
            "Ubiquiti UniFi U7 Pro",
            "Wi-Fi & radio",
            "Point d’accès Wi-Fi 7.",
            "Ubiquiti",
            "unifi-u7-pro.jpg",
            "express_europe",
        ),
        (
            "Téléphone IP Yealink T46U",
            "Serveurs & VoIP",
            "Téléphone IP professionnel.",
            "Yealink",
            "yealink-t46u.jpg",
            "grade_a",
        ),
        (
            "Serveur Dell PowerEdge R640",
            "Serveurs & VoIP",
            "Serveur rack 1U pour datacenter.",
            "Dell EMC",
            "dell-r640.jpg",
            "grade_a",
        ),
        (
            "Caméra IP Dôme PoE 4MP",
            "Sécurité & accès",
            "Caméra réseau PoE 4 MP.",
            "Hikvision",
            "hikvision-cam.jpg",
            "stock_dakar",
        ),
        (
            "Baie Murale 19 pouces 12U",
            "Infrastructure & énergie",
            "Coffret réseau mural 12U.",
            "Multi-marques",
            "baie-reseau-12u.jpg",
            "stock_dakar",
        ),
    ]

    db.executemany(
        """
        INSERT INTO products
            (name, category, description, brand, image, badge)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        demo_products,
    )


def _ensure_rate_limits_table(db, is_postgres):
    """Crée la table rate_limits (idempotent) sur SQLite et PostgreSQL."""
    primary_key = (
        "BIGSERIAL PRIMARY KEY"
        if is_postgres
        else "INTEGER PRIMARY KEY AUTOINCREMENT"
    )
    # On utilise une colonne "key" pour la clé logique, "ts" pour le timestamp.
    # Pas besoin de PK technique sur PostgreSQL pour cette table très légère,
    # mais une PK simplifie le DELETE côté SQLite.
    if is_postgres:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS rate_limits (
                id BIGSERIAL PRIMARY KEY,
                key TEXT NOT NULL,
                ts DOUBLE PRECISION NOT NULL
            )
            """
        )
    else:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS rate_limits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL,
                ts REAL NOT NULL
            )
            """
        )


def init_db(path=None):
    """
    Crée les tables, applique les migrations et ajoute le catalogue de démo
    uniquement si la table products est vide.
    """
    db = get_db(path)
    is_postgres = db.is_postgres

    # BIGSERIAL pour PostgreSQL/Neon, AUTOINCREMENT pour SQLite.
    primary_key = (
        "BIGSERIAL PRIMARY KEY"
        if is_postgres
        else "INTEGER PRIMARY KEY AUTOINCREMENT"
    )

    try:
        db.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS products (
                id {primary_key},
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                brand TEXT DEFAULT 'Multi-marques'
            );

            CREATE TABLE IF NOT EXISTS users (
                id {primary_key},
                full_name TEXT NOT NULL,
                company TEXT,
                email TEXT NOT NULL UNIQUE,
                phone TEXT,
                country TEXT DEFAULT 'Sénégal',
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS quotations (
                id {primary_key},
                name TEXT NOT NULL,
                company TEXT,
                email TEXT NOT NULL,
                phone TEXT,
                country TEXT,
                product TEXT NOT NULL,
                quantity TEXT,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        _add_missing_columns(db, is_postgres)
        _ensure_rate_limits_table(db, is_postgres)

        # Corrections de catégories historiques, sans effet si déjà corrigées.
        db.execute(
            """
            UPDATE products
            SET category = 'Infrastructure & énergie'
            WHERE name = 'Baie Murale 19 pouces 12U'
              AND category = 'Serveurs & VoIP'
            """
        )
        db.execute(
            """
            UPDATE products
            SET category = 'Sécurité & accès'
            WHERE name = 'Caméra IP Dôme PoE 4MP'
              AND category = 'Serveurs & VoIP'
            """
        )

        _create_indexes(db)
        _seed_demo_products(db)
        db.commit()

    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    print("Base WATEX initialisée avec succès.")