import sqlite3

def get_db(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection

def init_db(path):
    db = get_db(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        description TEXT NOT NULL,
        brand TEXT DEFAULT 'Multi-marques',
        image TEXT DEFAULT 'mikrotik-rb5009.jpg'
    );
    CREATE TABLE IF NOT EXISTS quotations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        company TEXT,
        email TEXT NOT NULL,
        phone TEXT,
        country TEXT,
        product TEXT NOT NULL,
        quantity TEXT,
        details TEXT,
        status TEXT DEFAULT 'Nouveau',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)
    cols = [r[1] for r in db.execute("PRAGMA table_info(products)").fetchall()]
    if "image" not in cols:
        db.execute("ALTER TABLE products ADD COLUMN image TEXT DEFAULT 'mikrotik-rb5009.jpg'")
    qcols = [r[1] for r in db.execute("PRAGMA table_info(quotations)").fetchall()]
    if "status" not in qcols:
        db.execute("ALTER TABLE quotations ADD COLUMN status TEXT DEFAULT 'Nouveau'")

    count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        demo = [
            ("MikroTik RouterBOARD RB5009UG+S+IN", "Routage & switching", "Routeur haute performance : 7x Gigabit, 1x 2.5G, 1x 10G SFP+, RouterOS v7.", "MikroTik", "mikrotik-rb5009.jpg"),
            ("MikroTik Cloud Core Router CCR2004", "Routage & switching", "Routeur cœur de réseau 1U : 12x ports 10G SFP+, 2x 25G SFP28, alimentation redondante.", "MikroTik", "mikrotik-ccr2004.jpg"),
            ("Cisco Catalyst 2960-X 24-Port PoE+", "Routage & switching", "Switch administrable L2/L3 avec 24 ports Gigabit PoE+ (370W) et 4 uplinks SFP.", "Cisco", "cisco-2960x.jpg"),
            ("Cisco Catalyst 9200L 48-Port PoE+", "Routage & switching", "Commutateur entreprise haute densité : 48 ports Gigabit PoE+ (740W) et 4x 1G SFP.", "Cisco", "cisco-c9200l.jpg"),
            ("MikroTik Cloud Router Switch CRS326", "Routage & switching", "Switch rackable 1U : 24 ports Gigabit Ethernet et 2 cages 10G SFP+ (Dual Boot SwOS/RouterOS).", "MikroTik", "mikrotik-crs326.jpg"),
            ("Soudeuse Fibre Optique Signal Fire AI-9", "Fibre optique & FTTH", "Soudeuse à 6 moteurs avec alignement cœur à cœur, soudure 5s, VFL et wattmètre intégrés.", "Signal Fire", "signalfire-ai9.jpg"),
            ("Réflectomètre Optique OTDR Portable", "Fibre optique & FTTH", "Testeur de liaison fibre optique 1310/1550 nm avec écran tactile couleur et localisation de défauts.", "Multi-marques", "otdr-fibre.jpg"),
            ("Module SFP+ 10Gbps Fibre Optique (Paire)", "Fibre optique & FTTH", "Transceivers optiques 10GBASE-SR/LR connecteur LC duplex compatibles MikroTik, Cisco et Ubiquiti.", "Multi-marques", "module-sfp-10g.jpg"),
            ("Câble Fibre Optique Monomode G.652D", "Fibre optique & FTTH", "Câble optique extérieur/intérieur haute résistance pour déploiement backbone et réseaux FTTH.", "Multi-marques", "cable-fibre-ftth.jpg"),
            ("Borne Wi-Fi 6 Ubiquiti UniFi U6 Pro", "Wi-Fi & radio", "Point d'accès plafond Dual-Band Wi-Fi 6 (5.3 Gbps), idéal pour bureaux et hôtels haute densité.", "Ubiquiti", "unifi-u6-pro.jpg"),
            ("Borne Wi-Fi 7 Ubiquiti UniFi U7 Pro", "Wi-Fi & radio", "Point d'accès nouvelle génération Tri-Band Wi-Fi 7 (6 GHz) avec port uplink 2.5GbE PoE+.", "Ubiquiti", "unifi-u7-pro.jpg"),
            ("Téléphone IP Gigabit Yealink SIP-T46U", "Serveurs & VoIP", "Poste téléphonique VoIP exécutif avec écran couleur 4.3\", 16 comptes SIP et double port GbE PoE.", "Yealink", "yealink-t46u.jpg"),
            ("Serveur Rack 1U Dell PowerEdge R640", "Serveurs & VoIP", "Serveur datacenter 1U bi-processeur avec alimentation redondante pour virtualisation et cœur télécom.", "Dell EMC", "dell-r640.jpg"),
            ("Caméra IP Dôme PoE 4MP IR", "Serveurs & VoIP", "Caméra de vidéosurveillance réseau 4 Mégapixels vision nocturne infrarouge, étanche IP67, PoE.", "Hikvision", "hikvision-cam.jpg"),
            ("Baie Murale 19\" 12U Porte Vitrée", "Serveurs & VoIP", "Coffret réseau mural 19 pouces 12U avec porte vitrée verrouillable et panneaux latéraux amovibles.", "Multi-marques", "baie-reseau-12u.jpg"),
        ]
        db.executemany(
            "INSERT INTO products (name, category, description, brand, image) VALUES (?, ?, ?, ?, ?)",
            demo,
        )
    db.commit()
    db.close()
