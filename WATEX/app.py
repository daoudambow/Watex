# ==============================================================================
# WATEX TELECOM — Application Flask
# Point d'entrée : app.py
# Base de données : Neon PostgreSQL (prod) ou SQLite (dev)
# Déploiement : Render
# ==============================================================================

import csv
import html
import io
import json
import os
import re
import secrets
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import requests
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from functools import wraps
from pathlib import Path
from PIL import Image

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_db, init_db

# ==============================================================================
# CONFIGURATION
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Détecte si on tourne sur Render ou en production
IS_PRODUCTION = os.environ.get("FLASK_ENV") == "production" or bool(os.environ.get("RENDER"))

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)

# ProxyFix : nécessaire derrière un reverse proxy (Render)
PROXY_COUNT = int(os.environ.get("PROXY_COUNT", "1" if IS_PRODUCTION else "0"))
if PROXY_COUNT > 0:
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=PROXY_COUNT,
        x_proto=PROXY_COUNT,
        x_host=PROXY_COUNT,
    )

# --- Clé secrète (sessions, tokens) ---
_secret = os.environ.get("SECRET_KEY")
if not _secret:
    if IS_PRODUCTION:
        raise RuntimeError(
            "SECRET_KEY est obligatoire en production. "
            "Générez-la avec : python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    _secret = secrets.token_hex(32)
    app.logger.warning(
        "SECRET_KEY absente : clé aléatoire générée (DEV uniquement). "
        "En production, définissez SECRET_KEY."
    )
app.secret_key = _secret

# --- Configuration des sessions ---
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,  # 6 Mo max par upload
)

# --- Upload d'images ---
UPLOAD_DIR = BASE_DIR / "static" / "img" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

# --- Administration ---
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME") or os.environ.get("ADMIN_USER") or "admin"

_login_path_env = os.environ.get("ADMIN_LOGIN_PATH", "").strip().strip("/")
ADMIN_LOGIN_PATH = "/" + (_login_path_env or "wtx-acces-prive")
if IS_PRODUCTION and not _login_path_env:
    app.logger.warning(
        "ADMIN_LOGIN_PATH non défini : l'adresse par défaut (visible dans le code) est utilisée. "
        "Définissez ADMIN_LOGIN_PATH sur Render."
    )

ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()

if IS_PRODUCTION:
    if not ADMIN_PASSWORD_HASH:
        raise RuntimeError(
            "ADMIN_PASSWORD_HASH est obligatoire en production. "
            "Générez-le avec : python -c \"from werkzeug.security import generate_password_hash; "
            "print(generate_password_hash('VotreMotDePasseFort'))\""
        )
    if not ADMIN_PASSWORD_HASH.startswith(("pbkdf2:", "scrypt:", "argon2:")):
        raise RuntimeError("ADMIN_PASSWORD_HASH doit être un hash Werkzeug valide.")
    ADMIN_PASSWORD = ""
else:
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or os.environ.get("ADMIN_PASS") or ""
    if not ADMIN_PASSWORD and not ADMIN_PASSWORD_HASH:
        app.logger.warning(
            "DEV : ni ADMIN_PASSWORD ni ADMIN_PASSWORD_HASH définis → espace admin fermé. "
            "Définissez ADMIN_PASSWORD pour tester en local."
        )

# --- Coordonnées de contact ---
WHATSAPP_NUMBER = os.environ.get("WHATSAPP_NUMBER", "+221771434837")
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "contact@watextelecom.com")
ADMIN_NOTIFY_EMAIL = os.environ.get("ADMIN_NOTIFY_EMAIL", "").strip()
if not ADMIN_NOTIFY_EMAIL:
    app.logger.warning(
        "ADMIN_NOTIFY_EMAIL non défini : vous ne serez PAS prévenu par e-mail des nouvelles demandes."
    )

# --- Infos de l'entreprise (variables d'environnement, modifiables sans toucher au code) ---
COMPANY = {
    "name": os.environ.get("COMPANY_NAME", "WATEX TELECOM").strip(),
    "legal_form": os.environ.get("COMPANY_LEGAL_FORM", "").strip(),
    "ninea": os.environ.get("COMPANY_NINEA", "").strip(),
    "rccm": os.environ.get("COMPANY_RCCM", "").strip(),
    "address": os.environ.get("COMPANY_ADDRESS", "").strip(),
    "hours": os.environ.get("COMPANY_HOURS", "").strip(),
    "contact_person": os.environ.get("COMPANY_CONTACT_PERSON", "").strip(),
    "contact_title": os.environ.get("COMPANY_CONTACT_TITLE", "").strip(),
    "test_process": os.environ.get("COMPANY_TEST_PROCESS", "").strip(),
    "grade_definition": os.environ.get("COMPANY_GRADE_DEFINITION", "").strip(),
    "warranty_terms": os.environ.get("COMPANY_WARRANTY_TERMS", "").strip(),
}
QUOTE_SLA = os.environ.get("QUOTE_SLA", "2 heures ouvrées").strip()
SHOW_ACCOUNTS = os.environ.get("SHOW_ACCOUNTS", "1").strip().lower() in {"1", "true", "yes"}

# --- E-mail (SMTP ou Brevo) ---
SMTP_HOST = os.environ.get("SMTP_HOST") or os.environ.get("MAIL_SERVER") or "smtp.gmail.com"
SMTP_PORT = int(os.environ.get("SMTP_PORT") or os.environ.get("MAIL_PORT") or 587)
SMTP_USER = os.environ.get("SMTP_USER") or os.environ.get("MAIL_USERNAME") or ""
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD") or os.environ.get("MAIL_PASSWORD") or ""
SMTP_FROM = (
    os.environ.get("SMTP_FROM")
    or os.environ.get("MAIL_DEFAULT_SENDER")
    or (f"WATEX TELECOM <{SMTP_USER}>" if SMTP_USER else "WATEX TELECOM <no-reply@watextelecom.com>")
)
SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "0").strip().lower() in {"1", "true", "yes"}
MAIL_PROVIDER = os.environ.get("MAIL_PROVIDER", "smtp").strip().lower()
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
BREVO_SENDER_EMAIL = os.environ.get("BREVO_SENDER_EMAIL", "").strip()
APP_BASE_URL = os.environ.get("APP_BASE_URL", "https://watextelecom.com").strip().rstrip("/")

ALLOW_INLINE_VERIFY = os.environ.get("ALLOW_INLINE_VERIFY", "0").strip().lower() in {"1", "true", "yes"}

# --- Tokens (vérification email, reset mot de passe) ---
EMAIL_TOKEN_SALT = "watex-email-verify-v1"
EMAIL_TOKEN_MAX_AGE = 1800      # 30 min
RESET_TOKEN_SALT = "watex-password-reset-v1"
RESET_TOKEN_MAX_AGE = 3600      # 1 h
ACTIVE_WINDOW_MINUTES = 15      # "en ligne" si vu il y a < 15 min
MIN_PASSWORD_LENGTH = 10
MAX_QUOTE_LINES = 15
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# --- Badges affichés sur les cartes produit ---
BADGE_CATALOG = {
    "stock_dakar": {"label": "Stock Dakar (24h)", "css": "badge-dakar"},
    "express_europe": {"label": "Express Europe (5-7j)", "css": "badge-europe"},
    "grade_a": {"label": "Reconditionné testé · garantie 6 mois", "css": "badge-grade"},
}

# --- États possibles d'un produit ---
PRODUCT_STATES = {
    "neuf": "Neuf",
    "reconditionne": "Reconditionné testé",
}

# --- Catégories connues (affichées même si vides) ---
KNOWN_CATEGORIES = [
    {"name": "Routage & switching", "icon": "⇄", "desc": "Routeurs cœur, switches managés PoE+ et équipements d'accès."},
    {"name": "Fibre optique & FTTH", "icon": "◈", "desc": "Soudeuses, OTDR, câbles fibre et modules SFP/SFP+."},
    {"name": "Wi-Fi & radio", "icon": "◉", "desc": "Points d'accès Wi-Fi 6 et Wi-Fi 7 pour entreprises."},
    {"name": "Serveurs & VoIP", "icon": "▤", "desc": "Serveurs rack et téléphonie IP professionnelle."},
    {"name": "Infrastructure & énergie", "icon": "⚡", "desc": "Baies et coffrets réseau 19 pouces."},
    {"name": "Sécurité & accès", "icon": "🛡", "desc": "Caméras IP PoE et équipements de sécurité réseau."},
]

# --- Statuts et options des demandes de devis ---
QUOTE_STATUSES = ["Nouveau", "En cours", "Envoyé", "Archivé"]
QUOTE_CLIENT_TYPES = [
    "Fournisseur d'accès / opérateur",
    "Intégrateur / installateur",
    "Banque / institution",
    "PME / autre entreprise",
    "Particulier",
]
QUOTE_DELAYS = [
    "Urgent (24-48 h, stock Dakar)",
    "Cette semaine",
    "Sous 2 semaines (commande Europe)",
    "Projet à planifier",
]
QUOTE_CONDITIONS = [
    "Neuf ou reconditionné",
    "Neuf uniquement",
    "Reconditionné uniquement",
]

