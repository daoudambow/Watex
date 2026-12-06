import csv
import io
import os
import secrets
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from database import get_db, init_db

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production"
    or bool(os.environ.get("RENDER")),
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)

UPLOAD_DIR = BASE_DIR / "static" / "img" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "watex2026")
WHATSAPP_NUMBER = os.environ.get("WHATSAPP_NUMBER", "221770000000")
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "").strip()

SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "").strip()
SMTP_FROM = os.environ.get("SMTP_FROM", "").strip() or SMTP_USER or "no-reply@watex.sn"
SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "0").strip().lower() in {"1", "true", "yes"}
MAIL_PROVIDER = os.environ.get("MAIL_PROVIDER", "").strip().lower()
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
APP_BASE_URL = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")

EMAIL_TOKEN_SALT = "watex-email-verify-v1"
EMAIL_TOKEN_MAX_AGE = 1800  # 30 minutes
ACTIVE_WINDOW_MINUTES = 15

BADGE_CATALOG = {
    "stock_dakar": {"label": "Stock Dakar", "css": "badge-dakar"},
    "express_europe": {"label": "Express Europe", "css": "badge-europe"},
    "grade_a": {"label": "Grade A testé", "css": "badge-grade"},
}

CATEGORIES = [
    {"name": "Routage & switching", "icon": "⇄", "desc": "Routeurs cœur, switches managés PoE+ et équipements d'accès."},
    {"name": "Fibre optique & FTTH", "icon": "◈", "desc": "Soudeuses, jarretières, tiroirs optiques et modules SFP/SFP+."},
    {"name": "Infrastructure & énergie", "icon": "⚡", "desc": "Baies 19 pouces, onduleurs rackables et câblage structuré."},
    {"name": "Sécurité & accès", "icon": "🛡", "desc": "Pare-feux, contrôle d'accès et équipements réseau sécurisés."},
]

QUOTE_STATUSES = ["Nouveau", "En cours", "Envoyé", "Archivé"]

_DB_INITIALIZED = False


def ensure_db_initialized():
    global _DB_INITIALIZED
    if not _DB_INITIALIZED:
        init_db()
        _DB_INITIALIZED = True


@app.before_request
def _before_request():
    ensure_db_initialized()
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(24)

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
                g.current_user = dict(row)
                db.execute(
                    "UPDATE users SET last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                    (user_id,),
                )
                db.commit()
            else:
                session.pop("user_id", None)
        finally:
            db.close()

    if request.method == "POST":
        sent_token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("csrf_token")
        if not sent_token or not expected or not secrets.compare_digest(sent_token, expected):
            flash("Jeton de sécurité invalide ou expiré. Veuillez réessayer.", "error")
            return redirect(request.referrer or url_for("index"))


@app.context_processor
def inject_globals():
    return {
        "csrf_token": lambda: session.get("csrf_token", ""),
        "current_user": getattr(g, "current_user", None),
        "whatsapp_number": WHATSAPP_NUMBER,
        "badge_catalog": BADGE_CATALOG,
    }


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


def _save_uploaded_image(file_storage) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    if not _allowed_file(file_storage.filename):
        return None
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    safe_name = f"{secrets.token_hex(8)}_{secure_filename(file_storage.filename)}"
    if not safe_name.endswith(f".{ext}"):
        safe_name = f"{secrets.token_hex(10)}.{ext}"
    dest = UPLOAD_DIR / safe_name
    file_storage.save(dest)
    return f"uploads/{safe_name}"


def _build_verify_url(token: str) -> str:
    if APP_BASE_URL:
        return f"{APP_BASE_URL}{url_for('verify_email', token=token)}"
    return url_for("verify_email", token=token, _external=True)


def _send_via_smtp(to_email: str, subject: str, text_body: str, html_body: str):
    if not SMTP_HOST or not SMTP_USER or not SMTP_PASSWORD:
        raise RuntimeError("Configuration SMTP incomplète (SMTP_HOST, SMTP_USER, SMTP_PASSWORD).")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM
    msg["To"] = to_email
    msg.set_content(text_body)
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


