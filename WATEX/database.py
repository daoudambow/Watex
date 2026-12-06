import os
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent
DEFAULT = BASE / 'instance' / 'watex.sqlite'

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


def pg_url():
    u = os.getenv('DATABASE_URL', '').strip()
    return 'postgresql://' + u[len('postgres://'):] if u.startswith('postgres://') else u


class Row(dict):
    def __init__(self, d):
        super().__init__(d)
        self.vals = list(d.values())

    def __getitem__(self, k):
        return self.vals[k] if isinstance(k, int) else super().__getitem__(k)


class Cur:
    def __init__(self, c, pg):
        self.c = c
        self.pg = pg
        self.rowcount = c.rowcount

    def fetchone(self):
        r = self.c.fetchone()
        return Row(r) if self.pg and isinstance(r, dict) else r

    def fetchall(self):
        rs = self.c.fetchall()
        return [Row(r) for r in rs] if self.pg else rs


class DB:
    def __init__(self, c, pg):
        self.c = c
        self.pg = pg

    def sql(self, s):
        return s.replace('?', '%s') if self.pg else s

    def execute(self, s, p=()):
        c = self.c.cursor()
        c.execute(self.sql(s), p)
        return Cur(c, self.pg)

    def executemany(self, s, seq):
        c = self.c.cursor()
        c.executemany(self.sql(s), seq)
        return Cur(c, self.pg)

    def executescript(self, s):
        if not self.pg:
            self.c.executescript(s)
            return
        c = self.c.cursor()
        for part in s.split(';'):
            if part.strip():
                c.execute(part)

    def commit(self):
        self.c.commit()

    def close(self):
        self.c.close()


def get_db(path=None):
    url = pg_url()
    if url:
        if psycopg is None:
            raise RuntimeError('Installe psycopg[binary] pour PostgreSQL.')
        return DB(psycopg.connect(url, row_factory=dict_row), True)
    target = Path(path) if path else DEFAULT
    target.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(target))
    c.row_factory = sqlite3.Row
    return DB(c, False)