# --- Variables globales internes ---
_DB_INITIALIZED = False
_DB_INIT_LOCK = threading.Lock()
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16))
FORMSPREE_ENDPOINT = os.environ.get("FORMSPREE_ENDPOINT", "").strip()
_RATE_CLEAN_INTERVAL = 300
_rate_last_clean = 0.0


# ==============================================================================
# OUTILS
# ==============================================================================
def ensure_db_initialized():
    """Initialise la base une seule fois au démarrage."""
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with _DB_INIT_LOCK:
        if _DB_INITIALIZED:
            return
        try:
            init_db()
            _DB_INITIALIZED = True
        except TypeError:
            try:
                init_db(app.config.get("DATABASE"))
                _DB_INITIALIZED = True
            except Exception as e:
                app.logger.error(f"Erreur d'initialisation de la base : {e}")
        except Exception as e:
            app.logger.error(f"Erreur d'initialisation de la base : {e}")


def _rate_limited(key: str, limit: int, window_seconds: int) -> bool:
    """Retourne True si la clé a dépassé le quota dans la fenêtre donnée."""
    global _rate_last_clean
    now = time.time()
    cutoff = now - window_seconds
    db = get_db()
    try:
        if now - _rate_last_clean > _RATE_CLEAN_INTERVAL:
            db.execute("DELETE FROM rate_limits WHERE ts < ?", (now - 86400,))
            db.commit()
            _rate_last_clean = now

        row = db.execute(
            "SELECT COUNT(*) AS n FROM rate_limits WHERE key = ? AND ts >= ?",
            (key, cutoff),
        ).fetchone()
        if (row["n"] if row else 0) >= limit:
            db.commit()
            return True
        db.execute("INSERT INTO rate_limits (key, ts) VALUES (?, ?)", (key, now))
        db.commit()
        return False
    finally:
        db.close()


def _client_ip() -> str:
    return request.remote_addr or "?"


def _clean(value, max_len: int) -> str:
    return (value or "").strip()[:max_len]


def _clean_line(value, max_len: int) -> str:
    return re.sub(r"[\r\n\t]+", " ", (value or "")).strip()[:max_len]


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if not local:
        return "***@" + domain
    return f"{local[0]}***@{domain}"


def _mask_ip(ip: str) -> str:
    if not ip or ip == "?":
        return "?"
    if ":" in ip:
        parts = ip.split(":")
        return ":".join(parts[:3]) + ":…"
    parts = ip.split(".")
    if len(parts) == 4:
        return f"{parts[0]}.{parts[1]}.{parts[2]}.xxx"
    return ip


def _safe_referrer() -> str:
    ref = request.referrer
    if ref and urllib.parse.urlparse(ref).netloc == request.host:
        return ref
    return url_for("index")


def _parse_timestamp(value):
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_user_online(last_seen_value) -> bool:
    dt = _parse_timestamp(last_seen_value)
    if not dt:
        return False
    return (datetime.now(timezone.utc) - dt) <= timedelta(minutes=ACTIVE_WINDOW_MINUTES)


def _allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _looks_like_image(stream, ext: str) -> bool:
    """Vérifie les magic bytes du fichier (évite les faux .jpg)."""
    head = stream.read(16)
    stream.seek(0)
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


def _save_uploaded_image(file_storage) -> str | None:
    """Redimensionne et convertit l'image en WebP pour économiser de la bande passante."""
    if not file_storage or not file_storage.filename:
        return None
    if not _allowed_file(file_storage.filename):
        return None
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    if not _looks_like_image(file_storage.stream, ext):
        return None

    safe_name = f"{secrets.token_hex(12)}.webp"
    file_path = UPLOAD_DIR / safe_name

    try:
        img = Image.open(file_storage.stream)
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        max_width = 800
        if img.width > max_width:
            ratio = max_width / img.width
            new_height = int(img.height * ratio)
            img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)
        img.save(file_path, "WEBP", quality=85, optimize=True)
        return f"uploads/{safe_name}"
    except Exception as e:
        app.logger.error(f"Erreur optimisation image : {e}")
        fallback_name = f"{secrets.token_hex(12)}.{ext}"
        file_storage.seek(0)
        file_storage.save(UPLOAD_DIR / fallback_name)
        return f"uploads/{fallback_name}"


def _delete_uploaded_image_if_unused(db, image_rel: str):
    rel = (image_rel or "").strip().lstrip("/")
    if not rel.startswith("uploads/"):
        return
    in_use = db.execute("SELECT 1 FROM products WHERE image = ? LIMIT 1", (rel,)).fetchone()
    if in_use:
        return
    target = (UPLOAD_DIR / Path(rel).name).resolve()
    if target.parent == UPLOAD_DIR.resolve() and target.is_file():
        try:
            target.unlink()
        except OSError as exc:
            app.logger.warning(f"Suppression image impossible ({target}) : {exc}")


def _csv_safe(value) -> str:
    """Protège contre l'injection CSV (formules Excel)."""
    text = "" if value is None else str(value)
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def _clean_next(raw: str | None) -> str:
    candidate = (raw or "").strip()
    if candidate.startswith("/") and not candidate.startswith("//") and "\\" not in candidate:
        return candidate
    return ""


def _safe_next_url(raw_next: str | None) -> str:
    return _clean_next(raw_next) or url_for("quote")


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(app.secret_key, salt=salt)


def _build_verify_url(token: str) -> str:
    if APP_BASE_URL:
        return f"{APP_BASE_URL}{url_for('verify_email', token=token)}"
    return url_for("verify_email", token=token, _external=True)


def _build_reset_url(token: str) -> str:
    if APP_BASE_URL:
        return f"{APP_BASE_URL}{url_for('reset_password', token=token)}"
    return url_for("reset_password", token=token, _external=True)


def _format_whatsapp_display(raw_number: str) -> tuple[str, str]:
    digits = "".join(ch for ch in (raw_number or "") if ch.isdigit())
    wa_url = f"https://wa.me/{digits}" if digits else ""
    display = f"+{digits}" if digits else (raw_number or "+221 77 143 48 37")
    return display, wa_url


def _validate_password(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LENGTH} caractères."
    if len(password) > 128:
        return "Le mot de passe est trop long (128 caractères maximum)."
    return None


# --- Cache des catégories actives (rafraîchi toutes les 60 s) ---
_CAT_CACHE = {"ts": 0.0, "data": None}


def get_active_categories():
    now = time.time()
    if _CAT_CACHE["data"] is not None and now - _CAT_CACHE["ts"] < 60:
        return _CAT_CACHE["data"]
    try:
        db = get_db()
        try:
            rows = db.execute("SELECT category, COUNT(*) AS n FROM products GROUP BY category").fetchall()
        finally:
            db.close()
    except Exception:
        return KNOWN_CATEGORIES
    counts = {r["category"]: r["n"] for r in rows if r["category"]}
    known_names = {c["name"] for c in KNOWN_CATEGORIES}
    result = [{**c, "count": counts[c["name"]]} for c in KNOWN_CATEGORIES if counts.get(c["name"])]
    for name, n in counts.items():
        if name not in known_names:
            result.append({"name": name, "icon": "▣", "desc": "", "count": n})
    _CAT_CACHE.update(ts=now, data=result)
    return result


def _invalidate_category_cache():
    _CAT_CACHE["data"] = None


# --- Filtres Jinja personnalisés ---
@app.template_filter("fcfa")
def fcfa_filter(value):
    """Formate un entier en FCFA avec espaces : 185000 -> '185 000'."""
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return ""


@app.template_filter("specs_list")
def specs_list_filter(text):
    """Découpe un bloc 'Clé: Valeur' en paires (k, v)."""
    pairs = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            pairs.append((k.strip(), v.strip()))
        else:
            pairs.append(("", line))
    return pairs


# ==============================================================================
# E-MAIL
# ==============================================================================
def _send_via_smtp(to_email: str, subject: str, text_body: str, html_body: str | None = None):
    if not SMTP_HOST or not SMTP_USER or not SMTP_PASSWORD:
        raise RuntimeError("Configuration SMTP incomplète.")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    if SMTP_USE_SSL or SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15, context=context) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)


