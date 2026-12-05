import csv
import io
import os
import secrets
import smtplib
from email.message import EmailMessage
from functools import wraps
from pathlib import Path
from datetime import datetime
from flask import (
    Flask, render_template, request, redirect, url_for, session, flash,
    abort, send_file
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
from database import get_db, init_db

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "instance" / "watex.sqlite"))
UPLOAD_DIR = BASE_DIR / "static" / "img"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

app = Flask(__name__)
app.config["DATABASE"] = DB_PATH
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = str(UPLOAD_DIR)
app.config["ADMIN_USER"] = os.getenv("ADMIN_USER", "admin")
app.config["ADMIN_PASS"] = os.getenv("ADMIN_PASS", "")
app.config["ADMIN_PASS_HASH"] = os.getenv("ADMIN_PASS_HASH", "")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER"):
    app.config["SESSION_COOKIE_SECURE"] = True

WHATSAPP_NUMBER = os.getenv("WHATSAPP_NUMBER", "221771434837").strip()
STATUSES = ["Nouveau", "En cours", "Envoyé", "Terminé", "Annulé"]

BADGE_CATALOG = {
    "stock_dakar": {
        "label": "🟢 En Stock Dakar (Livraison 24h)",
        "css": "badge-dakar",
    },
    "express_europe": {
        "label": "🔵 Commande Express Europe (5 à 7j)",
        "css": "badge-europe",
    },
    "grade_a": {
        "label": "🏷️ Reconditionné Certifié Grade A (Garanti 6 mois)",
        "css": "badge-grade-a",
    },
}

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)


def _open_db():
    try:
        return get_db(app.config["DATABASE"])
    except TypeError:
        return get_db()


def _bootstrap_db():
    try:
        init_db(app.config["DATABASE"])
    except TypeError:
        init_db()


def csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    db = _open_db()
    try:
        return db.execute(
            "SELECT id, full_name, company, email, phone, country, is_verified FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    finally:
        db.close()


@app.context_processor
def inject_globals():
    return {
        "csrf_token": csrf_token,
        "badge_catalog": BADGE_CATALOG,
        "statuses": STATUSES,
        "current_year": datetime.now().year,
        "current_user": get_current_user(),
        "whatsapp_number": WHATSAPP_NUMBER,
    }


@app.before_request
def protect_post_requests():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        saved = session.get("_csrf_token", "")
        if not sent or not saved or not secrets.compare_digest(sent, saved):
            abort(400, description="Jeton de sécurité invalide. Rechargez la page et réessayez.")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Veuillez vous inscrire ou vous connecter pour demander un devis.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def generate_verification_token(email: str) -> str:
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])
    return serializer.dumps(email, salt="watex-email-verify")


def confirm_verification_token(token: str, max_age: int = 1800) -> str | None:
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])
    try:
        return serializer.loads(token, salt="watex-email-verify", max_age=max_age)
    except (SignatureExpired, BadSignature):
        return None