def init_db(path=None):
    db = get_db(path)
    pg = bool(pg_url())
    try:
        if pg:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS products(
                    id BIGSERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    brand TEXT DEFAULT 'Multi-marques',
                    image TEXT DEFAULT 'mikrotik-rb5009.jpg',
                    badge TEXT DEFAULT 'stock_dakar'
                );
                CREATE TABLE IF NOT EXISTS users(
                    id BIGSERIAL PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    company TEXT,
                    email TEXT NOT NULL UNIQUE,
                    phone TEXT,
                    country TEXT DEFAULT 'Sénégal',
                    password_hash TEXT NOT NULL,
                    is_verified INTEGER DEFAULT 0,
                    last_seen TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS quotations(
                    id BIGSERIAL PRIMARY KEY,
                    user_id BIGINT REFERENCES users(id),
                    name TEXT NOT NULL,
                    company TEXT,
                    email TEXT NOT NULL,
                    phone TEXT,
                    country TEXT,
                    product TEXT NOT NULL,
                    quantity TEXT,
                    details TEXT,
                    status TEXT DEFAULT 'Nouveau',
                    admin_note TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            ''')
            for sql in [
                "ALTER TABLE products ADD COLUMN IF NOT EXISTS image TEXT DEFAULT 'mikrotik-rb5009.jpg'",
                "ALTER TABLE products ADD COLUMN IF NOT EXISTS badge TEXT DEFAULT 'stock_dakar'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_verified INTEGER DEFAULT 0",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_seen TIMESTAMP",
                "ALTER TABLE quotations ADD COLUMN IF NOT EXISTS user_id BIGINT",
                "ALTER TABLE quotations ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'Nouveau'",
                "ALTER TABLE quotations ADD COLUMN IF NOT EXISTS admin_note TEXT DEFAULT ''"
            ]:
                db.execute(sql)
        else:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS products(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    brand TEXT DEFAULT 'Multi-marques',
                    image TEXT DEFAULT 'mikrotik-rb5009.jpg',
                    badge TEXT DEFAULT 'stock_dakar'
                );
                CREATE TABLE IF NOT EXISTS users(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    company TEXT,
                    email TEXT NOT NULL UNIQUE,
                    phone TEXT,
                    country TEXT DEFAULT 'Sénégal',
                    password_hash TEXT NOT NULL,
                    is_verified INTEGER DEFAULT 0,
                    last_seen TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS quotations(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    name TEXT NOT NULL,
                    company TEXT,
                    email TEXT NOT NULL,
                    phone TEXT,
                    country TEXT,
                    product TEXT NOT NULL,
                    quantity TEXT,
                    details TEXT,
                    status TEXT DEFAULT 'Nouveau',
                    admin_note TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            ''')
            pc = [r[1] for r in db.execute('PRAGMA table_info(products)').fetchall()]
            uc = [r[1] for r in db.execute('PRAGMA table_info(users)').fetchall()]
            qc = [r[1] for r in db.execute('PRAGMA table_info(quotations)').fetchall()]
            for col, ddl in [('image', "TEXT DEFAULT 'mikrotik-rb5009.jpg'"), ('badge', "TEXT DEFAULT 'stock_dakar'")]:
                if col not in pc:
                    db.execute(f'ALTER TABLE products ADD COLUMN {col} {ddl}')
            for col, ddl in [('is_verified', 'INTEGER DEFAULT 0'), ('last_seen', 'TIMESTAMP')]:
                if col not in uc:
                    db.execute(f'ALTER TABLE users ADD COLUMN {col} {ddl}')
            for col, ddl in [('user_id', 'INTEGER'), ('status', "TEXT DEFAULT 'Nouveau'"), ('admin_note', "TEXT DEFAULT ''")]:
                if col not in qc:
                    db.execute(f'ALTER TABLE quotations ADD COLUMN {col} {ddl}')

        if db.execute('SELECT COUNT(*) FROM products').fetchone()[0] == 0:
            demo = [
                ('MikroTik RouterBOARD RB5009UG+S+IN', 'Routage & switching', 'Routeur haute performance avec ports Gigabit, 2.5G et 10G SFP+.', 'MikroTik', 'mikrotik-rb5009.jpg', 'stock_dakar'),
                ('MikroTik CCR2004', 'Routage & switching', 'Routeur cœur de réseau professionnel.', 'MikroTik', 'mikrotik-ccr2004.jpg', 'grade_a'),
                ('Cisco Catalyst 2960-X 24-Port PoE+', 'Routage & switching', 'Switch administrable 24 ports Gigabit PoE+.', 'Cisco', 'cisco-2960x.jpg', 'grade_a'),
                ('Cisco Catalyst 9200L 48-Port PoE+', 'Routage & switching', 'Commutateur entreprise 48 ports PoE+.', 'Cisco', 'cisco-c9200l.jpg', 'express_europe'),
                ('MikroTik CRS326', 'Routage & switching', 'Switch 24 ports Gigabit et deux cages 10G SFP+.', 'MikroTik', 'mikrotik-crs326.jpg', 'stock_dakar'),
                ('Soudeuse Signal Fire AI-9', 'Fibre optique & FTTH', 'Soudeuse fibre optique professionnelle.', 'Signal Fire', 'signalfire-ai9.jpg', 'stock_dakar'),
                ('OTDR Portable', 'Fibre optique & FTTH', 'Appareil de test et localisation de défauts fibre.', 'Multi-marques', 'otdr-fibre.jpg', 'express_europe'),
                ('Module SFP+ 10Gbps', 'Fibre optique & FTTH', 'Transceiver optique 10G.', 'Multi-marques', 'module-sfp-10g.jpg', 'stock_dakar'),
                ('Câble Fibre G.652D', 'Fibre optique & FTTH', 'Câble optique pour backbone et FTTH.', 'Multi-marques', 'cable-fibre-ftth.jpg', 'stock_dakar'),
                ('Ubiquiti UniFi U6 Pro', 'Wi-Fi & radio', 'Point d’accès Wi-Fi 6.', 'Ubiquiti', 'unifi-u6-pro.jpg', 'stock_dakar'),
                ('Ubiquiti UniFi U7 Pro', 'Wi-Fi & radio', 'Point d’accès Wi-Fi 7.', 'Ubiquiti', 'unifi-u7-pro.jpg', 'express_europe'),
                ('Téléphone IP Yealink T46U', 'Serveurs & VoIP', 'Téléphone IP professionnel.', 'Yealink', 'yealink-t46u.jpg', 'grade_a'),
                ('Serveur Dell PowerEdge R640', 'Serveurs & VoIP', 'Serveur rack 1U pour datacenter.', 'Dell EMC', 'dell-r640.jpg', 'grade_a'),
                ('Caméra IP Dôme PoE 4MP', 'Serveurs & VoIP', 'Caméra réseau PoE 4 MP.', 'Hikvision', 'hikvision-cam.jpg', 'stock_dakar'),
                ('Baie Murale 19 pouces 12U', 'Serveurs & VoIP', 'Coffret réseau mural 12U.', 'Multi-marques', 'baie-reseau-12u.jpg', 'stock_dakar')
            ]
            db.executemany('INSERT INTO products(name,category,description,brand,image,badge) VALUES(?,?,?,?,?,?)', demo)

        db.commit()
    finally:
        db.close()