def _send_via_brevo(to_email: str, subject: str, text_body: str, html_body: str | None = None):
    if not BREVO_API_KEY:
        raise RuntimeError("BREVO_API_KEY manquante.")
    name, addr = parseaddr(SMTP_FROM)
    sender_email = BREVO_SENDER_EMAIL or addr
    if not sender_email:
        raise RuntimeError("Expéditeur Brevo manquant (BREVO_SENDER_EMAIL).")
    payload = {
        "sender": {"name": name or "WATEX TELECOM", "email": sender_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": html_body or ("<pre style=\"font-family:inherit\">" + html.escape(text_body) + "</pre>"),
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": BREVO_API_KEY, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"Brevo a répondu HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Brevo HTTP {exc.code} : {detail}") from exc


def _send_email(to_email: str, subject: str, text_body: str, html_body: str | None = None):
    if MAIL_PROVIDER == "brevo":
        _send_via_brevo(to_email, subject, text_body, html_body)
    else:
        _send_via_smtp(to_email, subject, text_body, html_body)


def _send_async(to_email: str, subject: str, text_body: str, html_body: str | None = None):
    subject = re.sub(r"[\r\n]+", " ", subject)

    def _job():
        try:
            _send_email(to_email, subject, text_body, html_body)
        except Exception as exc:
            app.logger.error(f"Échec envoi e-mail vers {_mask_email(to_email)} ({subject}) : {exc}")

    threading.Thread(target=_job, daemon=True).start()


def _email_shell(inner_html: str) -> str:
    wa_display, _ = _format_whatsapp_display(WHATSAPP_NUMBER)
    return f"""
    <div style="font-family: Arial, sans-serif; color: #0f172a; line-height: 1.6; max-width: 600px; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
        {inner_html}
        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;">
        <p style="font-size: 12px; color: #94a3b8; margin: 0;">WATEX TELECOM Sénégal — {html.escape(CONTACT_EMAIL)} | WhatsApp : {html.escape(wa_display)}</p>
    </div>
    """


def _verification_email_content(full_name: str, verify_url: str) -> tuple[str, str, str]:
    subject = "Confirmation de votre compte Espace Pro — WATEX TELECOM"
    wa_display, _wa_url = _format_whatsapp_display(WHATSAPP_NUMBER)
    text_body = (
        f"Bonjour {full_name},\n\n"
        f"Bienvenue chez WATEX TELECOM (West Africa Telecom Exchange) !\n"
        f"Veuillez confirmer votre adresse e-mail via ce lien (valable 30 min) :\n\n"
        f"{verify_url}\n\n"
        f"Contact WATEX TELECOM : {CONTACT_EMAIL} | WhatsApp : {wa_display}\n"
    )
    safe_name = html.escape(full_name)
    safe_url = html.escape(verify_url, quote=True)
    html_body = _email_shell(f"""
        <h2 style="color: #0284c7; margin-top: 0;">Bienvenue chez WATEX TELECOM</h2>
        <p>Bonjour <strong>{safe_name}</strong>,</p>
        <p>Votre compte professionnel a été créé sur <strong>WATEX TELECOM (West Africa Telecom Exchange)</strong>.</p>
        <p>Pour finaliser l'activation de votre accès, cliquez sur le bouton ci-dessous :</p>
        <p style="margin: 25px 0;">
            <a href="{safe_url}" style="background: #0284c7; color: #ffffff; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold; display: inline-block;">
                Confirmer mon compte pro
            </a>
        </p>
        <p style="font-size: 13px; color: #64748b;">Ce lien est valable 30 minutes.</p>
    """)
    return subject, text_body, html_body


def send_verification_email(to_email: str, full_name: str, verify_url: str) -> tuple[bool, str]:
    subject, text_body, html_body = _verification_email_content(full_name, verify_url)
    try:
        _send_email(to_email, subject, text_body, html_body)
        return True, ""
    except Exception as exc:
        app.logger.error(f"Échec envoi e-mail vers {_mask_email(to_email)} : {exc}")
        return False, str(exc)


def send_verification_email_async(to_email: str, full_name: str, verify_url: str) -> None:
    subject, text_body, html_body = _verification_email_content(full_name, verify_url)
    _send_async(to_email, subject, text_body, html_body)


def send_reset_email(to_email: str, full_name: str, reset_url: str):
    subject = "Réinitialisation de votre mot de passe — WATEX TELECOM"
    text_body = (
        f"Bonjour {full_name},\n\n"
        f"Vous avez demandé à réinitialiser votre mot de passe WATEX TELECOM.\n"
        f"Cliquez sur ce lien (valable 1 heure, utilisable une seule fois) :\n\n{reset_url}\n\n"
        f"Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n"
    )
    html_body = _email_shell(f"""
        <h2 style="color: #0284c7; margin-top: 0;">Réinitialisation du mot de passe</h2>
        <p>Bonjour <strong>{html.escape(full_name)}</strong>,</p>
        <p>Cliquez ci-dessous pour choisir un nouveau mot de passe (lien valable 1 heure, usage unique) :</p>
        <p style="margin: 25px 0;">
            <a href="{html.escape(reset_url, quote=True)}" style="background: #0284c7; color: #ffffff; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold; display: inline-block;">
                Choisir un nouveau mot de passe
            </a>
        </p>
        <p style="font-size: 13px; color: #64748b;">Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.</p>
    """)
    _send_async(to_email, subject, text_body, html_body)


def _format_items_text(items: list) -> str:
    if not items:
        return "  (voir précisions)"
    return "\n".join(f"  - {it['quantity']} × {it['product']}" for it in items)


def notify_admin_new_quote(data: dict):
    """Prévient l'admin d'une nouvelle demande de cotation."""
    if not ADMIN_NOTIFY_EMAIL:
        return
    body = (
        f"Nouvelle demande de cotation WATEX TELECOM — {data['reference']}\n\n"
        f"Nom : {data['name']}\n"
        f"Entreprise : {data['company']}\n"
        f"Type de structure : {data['client_type'] or '-'}\n"
        f"E-mail : {data['email']}\n"
        f"Téléphone : {data['phone']}\n"
        f"Livraison : {data['country']}\n"
        f"Délai souhaité : {data['delay'] or '-'}\n"
        f"État accepté : {data['condition_pref'] or '-'}\n\n"
        f"Équipements :\n{_format_items_text(data['items'])}\n\n"
        f"Précisions :\n{data['details'] or '-'}\n\n"
        f"Réponse promise : sous {QUOTE_SLA}.\n"
        f"Gérer : {APP_BASE_URL}/admin\n"
    )
    _send_async(ADMIN_NOTIFY_EMAIL, f"[WATEX TELECOM] {data['reference']} — {data['name']} ({data['company']})", body)


def send_quote_confirmation_to_client(data: dict):
    """Envoie au client la confirmation de sa demande avec sa référence."""
    subject = f"Votre demande {data['reference']} a bien été reçue — WATEX TELECOM"
    wa_display, _ = _format_whatsapp_display(WHATSAPP_NUMBER)
    text_body = (
        f"Bonjour {data['name']},\n\n"
        f"Nous avons bien reçu votre demande {data['reference']}.\n"
        f"Votre facture proforma vous sera transmise sous {QUOTE_SLA}.\n\n"
        f"Récapitulatif :\n{_format_items_text(data['items'])}\n"
        f"Livraison : {data['country']}\n"
        f"Délai souhaité : {data['delay'] or '-'}\n\n"
        f"Une question ? WhatsApp {wa_display} ou {CONTACT_EMAIL} (rappelez la référence {data['reference']}).\n"
    )
    rows = "".join(
        f"<li>{it['quantity']} × {html.escape(it['product'])}</li>" for it in data["items"]
    ) or "<li>Voir vos précisions</li>"
    html_body = _email_shell(f"""
        <h2 style="color: #0284c7; margin-top: 0;">Demande {html.escape(data['reference'])} reçue</h2>
        <p>Bonjour <strong>{html.escape(data['name'])}</strong>,</p>
        <p>Votre facture proforma vous sera transmise sous <strong>{html.escape(QUOTE_SLA)}</strong>.</p>
        <p><strong>Récapitulatif :</strong></p>
        <ul>{rows}</ul>
        <p>Livraison : {html.escape(data['country'])}<br>Délai souhaité : {html.escape(data['delay'] or '-')}</p>
        <p style="font-size: 13px; color: #64748b;">Rappelez la référence {html.escape(data['reference'])} pour toute question.</p>
    """)
    _send_async(data["email"], subject, text_body, html_body)


def _generate_verify_token(email: str) -> str:
    return _serializer(EMAIL_TOKEN_SALT).dumps(email.strip().lower())


def _verify_email_token(token: str) -> str | None:
    try:
        email = _serializer(EMAIL_TOKEN_SALT).loads(token, max_age=EMAIL_TOKEN_MAX_AGE)
        return str(email).strip().lower()
    except (SignatureExpired, BadSignature):
        return None


def _generate_reset_token(email: str, password_hash: str) -> str:
    return _serializer(RESET_TOKEN_SALT).dumps({"e": email.strip().lower(), "h": password_hash[-16:]})


def _load_reset_token(token: str) -> dict | None:
    try:
        data = _serializer(RESET_TOKEN_SALT).loads(token, max_age=RESET_TOKEN_MAX_AGE)
        if isinstance(data, dict) and "e" in data and "h" in data:
            return data
    except (SignatureExpired, BadSignature):
        pass
    return None


# ==============================================================================
# ADMIN : OUTILS
# ==============================================================================
def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            abort(404)
        return fn(*args, **kwargs)
    return wrapper


def _verify_admin_password(password: str) -> bool:
    if ADMIN_PASSWORD_HASH:
        return check_password_hash(ADMIN_PASSWORD_HASH, password)
    if not ADMIN_PASSWORD:
        return False
    return secrets.compare_digest(password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8"))


# ==============================================================================
# HOOKS
# ==============================================================================
@app.before_request
def _before_request():
    """Vérifie CSRF, charge l'utilisateur courant, initialise la base."""
    if request.endpoint in {"static", "healthz", "robots_txt", "sitemap_xml"}:
        return None

    ensure_db_initialized()

    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(24)
    if request.method == "POST":
        sent_token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("csrf_token")
        if not sent_token or not expected or not secrets.compare_digest(sent_token, expected):
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "Jeton de sécurité invalide ou expiré."}), 403
            flash("Session ou jeton de sécurité expiré. Veuillez réessayer.", "error")
            return redirect(_safe_referrer())

    g.current_user = None
    user_id = session.get("user_id")
    if user_id:
        db = get_db()
        try:
            row = db.execute(
                """
                SELECT id, full_name, company, email, phone, country, is_verified, last_seen, created_at
                FROM users
                WHERE id = ?
                """,
                (user_id,),
            ).fetchone()
            if row and row["is_verified"]:
                g.current_user = dict(row) if not isinstance(row, dict) else row
                last = _parse_timestamp(row["last_seen"])
                if not last or (datetime.now(timezone.utc) - last) > timedelta(seconds=60):
                    db.execute("UPDATE users SET last_seen = CURRENT_TIMESTAMP WHERE id = ?", (user_id,))
                    db.commit()
            else:
                session.pop("user_id", None)
        finally:
            db.close()
    return None