def _send_via_brevo(to_email: str, subject: str, text_body: str, html_body: str):
    if not BREVO_API_KEY:
        raise RuntimeError("BREVO_API_KEY manquant.")
    sender_name = "WATEX"
    sender_email = SMTP_FROM if "@" in SMTP_FROM else "no-reply@watex.sn"
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": html_body,
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=app.json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": BREVO_API_KEY,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status not in (200, 201, 202):
                raise RuntimeError(f"Erreur Brevo HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Erreur Brevo ({exc.code}): {body}") from exc


def _send_via_resend(to_email: str, subject: str, text_body: str, html_body: str):
    if not RESEND_API_KEY:
        raise RuntimeError("RESEND_API_KEY manquant.")
    sender = SMTP_FROM if "@" in SMTP_FROM else "WATEX <onboarding@resend.dev>"
    payload = {
        "from": sender,
        "to": [to_email],
        "subject": subject,
        "text": text_body,
        "html": html_body,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=app.json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status not in (200, 201):
                raise RuntimeError(f"Erreur Resend HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Erreur Resend ({exc.code}): {body}") from exc


def send_verification_email(to_email: str, full_name: str, verify_url: str) -> tuple[bool, str]:
    subject = "Bienvenue sur WATEX — Confirmez votre adresse e-mail"
    site_url = APP_BASE_URL or "https://watex-app.onrender.com"
    contact_email = CONTACT_EMAIL or SMTP_FROM
    whatsapp_display = (
        f"+{WHATSAPP_NUMBER}"
        if WHATSAPP_NUMBER and not WHATSAPP_NUMBER.startswith("+")
        else WHATSAPP_NUMBER
    )

    text_body = (
        f"Bienvenue sur WATEX, {full_name} !\n\n"
        f"WATEX (West Africa Telecom Exchange) accompagne les opérateurs, intégrateurs et entreprises "
        f"en équipements réseau et télécoms : routage & switching, fibre optique & FTTH, "
        f"infrastructure & énergie, et sécurité & accès.\n\n"
        f"Confirmez votre adresse e-mail pour activer votre compte (lien valable 30 minutes) :\n"
        f"{verify_url}\n\n"
        f"---\n"
        f"Contacts WATEX :\n"
        f"Site web : {site_url}\n"
        f"E-mail : {contact_email}\n"
        f"WhatsApp : {whatsapp_display}\n\n"
        f"Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n"
    )

    html_body = f"""\
<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Bienvenue sur WATEX</title>
</head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:28px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background-color:#ffffff;border-radius:10px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background-color:#0f172a;padding:24px 28px;color:#ffffff;">
              <div style="font-size:20px;font-weight:700;letter-spacing:0.5px;">WATEX</div>
              <div style="font-size:12px;color:#94a3b8;margin-top:4px;">West Africa Telecom Exchange</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;">
              <h1 style="margin:0 0 12px;font-size:20px;color:#0f172a;">Bienvenue {full_name} !</h1>
              <p style="margin:0 0 14px;font-size:14px;line-height:1.6;color:#334155;">
                Nous sommes heureux de vous accueillir sur <strong>WATEX</strong> (<em>West Africa Telecom Exchange</em>), votre plateforme dédiée aux équipements et solutions télécoms en Afrique de l'Ouest : <strong>routage & switching</strong>, <strong>fibre optique & FTTH</strong>, <strong>infrastructure & énergie</strong> et <strong>sécurité & accès</strong>.
              </p>
              <p style="margin:0 0 22px;font-size:14px;line-height:1.6;color:#334155;">
                Pour activer votre espace et demander vos devis en toute simplicité, confirmez votre adresse e-mail (lien valable <strong>30 minutes</strong>) :
              </p>
              <table role="presentation" cellspacing="0" cellpadding="0" style="margin:0 0 22px;">
                <tr>
                  <td align="center" style="background-color:#0284c7;border-radius:6px;">
                    <a href="{verify_url}" style="display:inline-block;padding:12px 22px;font-size:14px;font-weight:600;color:#ffffff;text-decoration:none;">
                      Confirmer mon adresse e-mail
                    </a>
                  </td>
                </tr>
              </table>
              <p style="margin:0 0 20px;font-size:12px;line-height:1.5;color:#64748b;word-break:break-all;">
                Ou copiez ce lien (valable 30 minutes) :<br>
                <a href="{verify_url}" style="color:#0284c7;text-decoration:underline;">{verify_url}</a>
              </p>
              <div style="background-color:#f8fafc;border-left:3px solid #0284c7;padding:12px 14px;border-radius:4px;font-size:12px;line-height:1.5;color:#475569;">
                Si vous n'êtes pas à l'origine de cette demande, ignorez simplement ce message.
              </div>
            </td>
          </tr>
          <tr>
            <td style="background-color:#f8fafc;border-top:1px solid #e2e8f0;padding:20px 28px;font-size:12px;line-height:1.6;color:#475569;">
              <div style="font-weight:700;color:#0f172a;margin-bottom:6px;">WATEX — Contacts</div>
              <div>Site web : <a href="{site_url}" style="color:#0284c7;text-decoration:none;">{site_url}</a></div>
              <div>E-mail : <a href="mailto:{contact_email}" style="color:#0284c7;text-decoration:none;">{contact_email}</a></div>
              <div>WhatsApp : {whatsapp_display}</div>
              <div style="margin-top:10px;color:#94a3b8;font-size:11px;">© WATEX — West Africa Telecom Exchange</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""

    provider = MAIL_PROVIDER
    if not provider:
        if BREVO_API_KEY:
            provider = "brevo"
        elif RESEND_API_KEY:
            provider = "resend"
        elif SMTP_HOST and SMTP_USER and SMTP_PASSWORD:
            provider = "smtp"

    if not provider:
        app.logger.warning(
            "Aucun service d'envoi d'e-mail configuré. Lien de vérification pour %s : %s",
            to_email,
            verify_url,
        )
        return False, "Service e-mail non configuré sur le serveur."

    try:
        if provider == "brevo":
            _send_via_brevo(to_email, subject, text_body, html_body)
        elif provider == "resend":
            _send_via_resend(to_email, subject, text_body, html_body)
        elif provider == "smtp":
            _send_via_smtp(to_email, subject, text_body, html_body)
        else:
            raise RuntimeError(f"Fournisseur e-mail inconnu : {provider}")
        return True, ""
    except Exception as exc:
        app.logger.error("Échec d'envoi e-mail de vérification vers %s (%s) : %s", to_email, provider, exc)
        return False, str(exc)


def _generate_verify_token(email: str) -> str:
    from itsdangerous import URLSafeTimedSerializer

    serializer = URLSafeTimedSerializer(app.secret_key, salt=EMAIL_TOKEN_SALT)
    return serializer.dumps(email.strip().lower())


def _verify_email_token(token: str) -> str | None:
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

    serializer = URLSafeTimedSerializer(app.secret_key, salt=EMAIL_TOKEN_SALT)
    try:
        email = serializer.loads(token, max_age=EMAIL_TOKEN_MAX_AGE)
        return str(email).strip().lower()
    except (SignatureExpired, BadSignature):
        return None


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def _verify_admin_password(password: str) -> bool:
    if ADMIN_PASSWORD_HASH:
        return check_password_hash(ADMIN_PASSWORD_HASH, password)
    return secrets.compare_digest(password, ADMIN_PASSWORD)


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
        return jsonify({"status": "error", "detail": str(exc)}), 500


@app.get("/")
def index():
    db = get_db()
    try:
        featured = [dict(r) for r in db.execute("SELECT * FROM products ORDER BY id ASC LIMIT 6").fetchall()]
    finally:
        db.close()
    return render_template("index.html", categories=CATEGORIES, featured=featured)


@app.get("/catalogue")
def catalogue():
    selected_category = request.args.get("category", "").strip()
    selected_badge = request.args.get("badge", "").strip()
    q = request.args.get("q", "").strip()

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
        categories=CATEGORIES,
        selected_category=selected_category,
        selected_badge=selected_badge,
        search_query=q,
    )


@app.get("/about")
def about():
    return render_template("about.html")


@app.route("/quote", methods=["GET", "POST"])
def quote():
    selected_product = request.args.get("product", "").strip()
    db = get_db()
    try:
        products = [dict(r) for r in db.execute("SELECT id, name FROM products ORDER BY id ASC").fetchall()]
    finally:
        db.close()

    user = getattr(g, "current_user", None)
    form_data = {
        "name": request.form.get("name", "").strip() if request.method == "POST" else (user["full_name"] if user else ""),
        "company": request.form.get("company", "").strip() if request.method == "POST" else (user["company"] if user else ""),
        "email": request.form.get("email", "").strip() if request.method == "POST" else (user["email"] if user else ""),
        "phone": request.form.get("phone", "").strip() if request.method == "POST" else (user["phone"] if user else ""),
        "country": request.form.get("country", "Sénégal").strip() if request.method == "POST" else ((user["country"] if user and user["country"] else "Sénégal")),
        "product": request.form.get("product", selected_product).strip() if request.method == "POST" else selected_product,
        "quantity": request.form.get("quantity", "1").strip() if request.method == "POST" else "1",
        "details": request.form.get("details", "").strip() if request.method == "POST" else "",
    }

    if request.method == "POST":
        if not form_data["name"] or not form_data["email"] or not form_data["details"]:
            flash("Veuillez renseigner au minimum votre nom, votre e-mail et les détails de votre besoin.", "error")
            return render_template("devis.html", products=products, form_data=form_data)

        db = get_db()
        try:
            db.execute(
                """
                INSERT INTO quotations (user_id, name, company, email, phone, country, product, quantity, details, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Nouveau')
                """,
                (
                    user["id"] if user else None,
                    form_data["name"],
                    form_data["company"],
                    form_data["email"],
                    form_data["phone"],
                    form_data["country"],
                    form_data["product"],
                    form_data["quantity"] or "1",
                    form_data["details"],
                ),
            )
            db.commit()
        finally:
            db.close()

        flash("Votre demande de devis a bien été enregistrée. Notre équipe vous contactera rapidement.", "success")
        return redirect(url_for("quote"))

    return render_template("devis.html", products=products, form_data=form_data)


@app.route("/register", methods=["GET", "POST"])
def register():
    if getattr(g, "current_user", None):
        return redirect(url_for("quote"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        country = request.form.get("country", "Sénégal").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not full_name or not email or not password:
            flash("Nom complet, adresse e-mail et mot de passe sont obligatoires.", "error")
            return render_template("register.html", form_data=request.form)

        if len(password) < 6:
            flash("Le mot de passe doit contenir au moins 6 caractères.", "error")
            return render_template("register.html", form_data=request.form)

        if confirm and password != confirm:
            flash("Les mots de passe ne correspondent pas.", "error")
            return render_template("register.html", form_data=request.form)

        password_hash = generate_password_hash(password)
        db = get_db()
        try:
            existing = db.execute("SELECT id, is_verified FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
            if existing:
                if existing["is_verified"]:
                    flash("Un compte vérifié existe déjà avec cette adresse e-mail. Connectez-vous.", "error")
                    return redirect(url_for("login"))
                db.execute(
                    """
                    UPDATE users
                    SET full_name = ?, company = ?, phone = ?, country = ?, password_hash = ?
                    WHERE id = ?
                    """,
                    (full_name, company, phone, country, password_hash, existing["id"]),
                )
                db.commit()
            else:
                db.execute(
                    """
                    INSERT INTO users (full_name, company, email, phone, country, password_hash, is_verified)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (full_name, company, email, phone, country, password_hash),
                )
                db.commit()
        finally:
            db.close()

        token = _generate_verify_token(email)
        verify_url = _build_verify_url(token)
        sent, err_msg = send_verification_email(email, full_name, verify_url)
        if sent:
            flash(
                "Inscription enregistrée. Un e-mail de confirmation (valable 30 minutes) a été envoyé à votre boîte mail.",
                "success",
            )
            return redirect(url_for("login"))

        flash(
            f"Compte créé, mais l'envoi de l'e-mail a échoué ({err_msg}). Utilisez ce lien de validation (30 min) : {verify_url}",
            "error",
        )
        return render_template("register.html", form_data=request.form, verify_url=verify_url)

    return render_template("register.html", form_data={})


@app.get("/verify-email/<token>")
def verify_email(token: str):
    email = _verify_email_token(token)
    if not email:
        flash("Ce lien de confirmation est invalide ou a expiré (30 minutes maximum).", "error")
        return redirect(url_for("login"))

    db = get_db()
    try:
        user = db.execute("SELECT id, is_verified FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
        if not user:
            flash("Compte introuvable pour ce lien de confirmation.", "error")
            return redirect(url_for("register"))

        db.execute(
            "UPDATE users SET is_verified = 1, last_seen = CURRENT_TIMESTAMP WHERE id = ?",
            (user["id"],),
        )
        db.commit()
        session.permanent = True
        session["user_id"] = user["id"]
    finally:
        db.close()

    flash("Votre adresse e-mail est confirmée et votre session est ouverte.", "success")
    return redirect(url_for("quote"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if getattr(g, "current_user", None):
        return redirect(url_for("quote"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        db = get_db()
        try:
            user = db.execute(
                "SELECT id, full_name, email, password_hash, is_verified FROM users WHERE LOWER(email) = ?",
                (email,),
            ).fetchone()
            if not user or not check_password_hash(user["password_hash"], password):
                flash("Adresse e-mail ou mot de passe incorrect.", "error")
                return render_template("login.html", email=email)

            if not user["is_verified"]:
                token = _generate_verify_token(user["email"])
                verify_url = _build_verify_url(token)
                sent, _ = send_verification_email(user["email"], user["full_name"], verify_url)
                if sent:
                    flash(
                        "Votre compte n'est pas encore vérifié. Un nouveau lien de confirmation (30 min) vient de vous être envoyé.",
                        "error",
                    )
                else:
                    flash(
                        f"Compte non vérifié. Confirmez votre e-mail via ce lien (30 min) : {verify_url}",
                        "error",
                    )
                return render_template("login.html", email=email, verify_url=verify_url)

            db.execute(
                "UPDATE users SET last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                (user["id"],),
            )
            db.commit()
            session.permanent = True
            session["user_id"] = user["id"]
        finally:
            db.close()

        flash("Connexion réussie.", "success")
        return redirect(url_for("quote"))

    return render_template("login.html", email="")


@app.post("/logout")
def logout():
    session.pop("user_id", None)
    flash("Vous êtes déconnecté.", "success")
    return redirect(url_for("index"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if secrets.compare_digest(username, ADMIN_USERNAME) and _verify_admin_password(password):
            session.permanent = True
            session["is_admin"] = True
            session["admin_user"] = username
            flash("Connexion administrateur réussie.", "success")
            next_url = request.args.get("next") or url_for("admin_dashboard")
            return redirect(next_url)
        flash("Identifiants administrateur invalides.", "error")

    return render_template("admin.html", login_mode=True, stats={}, quotations=[], products=[], statuses=QUOTE_STATUSES, status_filter="", users=[])


@app.post("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    session.pop("admin_user", None)
    flash("Session administrateur fermée.", "success")
    return redirect(url_for("admin_login"))


@app.get("/admin")
@app.get("/admin/dashboard")
@admin_required
def admin_dashboard():
    status_filter = request.args.get("status", "").strip()
    db = get_db()
    try:
        all_quotes = [dict(r) for r in db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()]
        if status_filter and status_filter in QUOTE_STATUSES:
            quotations = [q for q in all_quotes if q.get("status") == status_filter]
        else:
            quotations = all_quotes
            status_filter = ""

        products = [dict(r) for r in db.execute("SELECT * FROM products ORDER BY id ASC").fetchall()]

        raw_users = [
            dict(r)
            for r in db.execute(
                """
                SELECT id, full_name, company, email, phone, country,
                       is_verified, password_hash, last_seen, created_at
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
        "admin.html",
        login_mode=False,
        stats=stats,
        quotations=quotations,
        products=products,
        statuses=QUOTE_STATUSES,
        status_filter=status_filter,
        users=users,
        active_window_minutes=ACTIVE_WINDOW_MINUTES,
    )


@app.post("/admin/quotations/<int:quote_id>/status")
@admin_required
def admin_update_quotation_status(quote_id: int):
    status = request.form.get("status", "Nouveau").strip()
    if status not in QUOTE_STATUSES:
        status = "Nouveau"
    admin_note = request.form.get("admin_note", "").strip()

    db = get_db()
    try:
        db.execute(
            "UPDATE quotations SET status = ?, admin_note = ? WHERE id = ?",
            (status, admin_note, quote_id),
        )
        db.commit()
    finally:
        db.close()

    flash(f"Demande #{quote_id} mise à jour ({status}).", "success")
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

    flash(f"Demande #{quote_id} supprimée.", "success")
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
    writer = csv.writer(buf)
    writer.writerow(["id", "name", "company", "email", "phone", "country", "product", "quantity", "details", "status", "admin_note", "created_at"])
    for r in rows:
        writer.writerow([
            r.get("id", ""),
            r.get("name", ""),
            r.get("company", ""),
            r.get("email", ""),
            r.get("phone", ""),
            r.get("country", ""),
            r.get("product", ""),
            r.get("quantity", ""),
            r.get("details", ""),
            r.get("status", ""),
            r.get("admin_note", ""),
            r.get("created_at", ""),
        ])

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=watex_quotations.csv"},
    )


@app.post("/admin/products/add")
@admin_required
def admin_add_product():
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Routage & switching").strip() or "Routage & switching"
    brand = request.form.get("brand", "Multi-marques").strip() or "Multi-marques"
    badge = request.form.get("badge", "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"
    description = request.form.get("description", "").strip()

    if not name or not description:
        flash("Le nom et la description du produit sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    uploaded_rel = _save_uploaded_image(request.files.get("image_file"))
    image = uploaded_rel or "mikrotik-rb5009.jpg"

    db = get_db()
    try:
        db.execute(
            """
            INSERT INTO products (name, category, brand, badge, image, description)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name, category, brand, badge, image, description),
        )
        db.commit()
    finally:
        db.close()

    flash(f"Produit « {name} » ajouté au catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/products/<int:product_id>/edit")
@admin_required
def admin_edit_product(product_id: int):
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Routage & switching").strip() or "Routage & switching"
    brand = request.form.get("brand", "Multi-marques").strip() or "Multi-marques"
    badge = request.form.get("badge", "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"
    description = request.form.get("description", "").strip()

    if not name or not description:
        flash("Le nom et la description sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    uploaded_rel = _save_uploaded_image(request.files.get("image_file"))

    db = get_db()
    try:
        if uploaded_rel:
            db.execute(
                """
                UPDATE products
                SET name = ?, category = ?, brand = ?, badge = ?, image = ?, description = ?
                WHERE id = ?
                """,
                (name, category, brand, badge, uploaded_rel, description, product_id),
            )
        else:
            db.execute(
                """
                UPDATE products
                SET name = ?, category = ?, brand = ?, badge = ?, description = ?
                WHERE id = ?
                """,
                (name, category, brand, badge, description, product_id),
            )
        db.commit()
    finally:
        db.close()

    flash(f"Produit #{product_id} mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/products/<int:product_id>/delete")
@admin_required
def admin_delete_product(product_id: int):
    db = get_db()
    try:
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
    finally:
        db.close()

    flash(f"Produit #{product_id} supprimé.", "success")
    return redirect(url_for("admin_dashboard"))


if __name__ == "__main__":
    ensure_db_initialized()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")