def send_verification_email(to_email: str, full_name: str, verify_url: str) -> bool:
    host = os.getenv("MAIL_SERVER", "").strip()
    port = int(os.getenv("MAIL_PORT", "587"))
    use_tls = os.getenv("MAIL_USE_TLS", "1").strip().lower() in ("1", "true", "yes", "on")
    user = os.getenv("MAIL_USERNAME", "").strip()
    password = os.getenv("MAIL_PASSWORD", "").strip()
    sender = os.getenv("MAIL_DEFAULT_SENDER", user).strip()

    if not host or not user or not password or not sender:
        app.logger.error("Configuration SMTP incomplète (MAIL_SERVER/USERNAME/PASSWORD).")
        return False

    site_url = url_for("index", _external=True)

    msg = EmailMessage()
    msg["Subject"] = "Confirmez votre adresse e-mail — Bienvenue chez WATEX"
    msg["From"] = sender
    msg["To"] = to_email

    msg.set_content(
        f"Bonjour {full_name},\n\n"
        "Bienvenue sur WATEX !\n\n"
        "Merci d'avoir créé votre compte sur notre plateforme. WATEX accompagne les "
        "entreprises, institutions et intégrateurs au Sénégal et en Afrique de l'Ouest "
        "dans le déploiement de leurs équipements réseaux, télécoms et infrastructures IT : "
        "matériel disponible en stock à Dakar (livraison 24h), commandes Express Europe "
        "(5 à 7 jours) et équipements reconditionnés certifiés Grade A.\n\n"
        "Pour confirmer que cette adresse e-mail vous appartient et activer votre compte, "
        "cliquez sur le lien suivant (valable 30 minutes) :\n\n"
        f"{verify_url}\n\n"
        "--- Informations & Localisation ---\n"
        f"Site officiel : {site_url}\n"
        "Siège & Logistique : Dakar, Sénégal\n"
        f"Support WhatsApp : +{WHATSAPP_NUMBER}\n\n"
        "Si vous n'êtes pas à l'origine de cette inscription, vous pouvez ignorer cet e-mail.\n\n"
        "Cordialement,\n"
        "L'équipe WATEX — Solutions Réseaux & Infrastructures IT (Sénégal)"
    )

    msg.add_alternative(
        f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: auto; color: #1f2937; line-height: 1.6; border: 1px solid #e5e7eb; border-radius: 8px; padding: 24px;">
            <h2 style="color: #0f4c81; margin-top: 0;">Bienvenue chez WATEX, {full_name} !</h2>
            <p>
                Nous sommes ravis de vous accueillir sur <strong>WATEX</strong>, votre partenaire B2B
                spécialisé dans les équipements <strong>réseaux, télécoms et infrastructures informatiques</strong>
                au Sénégal et en Afrique de l'Ouest.
            </p>
            <p>
                <strong>Pourquoi utiliser notre plateforme ?</strong><br>
                WATEX vous permet d'accéder rapidement à du matériel professionnel fiable — en
                <strong>stock immédiat à Dakar (livraison 24h)</strong>, sur
                <strong>commande Express Europe (5 à 7 jours)</strong> ou en
                <strong>reconditionné certifié Grade A</strong> — et d'obtenir des cotations B2B sur mesure rapidement.
            </p>
            <div style="text-align: center; margin: 28px 0;">
                <a href="{verify_url}"
                   style="background-color: #0f4c81; color: #ffffff; padding: 14px 26px; text-decoration: none; border-radius: 6px; font-weight: bold; display: inline-block;">
                    Confirmer mon adresse e-mail
                </a>
            </div>
            <p style="font-size: 13px; color: #6b7280;">
                Ce lien est personnel et expire dans <strong>30 minutes</strong>. Si le bouton ne fonctionne pas, copiez ce lien dans votre navigateur :<br>
                <a href="{verify_url}" style="color: #0f4c81;">{verify_url}</a>
            </p>
            <hr style="border: none; border-top: 1px solid #e5e7eb; margin: 24px 0;">
            <p style="font-size: 13px; color: #4b5563; margin-bottom: 0;">
                <strong>WATEX Sénégal</strong> — Dakar, Sénégal<br>
                Site web : <a href="{site_url}" style="color: #0f4c81;">{site_url}</a><br>
                Assistance B2B & WhatsApp : +{WHATSAPP_NUMBER}
            </p>
        </div>
        """,
        subtype="html",
    )

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            if use_tls:
                server.starttls()
                server.ehlo()
            server.login(user, password)
            server.send_message(msg)
        return True
    except Exception as exc:
        app.logger.exception("Échec envoi e-mail de vérification à %s : %s", to_email, exc)
        return False


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_uploaded_image(file):
    if not file or not file.filename:
        return "mikrotik-rb5009.jpg"
    if not allowed_file(file.filename):
        raise ValueError("Format d'image non autorisé. Utilisez PNG, JPG, JPEG, WEBP ou GIF.")
    safe_name = secure_filename(file.filename)
    extension = safe_name.rsplit(".", 1)[1].lower()
    filename = f"{secrets.token_hex(8)}.{extension}"
    file.save(UPLOAD_DIR / filename)
    return filename


def delete_image(filename):
    protected = {
        "mikrotik-rb5009.jpg", "mikrotik-ccr2004.jpg", "cisco-2960x.jpg",
        "cisco-c9200l.jpg", "mikrotik-crs326.jpg", "signalfire-ai9.jpg",
        "otdr-fibre.jpg", "module-sfp-10g.jpg", "cable-fibre-ftth.jpg",
        "unifi-u6-pro.jpg", "unifi-u7-pro.jpg", "yealink-t46u.jpg",
        "dell-r640.jpg", "hikvision-cam.jpg", "baie-reseau-12u.jpg",
        "watex-logo.jpeg",
    }
    if filename and Path(filename).name not in protected:
        path = UPLOAD_DIR / Path(filename).name
        if path.exists() and path.is_file():
            path.unlink()


def get_product_or_404(product_id):
    db = _open_db()
    try:
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    finally:
        db.close()
    if product is None:
        abort(404)
    return product


@app.route("/")
def index():
    db = _open_db()
    try:
        products = db.execute("SELECT * FROM products ORDER BY id ASC LIMIT 6").fetchall()
    finally:
        db.close()
    return render_template("index.html", products=products)


@app.route("/catalogue")
def catalogue():
    category = request.args.get("category", "").strip()
    brand = request.args.get("brand", "").strip()
    badge = request.args.get("badge", "").strip()
    search = request.args.get("q", "").strip()

    sql = "SELECT * FROM products WHERE 1=1"
    params = []
    if category:
        sql += " AND category = ?"
        params.append(category)
    if brand:
        sql += " AND brand = ?"
        params.append(brand)
    if badge in BADGE_CATALOG:
        sql += " AND badge = ?"
        params.append(badge)
    if search:
        sql += " AND (name LIKE ? OR brand LIKE ? OR description LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term, term])
    sql += " ORDER BY id ASC"

    db = _open_db()
    try:
        products = db.execute(sql, params).fetchall()
        categories = db.execute("SELECT DISTINCT category FROM products ORDER BY category").fetchall()
    finally:
        db.close()

    return render_template(
        "catalogue.html",
        products=products,
        categories=categories,
        selected_category=category,
        selected_brand=brand,
        selected_badge=badge,
        search=search,
    )


@app.route("/about")
@app.route("/a-propos")
def about():
    return render_template("about.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("quote"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        country = request.form.get("country", "Sénégal").strip()
        password = request.form.get("password", "")

        if not full_name or not email or not password:
            flash("Veuillez renseigner votre nom complet, votre adresse e-mail et un mot de passe.", "error")
            return render_template("register.html")

        password_hash = generate_password_hash(password)
        db = _open_db()
        try:
            existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if existing:
                flash("Un compte existe déjà avec cette adresse e-mail. Connectez-vous.", "error")
                return redirect(url_for("login"))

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

        token = generate_verification_token(email)
        verify_url = url_for("verify_email", token=token, _external=True)
        sent = send_verification_email(email, full_name, verify_url)

        if sent:
            flash(
                "Compte créé ! Un e-mail de bienvenue avec un lien de confirmation (valable 30 min) "
                "a été envoyé à votre adresse. Cliquez dessus pour activer votre compte.",
                "success",
            )
        else:
            flash(
                "Compte créé, mais l'envoi de l'e-mail de confirmation a échoué. "
                "Vérifiez votre adresse ou demandez un renvoi depuis la page de connexion.",
                "error",
            )
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/verify/<token>")
def verify_email(token: str):
    email = confirm_verification_token(token, max_age=1800)
    if not email:
        flash("Le lien de confirmation est invalide ou a expiré (30 min). Demandez un nouveau lien.", "error")
        return redirect(url_for("resend_verification"))

    db = _open_db()
    try:
        user = db.execute("SELECT id, full_name, is_verified FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            flash("Aucun compte associé à ce lien.", "error")
            return redirect(url_for("register"))

        if not user["is_verified"]:
            db.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user["id"],))
            db.commit()

        session["user_id"] = user["id"]
        session["_csrf_token"] = secrets.token_urlsafe(32)
    finally:
        db.close()

    flash(f"Adresse e-mail confirmée ! Bienvenue sur WATEX, {user['full_name']}.", "success")
    return redirect(url_for("quote"))


@app.route("/resend-verification", methods=["GET", "POST"])
def resend_verification():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        db = _open_db()
        try:
            user = db.execute(
                "SELECT full_name, is_verified FROM users WHERE email = ?", (email,)
            ).fetchone()
        finally:
            db.close()

        if user and not user["is_verified"]:
            token = generate_verification_token(email)
            verify_url = url_for("verify_email", token=token, _external=True)
            send_verification_email(email, user["full_name"], verify_url)

        flash(
            "Si un compte non vérifié existe pour cette adresse, un nouveau lien de confirmation vient d'être envoyé.",
            "success",
        )
        return redirect(url_for("login"))

    return render_template("login.html", next_url="")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("quote"))

    next_url = request.args.get("next", "")
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")

        db = _open_db()
        try:
            user = db.execute(
                "SELECT id, full_name, email, password_hash, is_verified FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        finally:
            db.close()

        if user and check_password_hash(user["password_hash"], password):
            if not user["is_verified"]:
                flash(
                    "Votre adresse e-mail n'est pas encore confirmée. "
                    "Cliquez sur le lien reçu par e-mail avant de vous connecter.",
                    "error",
                )
                return redirect(url_for("login"))

            session["user_id"] = user["id"]
            session["_csrf_token"] = secrets.token_urlsafe(32)
            flash(f"Bienvenue {user['full_name']}, vous êtes connecté.", "success")
            if next_url.startswith("/"):
                return redirect(next_url)
            return redirect(url_for("quote"))

        flash("Adresse e-mail ou mot de passe incorrect.", "error")

    return render_template("login.html", next_url=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    flash("Vous êtes déconnecté.", "success")
    return redirect(url_for("index"))


@app.route("/devis", methods=["GET", "POST"])
@app.route("/demander-un-devis", methods=["GET", "POST"])
@app.route("/quote", methods=["GET", "POST"], endpoint="quote")
@login_required
def devis():
    current = get_current_user()
    selected_product = request.args.get("produit", "").strip()

    if request.method == "POST":
        name = request.form.get("name", "").strip() or (current["full_name"] if current else "")
        company = request.form.get("company", "").strip() or (current["company"] if current else "")
        email = request.form.get("email", "").strip() or (current["email"] if current else "")
        phone = request.form.get("phone", "").strip() or (current["phone"] if current else "")
        country = request.form.get("country", "Sénégal").strip() or (current["country"] if current else "Sénégal")
        product = request.form.get("product", "").strip()
        quantity = (request.form.get("quantity", "1") or "1").strip()
        details = (request.form.get("details") or request.form.get("message") or "").strip()

        if not name or not email or not product:
            flash("Veuillez renseigner votre nom, votre adresse e-mail et le matériel souhaité (*).", "error")
            return redirect(url_for("quote"))

        db = _open_db()
        try:
            db.execute(
                """
                INSERT INTO quotations (user_id, name, company, email, phone, country, product, quantity, details, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Nouveau')
                """,
                (session.get("user_id"), name, company, email, phone, country, product, quantity, details),
            )
            db.commit()
        finally:
            db.close()

        flash("Votre demande de cotation B2B a été enregistrée. Notre équipe vous répond sous 2h.", "success")
        return redirect(url_for("quote"))

    db = _open_db()
    try:
        products = db.execute("SELECT id, name FROM products ORDER BY id ASC").fetchall()
    finally:
        db.close()

    return render_template("devis.html", products=products, user=current, selected_product=selected_product)


@app.route("/admin", methods=["GET"])
def admin():
    if not session.get("is_admin"):
        return redirect(url_for("admin_login"))
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        expected_user = app.config["ADMIN_USER"]
        password_hash = app.config["ADMIN_PASS_HASH"]
        plain_password = app.config["ADMIN_PASS"]
        valid_password = (
            check_password_hash(password_hash, password) if password_hash
            else bool(plain_password) and secrets.compare_digest(password, plain_password)
        )
        if secrets.compare_digest(username, expected_user) and valid_password:
            session.clear()
            session["is_admin"] = True
            session["admin_user"] = username
            flash("Connexion réussie.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Identifiants incorrects. Vérifiez ADMIN_USER et ADMIN_PASS dans les variables d'environnement.", "error")
    return render_template("admin.html", login_mode=True)


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.clear()
    flash("Vous êtes déconnecté.", "success")
    return redirect(url_for("admin_login"))


@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    status_filter = request.args.get("status", "").strip()
    db = _open_db()
    try:
        all_quotations = db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()
        products = db.execute("SELECT * FROM products ORDER BY id ASC").fetchall()
    finally:
        db.close()

    stats = {
        "total": len(all_quotations),
        "nouveau": sum(1 for q in all_quotations if (q["status"] or "").strip() == "Nouveau"),
        "en_cours": sum(1 for q in all_quotations if (q["status"] or "").strip() == "En cours"),
        "envoye": sum(1 for q in all_quotations if (q["status"] or "").strip() in ("Envoyé", "Envoyée")),
    }

    if status_filter and status_filter in STATUSES:
        quotations = [q for q in all_quotations if (q["status"] or "").strip() == status_filter]
    else:
        status_filter = ""
        quotations = all_quotations

    return render_template(
        "admin.html",
        login_mode=False,
        stats=stats,
        quotations=quotations,
        products=products,
        statuses=STATUSES,
        status_filter=status_filter,
    )


@app.route("/admin/products/add", methods=["POST"])
@admin_required
def admin_add_product():
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Routage & switching").strip()
    description = request.form.get("description", "").strip()
    brand = request.form.get("brand", "Multi-marques").strip()
    badge = request.form.get("badge", "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"

    if not name or not description:
        flash("Le nom et la description du produit sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    try:
        uploaded = save_uploaded_image(request.files.get("image_file"))
        image = uploaded if request.files.get("image_file") and request.files.get("image_file").filename else (
            request.form.get("image", "").strip() or "mikrotik-rb5009.jpg"
        )
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_dashboard"))

    db = _open_db()
    try:
        db.execute(
            """
            INSERT INTO products (name, category, description, brand, image, badge)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name, category, description, brand, image, badge),
        )
        db.commit()
    finally:
        db.close()

    flash("Équipement ajouté au catalogue WATEX.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:product_id>/edit", methods=["POST"])