@app.after_request
def _security_headers(resp):
    """Ajoute les en-têtes de sécurité HTTP."""
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "script-src 'self' 'unsafe-inline'; frame-ancestors 'self'",
    )
    if IS_PRODUCTION:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    path = request.path
    if (
        path.startswith("/admin")
        or path == ADMIN_LOGIN_PATH
        or path in {"/login", "/register"}
        or path.startswith(("/reinitialiser", "/devis/merci", "/verify-email"))
    ):
        resp.headers["Cache-Control"] = "no-store"
    if path.startswith("/admin") or path == ADMIN_LOGIN_PATH:
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@app.errorhandler(413)
def _too_large(_e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Fichier trop volumineux (6 Mo maximum)."}), 413
    flash("Fichier trop volumineux (6 Mo maximum).", "error")
    return redirect(url_for("admin_dashboard") if session.get("is_admin") else url_for("index"))


@app.errorhandler(404)
def _page_not_found(_e):
    return (
        "<!DOCTYPE html><html lang='fr'><head><meta charset='UTF-8'><title>Page introuvable</title>"
        "<style>body{font-family:sans-serif;display:flex;align-items:center;justify-content:center;"
        "height:100vh;margin:0;background:#f8fafc;color:#0f172a;text-align:center}"
        "a{color:#0284c7;font-weight:bold;text-decoration:none}</style></head>"
        "<body><div><h1>404</h1><p>Cette page n'existe pas.</p><a href='/'>Retour à l'accueil</a></div></body></html>",
        404,
    )


@app.errorhandler(500)
def _server_error(exc):
    app.logger.error(f"Erreur 500 : {exc}")
    return (
        "<!DOCTYPE html><html lang='fr'><head><meta charset='UTF-8'><title>Erreur — WATEX TELECOM</title>"
        "<style>body{font-family:sans-serif;display:flex;align-items:center;justify-content:center;"
        "height:100vh;margin:0;background:#f8fafc;color:#0f172a;text-align:center}"
        "a{color:#0284c7;font-weight:bold;text-decoration:none}</style></head>"
        "<body><div><h1>Une erreur est survenue</h1><p>Réessayez dans un instant ou écrivez-nous sur "
        "WhatsApp.</p><a href='/'>Retour à l'accueil</a></div></body></html>",
        500,
    )


@app.context_processor
def inject_globals():
    """Variables disponibles dans tous les templates."""
    return {
        "csrf_token": lambda: session.get("csrf_token", ""),
        "current_user": getattr(g, "current_user", None),
        "whatsapp_number": WHATSAPP_NUMBER,
        "badge_catalog": BADGE_CATALOG,
        "product_states": PRODUCT_STATES,
        "categories": get_active_categories(),
        "company": COMPANY,
        "contact_email": CONTACT_EMAIL,
        "quote_sla": QUOTE_SLA,
        "show_accounts": SHOW_ACCOUNTS,
    }


# ==============================================================================
# ROUTES PUBLIQUES
# ==============================================================================
@app.get("/healthz")
def healthz():
    try:
        db = get_db()
        try:
            db.execute("SELECT 1").fetchone()
        finally:
            db.close()
        return jsonify({"status": "ok"}), 200
    except Exception as exc:
        app.logger.error(f"healthz : {exc}")
        return jsonify({"status": "error"}), 500


@app.get("/google1ad3075757cd0530.html")
def google_verif():
    return render_template("google1ad3075757cd0530.html")


@app.get("/robots.txt")
def robots_txt():
    return (
        render_template("robots.txt", base_url=APP_BASE_URL),
        200,
        {"Content-Type": "text/plain; charset=utf-8"},
    )


@app.get("/sitemap.xml")
def sitemap_xml():
    db = get_db()
    try:
        products = [
            dict(r)
            for r in db.execute(
                "SELECT id, category, brand FROM products ORDER BY id ASC"
            ).fetchall()
        ]
    finally:
        db.close()
    categories = sorted({p["category"] for p in products if p["category"]})
    brands = sorted({p["brand"] for p in products if p["brand"]})
    return (
        render_template(
            "sitemap.xml",
            base_url=APP_BASE_URL,
            products=products,
            categories=categories,
            brands=brands,
        ),
        200,
        {"Content-Type": "application/xml; charset=utf-8"},
    )


@app.get("/")
def index():
    db = get_db()
    try:
        featured = [dict(r) for r in db.execute("SELECT * FROM products ORDER BY id ASC LIMIT 6").fetchall()]
    finally:
        db.close()
    return render_template("index.html", categories=get_active_categories(), featured=featured)


@app.get("/catalogue")
def catalogue():
    selected_category = request.args.get("category", "").strip()
    selected_badge = request.args.get("badge", "").strip()
    q = request.args.get("q", "").strip()[:100]

    sql = "SELECT * FROM products WHERE 1=1"
    params = []
    if selected_category:
        sql += " AND category = ?"
        params.append(selected_category)
    if selected_badge in BADGE_CATALOG:
        sql += " AND badge = ?"
        params.append(selected_badge)
    if q:
        sql += " AND (LOWER(name) LIKE LOWER(?) OR LOWER(brand) LIKE LOWER(?) OR LOWER(description) LIKE LOWER(?))"
        like = f"%{q}%"
        params.extend([like, like, like])
    sql += " ORDER BY id ASC"

    db = get_db()
    try:
        products = [dict(r) for r in db.execute(sql, params).fetchall()]
    finally:
        db.close()
    return render_template(
        "catalogue.html",
        products=products,
        categories=get_active_categories(),
        selected_category=selected_category,
        selected_badge=selected_badge,
        search_query=q,
    )


@app.get("/produit/<int:product_id>")
def product_detail(product_id):
    db = get_db()
    try:
        row = db.execute(
            "SELECT * FROM products WHERE id = ?",
            (product_id,)
        ).fetchone()

        if row is None:
            abort(404)

        product = dict(row)
    finally:
        db.close()

    return render_template(
        "product_detail.html",
        product=product
    )


@app.get("/categorie/<path:category_name>")
def category_page(category_name):
    db = get_db()
    try:
        products = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM products WHERE category = ? ORDER BY id ASC",
                (category_name,),
            ).fetchall()
        ]
    finally:
        db.close()
    if not products:
        abort(404)
    return render_template(
        "category.html",
        category_name=category_name,
        products=products,
    )


@app.get("/marque/<brand_name>")
def brand_page(brand_name):
    db = get_db()
    try:
        products = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM products WHERE LOWER(brand) = LOWER(?) ORDER BY id ASC",
                (brand_name,),
            ).fetchall()
        ]
    finally:
        db.close()
    if not products:
        abort(404)
    return render_template(
        "brand.html",
        brand_name=products[0]["brand"],
        products=products,
    )


@app.get("/about")
def about():
    return render_template("about.html")


@app.get("/cgv")
def cgv():
    return render_template("legal.html", page="cgv")


@app.get("/mentions-legales")
def mentions_legales():
    return render_template("legal.html", page="mentions")


@app.get("/confidentialite")
def confidentialite():
    return render_template("legal.html", page="confidentialite")


@app.get("/contact")
def contact():
    return render_template("contact.html")


@app.get("/services")
def services():
    return render_template("services.html")


# ==============================================================================
# API CONTACT (Formspree)
# ==============================================================================
@app.post("/api/contact")
def api_contact():
    if not FORMSPREE_ENDPOINT:
        app.logger.error("FORMSPREE_ENDPOINT non configuré : /api/contact indisponible.")
        return jsonify({"ok": False, "error": "Service de contact indisponible."}), 503

    if _rate_limited(f"contact:{_client_ip()}", 5, 600):
        return jsonify({"ok": False, "error": "Trop de messages. Réessayez dans quelques minutes."}), 429

    data = request.get_json(silent=True) or request.form

    name    = _clean_line(data.get("name"), 120)
    email   = _clean_line(data.get("email"), 160).lower()
    phone   = _clean_line(data.get("phone"), 40)
    subject = _clean_line(data.get("subject"), 150) or "Nouveau message WATEX TELECOM"
    message = _clean(data.get("message"), 5000)

    # Honeypot anti-robot
    if (data.get("website") or data.get("website_url_check") or "").strip():
        app.logger.warning(f"Robot bloqué (contact) : IP={_mask_ip(_client_ip())}")
        return jsonify({"ok": True, "message": "Message envoyé."}), 200

    if not name or not email or not message:
        return jsonify({"ok": False, "error": "Nom, e-mail et message sont obligatoires."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"ok": False, "error": "Adresse e-mail invalide."}), 400

    payload = {
        "name": name,
        "email": email,
        "phone": phone,
        "_subject": f"[WATEX TELECOM] {subject}",
        "message": message,
    }

    try:
        resp = requests.post(
            FORMSPREE_ENDPOINT,
            json=payload,
            headers={"Accept": "application/json"},
            timeout=(3, 8),
        )
    except requests.RequestException as exc:
        app.logger.error(f"Formspree injoignable : {exc}")
        return jsonify({"ok": False, "error": "Service de contact injoignable."}), 502

    if resp.status_code in (200, 201, 202):
        return jsonify({"ok": True, "message": "Message envoyé."}), 200

    app.logger.error(f"Formspree HTTP {resp.status_code} (message rejeté).")
    return jsonify({"ok": False, "error": "Erreur côté service de contact."}), 502


# ==============================================================================
# CHAT WATEX TELECOM (Règles + recherche catalogue Neon)
# ==============================================================================
_WX_STOPWORDS = {
    "de", "du", "la", "le", "les", "un", "une", "des", "et", "en", "au", "aux",
    "ou", "je", "tu", "il", "on", "ce", "cet", "cette", "ces", "ca", "me", "te",
    "se", "ne", "ni", "si", "pour", "sur", "avec", "sans", "que", "qui", "quoi",
    "dans", "par", "pas", "plus", "est", "sont", "avez", "avoir", "etre", "vous",
    "nous", "cherche", "veux", "besoin", "svp", "merci", "comment", "combien",
    "materiel", "equipement", "produit", "produits", "watex", "telecom",
}


def _wx_fold(text: str) -> str:
    """Supprime les accents et met en minuscule."""
    norm = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def _wx_has_token(haystack: str, token: str) -> bool:
    if len(token) <= 3:
        return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", haystack) is not None
    return token in haystack


def _wx_wa_url(text: str = "") -> str:
    _display, wa_url = _format_whatsapp_display(WHATSAPP_NUMBER)
    if not wa_url:
        return ""
    return f"{wa_url}?text={urllib.parse.quote(text)}" if text else wa_url


def _wx_topics() -> list[dict]:
    """Réponses pré-écrites pour les questions fréquentes."""
    wa_display, _ = _format_whatsapp_display(WHATSAPP_NUMBER)
    wa_url = _wx_wa_url()
    actions_wa = [{"label": "WhatsApp Dakar", "url": wa_url}] if wa_url else []

    place_parts = []
    if COMPANY.get("address"):
        place_parts.append(f"Adresse : {COMPANY['address']}.")
    if COMPANY.get("hours"):
        place_parts.append(f"Horaires : {COMPANY['hours']}.")
    place_reply = " ".join(place_parts) if place_parts else (
        f"Pour toute information sur nos locaux, contactez-nous sur WhatsApp au {wa_display}."
    )

    return [
        {
            "name": "greeting",
            "keys": {"bonjour", "salut", "bonsoir", "hello", "coucou"},
            "reply": (
                "Bonjour. Je suis l'assistant WATEX TELECOM. "
                "Je peux vous aider à identifier un équipement (Cisco, MikroTik, Ubiquiti, Hikvision, Dahua, ZKTeco) "
                "ou vous orienter vers une demande de proforma."
            ),
            "actions": [],
        },
        {
            "name": "delivery",
            "keys": {"livraison", "livrer", "delai", "expedition", "transport", "dakar"},
            "reply": (
                "Livraison à Dakar : 24 h pour les articles en stock local, "
                "5 à 7 jours en express Europe pour les autres références."
            ),
            "actions": [{"label": "Demander une proforma", "url": url_for("quote")}],
        },
        {
            "name": "warranty",
            "keys": {"garantie", "garanti", "reconditionne", "neuf", "sav", "retour"},
            "reply": (
                "Nos équipements bénéficient d'une garantie de 6 mois. "
                "L'état (neuf ou reconditionné testé) est précisé sur chaque fiche produit."
            ),
            "actions": [{"label": "Consulter les CGV", "url": url_for("cgv")}],
        },
        {
            "name": "quote",
            "keys": {"prix", "tarif", "devis", "proforma", "cotation", "facture", "ninea", "tva"},
            "reply": (
                f"Nous établissons une facture proforma avec NINEA et TVA sous {QUOTE_SLA}. "
                "Merci d'indiquer la référence et la quantité souhaitée."
            ),
            "actions": [{"label": "Demander une proforma", "url": url_for("quote")}],
        },
        {
            "name": "contact",
            "keys": {"whatsapp", "contact", "conseiller", "telephone", "email", "joindre"},
            "reply": f"Contact direct : WhatsApp {wa_display} ou e-mail {CONTACT_EMAIL}.",
            "actions": actions_wa + [{"label": "Page contact", "url": url_for("contact")}],
        },
        {
            "name": "place",
            "keys": {"adresse", "horaire", "horaires", "ouvert", "localisation", "showroom"},
            "reply": place_reply,
            "actions": actions_wa,
        },
    ]


def _wx_row_dict(row) -> dict:
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:
        cols = ("id", "name", "brand", "category", "description", "badge")
        return {cols[i]: row[i] for i in range(min(len(cols), len(row)))}


def _wx_search_products(tokens: list[str]) -> list[dict]:
    """Recherche dans la table products par mots-clés, avec scoring."""
    if not tokens:
        return []
    db = get_db()
    try:
        raw_rows = db.execute(
            "SELECT id, name, brand, category, description, badge FROM products ORDER BY id ASC"
        ).fetchall()
        rows = [_wx_row_dict(r) for r in raw_rows]
    finally:
        db.close()

    scored = []
    for row in rows:
        name_f = _wx_fold(row.get("name"))
        brand_f = _wx_fold(row.get("brand"))
        other_f = _wx_fold(f"{row.get('category') or ''} {row.get('description') or ''}")
        score = 0
        for tok in tokens:
            if _wx_has_token(name_f, tok):
                score += 3
            elif _wx_has_token(brand_f, tok):
                score += 2
            elif _wx_has_token(other_f, tok):
                score += 1
        if score:
            scored.append((score, row))

    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    out = []
    for _score, row in scored[:4]:
        badge = row.get("badge") or ""
        out.append(
            {
                "name": row["name"],
                "badge": badge,
                "badge_label": BADGE_CATALOG.get(badge, {}).get("label", ""),
                "url": url_for("product_detail", product_id=row["id"]),
                "quote_url": url_for("quote", product=row["name"]),
            }
        )
    return out