@admin_required
def admin_edit_product(product_id):
    old = get_product_or_404(product_id)
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Routage & switching").strip()
    description = request.form.get("description", "").strip()
    brand = request.form.get("brand", "Multi-marques").strip()
    badge = request.form.get("badge", old["badge"] or "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"

    if not name or not description:
        flash("Le nom et la description du produit sont obligatoires.", "error")
        return redirect(url_for("admin_dashboard"))

    image = old["image"] or "mikrotik-rb5009.jpg"
    try:
        file = request.files.get("image_file")
        if file and file.filename:
            uploaded = save_uploaded_image(file)
            delete_image(old["image"])
            image = uploaded
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_dashboard"))

    db = _open_db()
    try:
        db.execute(
            """
            UPDATE products
            SET name = ?, category = ?, description = ?, brand = ?, image = ?, badge = ?
            WHERE id = ?
            """,
            (name, category, description, brand, image, badge, product_id),
        )
        db.commit()
    finally:
        db.close()

    flash("Équipement mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_delete_product(product_id):
    product = get_product_or_404(product_id)
    db = _open_db()
    try:
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
    finally:
        db.close()
    delete_image(product["image"])
    flash("Équipement supprimé du catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/status", methods=["POST"])
@admin_required
def admin_update_quotation_status(quote_id):
    status = request.form.get("status", "")
    if status not in STATUSES:
        abort(400, description="Statut non autorisé.")
    admin_note = request.form.get("admin_note", "").strip()

    db = _open_db()
    try:
        result = db.execute(
            "UPDATE quotations SET status = ?, admin_note = ? WHERE id = ?",
            (status, admin_note, quote_id),
        )
        db.commit()
        if result.rowcount == 0:
            abort(404)
    finally:
        db.close()

    flash("Statut de la cotation mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/delete", methods=["POST"])
@admin_required
def admin_delete_quotation(quote_id):
    db = _open_db()
    try:
        result = db.execute("DELETE FROM quotations WHERE id = ?", (quote_id,))
        db.commit()
        if result.rowcount == 0:
            abort(404)
    finally:
        db.close()

    flash("Demande de cotation supprimée.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/export.csv")
@admin_required
def export_quotations_csv():
    db = _open_db()
    try:
        rows = db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()
    finally:
        db.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Nom", "Entreprise", "Email", "Téléphone", "Pays", "Produit", "Quantité", "Détails", "Statut", "Note admin", "Date"])
    for row in rows:
        writer.writerow([
            row["id"], row["name"], row["company"], row["email"], row["phone"],
            row["country"], row["product"], row["quantity"], row["details"],
            row["status"], row["admin_note"], row["created_at"],
        ])
    memory = io.BytesIO(output.getvalue().encode("utf-8-sig"))
    memory.seek(0)
    return send_file(memory, mimetype="text/csv", as_attachment=True,
                     download_name="watex_demandes_devis.csv")


@app.errorhandler(400)
def bad_request(error):
    return render_template("404.html", error_message=getattr(error, "description", "Requête invalide.")), 400


@app.errorhandler(404)
def not_found(error):
    return render_template("404.html", error_message="La page demandée est introuvable."), 404


_bootstrap_db()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")