def _wx_llm_reply(message: str, products: list[dict], intents: list) -> str | None:
    """Reformulation par OpenAI (optionnel, seulement si OPENAI_API_KEY est défini)."""
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return None

    model = (os.getenv("OPENAI_CHAT_MODEL") or "gpt-4o-mini").strip()
    timeout = float(os.getenv("CHAT_LLM_TIMEOUT") or "12")

    catalog_ctx = [
        {
            "name": p["name"],
            "brand": p.get("brand", ""),
            "category": p.get("category", ""),
            "badge": p.get("badge_label", ""),
            "url": p["url"],
        }
        for p in products[:4]
    ]
    rules_ctx = [i.reply for i in intents]

    system_prompt = (
        "Tu es l'assistant B2B de WATEX TELECOM (Dakar, Sénégal). "
        "Réponds en français clair, concis et professionnel. "
        "N'invente jamais de prix ni de référence absente du contexte. "
        f"Délai proforma : {QUOTE_SLA}. Garantie : 6 mois. "
        "Invite à demander une proforma ou WhatsApp si besoin."
    )
    user_prompt = json.dumps(
        {"question": message, "catalog_matches": catalog_ctx, "rules": rules_ctx},
        ensure_ascii=False,
    )

    body = json.dumps(
        {
            "model": model,
            "temperature": 0.2,
            "max_tokens": 220,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )
        return content or None
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        return None


@app.post("/api/chat")
def api_chat():
    """Endpoint du widget de chat : retourne reply + produits + actions."""
    if _rate_limited(f"chat:{_client_ip()}", 40, 600):
        return jsonify({"ok": False, "error": "Trop de requêtes. Réessayez ou passez par WhatsApp."}), 429

    payload = request.get_json(silent=True) or {}
    message = _clean_line(payload.get("message"), 300)
    if not message:
        return jsonify({"ok": False, "error": "Message vide."}), 400

    folded = _wx_fold(message)
    topics = _wx_topics()
    matched = [t for t in topics if any(k in folded for k in t["keys"])]
    if len(matched) > 1:
        matched = [t for t in matched if t["name"] != "greeting"]
    matched = matched[:2]

    all_keys = set().union(*(t["keys"] for t in topics))
    raw_tokens = [tok.strip(".-") for tok in re.findall(r"[a-z0-9][a-z0-9+\-\.]*", folded)]
    tokens = []
    for tok in raw_tokens:
        if len(tok) < 2 or tok in _WX_STOPWORDS or tok in all_keys:
            continue
        if tok not in tokens:
            tokens.append(tok)
    tokens = tokens[:6]

    products = _wx_search_products(tokens)
    parts = [t["reply"] for t in matched]
    actions = []
    for t in matched:
        for act in t["actions"]:
            if act["url"] and act not in actions:
                actions.append(act)

    if products:
        parts.append("Références trouvées au catalogue :")
    elif tokens and not matched:
        parts.append(f"Aucune fiche exacte pour « {message} ». Demandez une proforma, réponse sous {QUOTE_SLA}.")
        actions.append({"label": "Demander cette référence", "url": url_for("quote", product=message)})
        wa = _wx_wa_url(f"Bonjour WATEX TELECOM, je cherche : {message[:150]}")
        if wa:
            actions.append({"label": "WhatsApp", "url": wa})
    elif not matched:
        parts.append("Je peux rechercher un produit, préciser la garantie, la livraison Dakar ou ouvrir une proforma.")
        wa = _wx_wa_url()
        if wa:
            actions.append({"label": "WhatsApp", "url": wa})

    return jsonify({
        "ok": True,
        "reply": " ".join(parts),
        "products": products,
        "actions": actions[:3],
    })


# ==============================================================================
# DEMANDE DE COTATION
# ==============================================================================
def _parse_quote_items(form) -> list:
    products = form.getlist("product")
    quantities = form.getlist("quantity")
    items = []
    for i, raw_product in enumerate(products[:MAX_QUOTE_LINES]):
        product = _clean_line(raw_product, 200)
        if not product:
            continue
        raw_qty = quantities[i] if i < len(quantities) else "1"
        match = re.search(r"\d+", raw_qty or "")
        qty = int(match.group()) if match else 1
        items.append({"product": product, "quantity": max(1, min(qty, 99999))})
    return items


def _render_quote(products, form_data, status: int = 200):
    return (
        render_template(
            "devis.html",
            products=products,
            form_data=form_data,
            client_types=QUOTE_CLIENT_TYPES,
            delays=QUOTE_DELAYS,
            conditions=QUOTE_CONDITIONS,
        ),
        status,
    )


@app.get("/chat-widget")
def chat_widget_fragment():
    resp = make_response(
        render_template(
            "_chat_widget.html",
            current_category=request.args.get("category", ""),
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/quote", methods=["GET", "POST"])
@app.route("/devis", methods=["GET", "POST"])
def quote():
    selected_product = _clean_line(request.args.get("product"), 200)
    db = get_db()
    try:
        products = [dict(r) for r in db.execute("SELECT id, name FROM products ORDER BY id ASC").fetchall()]
    finally:
        db.close()

    user = getattr(g, "current_user", None) or {}
    is_post = request.method == "POST"

    if is_post:
        items = _parse_quote_items(request.form)
    else:
        items = [{"product": selected_product, "quantity": 1}] if selected_product else []

    form_data = {
        "name": _clean_line(request.form.get("name"), 120) if is_post else (user.get("full_name") or ""),
        "company": _clean_line(request.form.get("company"), 160) if is_post else (user.get("company") or ""),
        "client_type": _clean_line(request.form.get("client_type"), 80) if is_post else "",
        "email": _clean_line(request.form.get("email"), 160) if is_post else (user.get("email") or ""),
        "phone": _clean_line(request.form.get("phone"), 40) if is_post else (user.get("phone") or ""),
        "country": (_clean_line(request.form.get("country"), 80) or "Sénégal (Dakar)") if is_post else (user.get("country") or "Sénégal (Dakar)"),
        "delay": _clean_line(request.form.get("delay"), 80) if is_post else "",
        "condition_pref": _clean_line(request.form.get("condition_pref"), 80) if is_post else QUOTE_CONDITIONS[0],
        "details": _clean(request.form.get("details"), 5000) if is_post else "",
        "items": items,
    }

    if is_post:
        # Honeypot anti-robot
        if request.form.get("website_url_check", "").strip() or request.form.get("website", "").strip():
            app.logger.warning(f"Robot bloqué par le honeypot (devis) : IP={_mask_ip(_client_ip())}")
            flash("Votre demande de cotation a été transmise avec succès.", "success")
            return redirect(url_for("quote"))

        if _rate_limited(f"quote:{_client_ip()}", 6, 600):
            flash("Trop de demandes en peu de temps. Réessayez dans quelques minutes ou écrivez-nous sur WhatsApp.", "error")
            return _render_quote(products, form_data, 429)

        if not form_data["name"] or not form_data["company"] or not form_data["phone"]:
            flash("Veuillez renseigner votre nom, votre entreprise et votre téléphone.", "error")
            return _render_quote(products, form_data)
        if not items and not form_data["details"]:
            flash("Indiquez au moins un équipement ou décrivez votre besoin.", "error")
            return _render_quote(products, form_data)
        if not EMAIL_RE.match(form_data["email"]):
            flash("Adresse e-mail invalide.", "error")
            return _render_quote(products, form_data)
        if not request.form.get("consent"):
            flash("Vous devez accepter le traitement de vos données pour envoyer la demande.", "error")
            return _render_quote(products, form_data)

        if form_data["client_type"] not in QUOTE_CLIENT_TYPES:
            form_data["client_type"] = ""
        if form_data["delay"] not in QUOTE_DELAYS:
            form_data["delay"] = ""
        if form_data["condition_pref"] not in QUOTE_CONDITIONS:
            form_data["condition_pref"] = QUOTE_CONDITIONS[0]

        product_summary = "; ".join(f"{it['quantity']} × {it['product']}" for it in items)[:1000] or "Voir précisions"
        total_qty = str(sum(it["quantity"] for it in items)) if items else ""

        db = get_db()
        try:
            quote_id = db.insert(
                """
                INSERT INTO quotations
                    (name, company, email, phone, country, product, quantity, details, status,
                     client_type, items_json, delay, condition_pref, consent_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Nouveau', ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    form_data["name"], form_data["company"], form_data["email"],
                    form_data["phone"], form_data["country"], product_summary, total_qty,
                    form_data["details"], form_data["client_type"],
                    json.dumps(items, ensure_ascii=False),
                    form_data["delay"], form_data["condition_pref"],
                ),
            )
            reference = f"WTX-{quote_id:04d}"
            db.execute("UPDATE quotations SET reference = ? WHERE id = ?", (reference, quote_id))
            db.commit()
        finally:
            db.close()

        mail_data = {**form_data, "reference": reference, "items": items}
        notify_admin_new_quote(mail_data)
        send_quote_confirmation_to_client(mail_data)

        session["last_quote"] = {"ref": reference, "name": form_data["name"]}
        return redirect(url_for("quote_done"))

    return _render_quote(products, form_data)


@app.get("/devis/merci")
def quote_done():
    info = session.get("last_quote")
    if not info:
        return redirect(url_for("quote"))
    _display, wa_url = _format_whatsapp_display(WHATSAPP_NUMBER)
    wa_text = urllib.parse.quote(f"Bonjour WATEX TELECOM, je viens d'envoyer la demande {info['ref']}.")
    return render_template(
        "devis_merci.html",
        reference=info["ref"],
        name=info.get("name", ""),
        whatsapp_link=f"{wa_url}?text={wa_text}" if wa_url else "",
    )


# ==============================================================================
# AUTHENTIFICATION CLIENTS
# ==============================================================================
@app.route("/register", methods=["GET", "POST"])
def register():
    next_param = _clean_next(request.form.get("next") or request.args.get("next"))
    if getattr(g, "current_user", None):
        return redirect(_safe_next_url(next_param))

    if request.method == "POST":
        if request.form.get("website_url_check", "").strip() or request.form.get("website", "").strip():
            app.logger.warning(f"Robot bloqué (inscription) : IP={_mask_ip(_client_ip())}")
            return redirect(url_for("login"))

        if _rate_limited(f"register:{_client_ip()}", 6, 3600):
            flash("Trop de tentatives d'inscription. Réessayez plus tard.", "error")
            return render_template("register.html", form_data=request.form), 429

        full_name = _clean_line(request.form.get("full_name"), 120)
        company = _clean_line(request.form.get("company"), 160)
        ninea = _clean_line(request.form.get("ninea"), 40)
        email = _clean_line(request.form.get("email"), 160).lower()
        phone = _clean_line(request.form.get("phone"), 40)
        country = _clean_line(request.form.get("country"), 80) or "Sénégal (Dakar)"
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not full_name or not company or not email or not password or not phone:
            flash("Nom complet, entreprise, e-mail, téléphone et mot de passe sont obligatoires.", "error")
            return render_template("register.html", form_data=request.form)
        if not EMAIL_RE.match(email):
            flash("Adresse e-mail invalide.", "error")
            return render_template("register.html", form_data=request.form)
        pw_error = _validate_password(password)
        if pw_error:
            flash(pw_error, "error")
            return render_template("register.html", form_data=request.form)
        if password != confirm:
            flash("Les mots de passe ne correspondent pas.", "error")
            return render_template("register.html", form_data=request.form)
        if not request.form.get("consent"):
            flash("Vous devez accepter les conditions et la politique de confidentialité.", "error")
            return render_template("register.html", form_data=request.form)

        password_hash = generate_password_hash(password)
        verify_url = None
        send_name = None
        created_now = False
        db = get_db()
        try:
            existing = db.execute("SELECT id, full_name, is_verified FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
            if existing:
                if not existing["is_verified"]:
                    verify_url = _build_verify_url(_generate_verify_token(email))
                    send_name = existing["full_name"]
            else:
                db.execute(
                    """
                    INSERT INTO users (full_name, company, ninea, email, phone, country, password_hash, is_verified)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (full_name, company, ninea, email, phone, country, password_hash),
                )
                db.commit()
                created_now = True
                verify_url = _build_verify_url(_generate_verify_token(email))
                send_name = full_name
        finally:
            db.close()

        if verify_url and send_name:
            if ALLOW_INLINE_VERIFY:
                sent, _err = send_verification_email(email, send_name, verify_url)
                if not sent and created_now:
                    flash("Compte créé, mais l'e-mail n'a pas pu être envoyé. Validez votre accès via le lien ci-dessous.", "error")
                    return render_template("register.html", form_data=request.form, verify_url=verify_url)
            else:
                send_verification_email_async(email, send_name, verify_url)

        flash(
            "Demande enregistrée. Si cette adresse est valide, un e-mail de confirmation (valable 30 min) vient d'être envoyé. "
            "Si vous avez déjà un compte, connectez-vous ou utilisez « Mot de passe oublié ».",
            "success",
        )
        return redirect(url_for("login", next=next_param) if next_param else url_for("login"))

    return render_template("register.html", form_data={"next": next_param} if next_param else {})


@app.get("/verify-email/<token>")
def verify_email(token: str):
    email = _verify_email_token(token)
    if not email:
        flash("Ce lien de confirmation est invalide ou a expiré.", "error")
        return redirect(url_for("login"))
    db = get_db()
    try:
        user = db.execute("SELECT id, is_verified FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
        if not user:
            flash("Compte introuvable.", "error")
            return redirect(url_for("register"))
        db.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user["id"],))
        db.commit()
        session.pop("user_id", None)
    finally:
        db.close()
    flash("Votre adresse e-mail est confirmée. Vous pouvez maintenant vous connecter.", "success")
    return redirect(url_for("login", next=url_for("quote")))


@app.route("/login", methods=["GET", "POST"])
def login():
    next_param = _clean_next(request.args.get("next") or request.form.get("next"))
    if getattr(g, "current_user", None):
        return redirect(_safe_next_url(next_param))

    if request.method == "POST":
        email = _clean_line(request.form.get("email"), 160).lower()
        if _rate_limited(f"login:{_client_ip()}", 10, 600) or _rate_limited(f"login-mail:{email}", 8, 600):
            flash("Trop de tentatives de connexion. Réessayez dans quelques minutes.", "error")
            return render_template("login.html", email="", next_url=next_param), 429

        password = request.form.get("password", "")
        db = get_db()
        try:
            user = db.execute(
                "SELECT id, full_name, email, password_hash, is_verified FROM users WHERE LOWER(email) = ?",
                (email,),
            ).fetchone()

            hash_to_check = user["password_hash"] if user else _DUMMY_PASSWORD_HASH
            password_ok = check_password_hash(hash_to_check, password)

            if not user or not password_ok:
                flash("Adresse e-mail ou mot de passe incorrect.", "error")
                return render_template("login.html", email=email, next_url=next_param)

            if not user["is_verified"]:
                token = _generate_verify_token(user["email"])
                verify_url = _build_verify_url(token)
                if ALLOW_INLINE_VERIFY:
                    sent, _err = send_verification_email(user["email"], user["full_name"], verify_url)
                    if sent:
                        flash("Compte non vérifié. Un nouveau lien de confirmation vient de vous être envoyé par e-mail.", "error")
                        return render_template("login.html", email=email, next_url=next_param)
                    flash("Compte non vérifié et e-mail impossible à envoyer. Activez votre compte via le lien ci-dessous.", "error")
                    return render_template("login.html", email=email, verify_url=verify_url, next_url=next_param)
                send_verification_email_async(user["email"], user["full_name"], verify_url)
                flash("Compte non vérifié. Un nouveau lien de confirmation vient de vous être envoyé par e-mail.", "error")
                return render_template("login.html", email=email, next_url=next_param)

            db.execute("UPDATE users SET last_seen = CURRENT_TIMESTAMP WHERE id = ?", (user["id"],))
            db.commit()
            session.clear()
            session["csrf_token"] = secrets.token_hex(24)
            session.permanent = True
            session["user_id"] = user["id"]
        finally:
            db.close()
        flash("Connexion réussie.", "success")
        return redirect(_safe_next_url(next_param))

    return render_template("login.html", email="", next_url=next_param)


@app.post("/logout")
def logout():
    session.clear()
    session["csrf_token"] = secrets.token_hex(24)
    flash("Vous êtes déconnecté.", "success")
    return redirect(url_for("index"))


# --- Paramètres du compte client (NOUVEAU) ---
@app.get("/parametres")
def account_settings():
    """Page de paramètres du compte client (accessible seulement connecté)."""
    if not getattr(g, "current_user", None):
        return redirect(url_for("login", next="/parametres"))
    return render_template("account_settings.html", user=g.current_user)


@app.post("/parametres")
def account_settings_update():
    """Mise à jour des informations du compte client."""
    user = getattr(g, "current_user", None)
    if not user:
        return redirect(url_for("login", next="/parametres"))

    full_name = _clean_line(request.form.get("full_name"), 120)
    company = _clean_line(request.form.get("company"), 160)
    phone = _clean_line(request.form.get("phone"), 40)

    if not full_name:
        flash("Le nom complet est obligatoire.", "error")
        return redirect(url_for("account_settings"))

    db = get_db()
    try:
        db.execute(
            "UPDATE users SET full_name = ?, company = ?, phone = ? WHERE id = ?",
            (full_name, company, phone, user["id"]),
        )
        db.commit()
    finally:
        db.close()
    flash("Vos informations ont été mises à jour.", "success")
    return redirect(url_for("account_settings"))


# --- Mot de passe oublié ---
@app.route("/mot-de-passe-oublie", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        if _rate_limited(f"forgot:{_client_ip()}", 5, 3600):
            flash("Trop de demandes. Réessayez plus tard.", "error")
            return render_template("forgot_password.html"), 429
        email = _clean_line(request.form.get("email"), 160).lower()
        if EMAIL_RE.match(email) and not _rate_limited(f"forgot-mail:{email}", 3, 3600):
            db = get_db()
            try:
                user = db.execute(
                    "SELECT full_name, email, password_hash FROM users WHERE LOWER(email) = ?", (email,)
                ).fetchone()
            finally:
                db.close()
            if user:
                token = _generate_reset_token(user["email"], user["password_hash"])
                send_reset_email(user["email"], user["full_name"], _build_reset_url(token))
        flash("Si un compte existe avec cette adresse, un e-mail de réinitialisation vient d'être envoyé (valable 1 heure).", "success")
        return redirect(url_for("login"))
    return render_template("forgot_password.html")


@app.route("/reinitialiser-mot-de-passe/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    data = _load_reset_token(token)
    if not data:
        flash("Ce lien est invalide ou a expiré. Refaites une demande.", "error")
        return redirect(url_for("forgot_password"))

    db = get_db()
    try:
        user = db.execute("SELECT id, password_hash FROM users WHERE LOWER(email) = ?", (data["e"],)).fetchone()
        if not user or user["password_hash"][-16:] != data["h"]:
            flash("Ce lien a déjà été utilisé ou n'est plus valide.", "error")
            return redirect(url_for("forgot_password"))

        if request.method == "POST":
            if _rate_limited(f"reset:{_client_ip()}", 10, 3600):
                flash("Trop de tentatives. Réessayez plus tard.", "error")
                return render_template("reset_password.html", token=token), 429
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            pw_error = _validate_password(password)
            if pw_error:
                flash(pw_error, "error")
                return render_template("reset_password.html", token=token)
            if password != confirm:
                flash("Les mots de passe ne correspondent pas.", "error")
                return render_template("reset_password.html", token=token)
            db.execute(
                "UPDATE users SET password_hash = ?, is_verified = 1 WHERE id = ?",
                (generate_password_hash(password), user["id"]),
            )
            db.commit()
            if session.get("user_id") == user["id"]:
                session.pop("user_id", None)
            flash("Mot de passe modifié. Vous pouvez vous connecter.", "success")
            return redirect(url_for("login"))
    finally:
        db.close()
    return render_template("reset_password.html", token=token)


# ==============================================================================
# ESPACE ADMINISTRATION WATEX
# ==============================================================================
def _render_admin_login(status: int = 200):
    return (
        render_template(
            "admin_dashboard.html",
            login_mode=True,
            stats={},
            quotations=[],
            products=[],
            statuses=QUOTE_STATUSES,
            status_filter="",
            users=[],
            active_window_minutes=ACTIVE_WINDOW_MINUTES,
            categories=KNOWN_CATEGORIES,
        ),
        status,
    )


@app.route(ADMIN_LOGIN_PATH, methods=["GET", "POST"], endpoint="admin_login")
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))
    if request.method == "POST":
        if _rate_limited(f"admin:{_client_ip()}", 5, 600):
            flash("Trop de tentatives. Réessayez dans 10 minutes.", "error")
            return _render_admin_login(429)
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user_ok = secrets.compare_digest(username.encode("utf-8"), ADMIN_USERNAME.encode("utf-8"))
        pass_ok = _verify_admin_password(password)
        if user_ok and pass_ok:
            session.clear()
            session["csrf_token"] = secrets.token_hex(24)
            session.permanent = True
            session["is_admin"] = True
            session["admin_user"] = username
            app.logger.info(
                f"Admin login OK — user={username} ip={_mask_ip(_client_ip())} ua={request.user_agent.string[:120]}"
            )
            flash("Connexion administrateur réussie.", "success")
            raw_next = request.args.get("next", "")
            next_url = raw_next if _clean_next(raw_next).startswith("/admin") else url_for("admin_dashboard")
            return redirect(next_url)
        app.logger.warning(f"Admin login FAIL — ip={_mask_ip(_client_ip())}")
        flash("Identifiant ou mot de passe administrateur invalide.", "error")
    return _render_admin_login()


@app.post("/admin/logout")
def admin_logout():
    session.clear()
    session["csrf_token"] = secrets.token_hex(24)
    flash("Session administrateur fermée.", "success")
    return redirect(url_for("index"))


@app.get("/admin", endpoint="admin")
@app.get("/admin/dashboard", endpoint="admin_dashboard")
@admin_required
def admin_dashboard():
    status_filter = request.args.get("status", "").strip()
    db = get_db()
    try:
        all_quotes = [dict(r) for r in db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()]
        if status_filter and status_filter in QUOTE_STATUSES:
            quotations = [q for q in all_quotes if (q.get("status") or "Nouveau") == status_filter]
        else:
            quotations = all_quotes
            status_filter = ""
        products = [dict(r) for r in db.execute("SELECT * FROM products ORDER BY id ASC").fetchall()]
        raw_users = [
            dict(r)
            for r in db.execute(
                """
                SELECT id, full_name, company, email, phone, country,
                       is_verified, last_seen, created_at
                FROM users
                ORDER BY last_seen DESC NULLS LAST, id DESC
                """
            ).fetchall()
        ]
    finally:
        db.close()

    users = []
    online_count = 0
    for u in raw_users:
        online = _is_user_online(u.get("last_seen"))
        if online:
            online_count += 1
        u["is_online"] = online
        users.append(u)

    stats = {
        "total": len(all_quotes),
        "nouveau": sum(1 for q in all_quotes if (q.get("status") or "Nouveau") == "Nouveau"),
        "en_cours": sum(1 for q in all_quotes if q.get("status") == "En cours"),
        "envoye": sum(1 for q in all_quotes if q.get("status") == "Envoyé"),
        "online_users": online_count,
        "total_users": len(users),
    }
    return render_template(
        "admin_dashboard.html",
        login_mode=False,
        stats=stats,
        quotations=quotations,
        products=products,
        statuses=QUOTE_STATUSES,
        status_filter=status_filter,
        users=users,
        active_window_minutes=ACTIVE_WINDOW_MINUTES,
        categories=KNOWN_CATEGORIES,
    )


@app.post("/admin/quotations/<int:quote_id>/status")
@admin_required
def admin_update_quotation_status(quote_id: int):
    status = request.form.get("status", "Nouveau").strip()
    if status not in QUOTE_STATUSES:
        status = "Nouveau"
    admin_note = _clean(request.form.get("admin_note"), 500)
    db = get_db()
    try:
        db.execute(
            "UPDATE quotations SET status = ?, admin_note = ? WHERE id = ?",
            (status, admin_note, quote_id),
        )
        db.commit()
    finally:
        db.close()
    flash(f"Cotation #{quote_id} mise à jour ({status}).", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/quotations/<int:quote_id>/delete")
@admin_required
def admin_delete_quotation(quote_id: int):
    db = get_db()
    try:
        db.execute("DELETE FROM quotations WHERE id = ?", (quote_id,))
        db.commit()
    finally:
        db.close()
    flash(f"Cotation #{quote_id} supprimée.", "success")
    return redirect(url_for("admin_dashboard"))


@app.get("/admin/quotations/export.csv")
@admin_required
def export_quotations_csv():
    db = get_db()
    try:
        rows = [dict(r) for r in db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()]
    finally:
        db.close()

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "ID", "Référence", "Nom", "Entreprise", "Type", "Email", "Téléphone", "Livraison",
        "Équipements", "Quantité totale", "Délai", "État accepté", "Détails", "Statut", "Note interne", "Date",
    ])
    keys = ("id", "reference", "name", "company", "client_type", "email", "phone", "country",
            "product", "quantity", "delay", "condition_pref", "details", "status", "admin_note", "created_at")
    for r in rows:
        writer.writerow([_csv_safe(r.get(k, "")) for k in keys])
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=watex_cotations.csv"},
    )


def _product_form_values():
    name = _clean(request.form.get("name"), 200)
    category = _clean(request.form.get("category"), 80) or KNOWN_CATEGORIES[0]["name"]
    brand = _clean(request.form.get("brand"), 80) or "Multi-marques"
    badge = request.form.get("badge", "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"
    description = _clean(request.form.get("description"), 2000)
    return name, category, brand, badge, description


def _extended_product_values() -> dict:
    out = {}
    if "etat" in request.form:
        etat = request.form.get("etat", "").strip()
        out["etat"] = etat if etat in PRODUCT_STATES else ""
    if "price_from" in request.form:
        digits = re.sub(r"\D", "", request.form.get("price_from", ""))
        out["price_from"] = int(digits) if digits else None
    if "specs" in request.form:
        out["specs"] = _clean(request.form.get("specs"), 3000)
    if "datasheet_url" in request.form:
        url = _clean_line(request.form.get("datasheet_url"), 500)
        out["datasheet_url"] = url if url.startswith(("https://", "http://", "/static/")) else ""
    return out


@app.post("/admin/products/add")
@admin_required
def admin_add_product():
    name, category, brand, badge, description = _product_form_values()
    if not name or not description:
        flash("Le nom et la description de l'équipement sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    uploaded_rel = _save_uploaded_image(request.files.get("image_file"))
    image = uploaded_rel or "mikrotik-rb5009.jpg"
    extra = _extended_product_values()

    columns = ["name", "category", "brand", "badge", "image", "description"] + list(extra)
    values = [name, category, brand, badge, image, description] + list(extra.values())
    placeholders = ", ".join(["?"] * len(columns))

    db = get_db()
    try:
        db.execute(f"INSERT INTO products ({', '.join(columns)}) VALUES ({placeholders})", values)
        db.commit()
    finally:
        db.close()
    _invalidate_category_cache()
    flash(f"Équipement « {name} » ajouté au catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/products/<int:product_id>/edit")
@admin_required
def admin_edit_product(product_id: int):
    name, category, brand, badge, description = _product_form_values()
    if not name or not description:
        flash("Le nom et la description sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    uploaded_rel = _save_uploaded_image(request.files.get("image_file"))
    extra = _extended_product_values()

    assignments = {"name": name, "category": category, "brand": brand, "badge": badge, "description": description}
    if uploaded_rel:
        assignments["image"] = uploaded_rel
    assignments.update(extra)

    set_clause = ", ".join(f"{col} = ?" for col in assignments)
    db = get_db()
    try:
        existing = db.execute("SELECT image FROM products WHERE id = ?", (product_id,)).fetchone()
        old_image = existing["image"] if existing else ""
        db.execute(f"UPDATE products SET {set_clause} WHERE id = ?", [*assignments.values(), product_id])
        db.commit()
        if uploaded_rel and old_image and old_image != uploaded_rel:
            _delete_uploaded_image_if_unused(db, old_image)
    finally:
        db.close()
    _invalidate_category_cache()
    flash(f"Équipement #{product_id} mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/products/<int:product_id>/delete")
@admin_required
def admin_delete_product(product_id: int):
    db = get_db()
    try:
        existing = db.execute("SELECT image FROM products WHERE id = ?", (product_id,)).fetchone()
        old_image = existing["image"] if existing else ""
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
        if old_image:
            _delete_uploaded_image_if_unused(db, old_image)
    finally:
        db.close()
    _invalidate_category_cache()
    flash(f"Équipement #{product_id} supprimé du catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


# ==============================================================================
# POINT D'ENTRÉE LOCAL (développement uniquement)
# ==============================================================================
if __name__ == "__main__":
    ensure_db_initialized()
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG", "0") == "1")