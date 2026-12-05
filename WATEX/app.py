import os
import csv
import io
import secrets
import smtplib
import sqlite3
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

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "instance" / "watex.db"))
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

app = Flask(__name__)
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

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Réseaux',
            brand TEXT DEFAULT '',
            description TEXT DEFAULT '',
            price REAL DEFAULT 0,
            condition TEXT DEFAULT 'Occasion',
            stock INTEGER DEFAULT 0,
            image TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            company TEXT DEFAULT '',
            email TEXT NOT NULL UNIQUE,
            phone TEXT DEFAULT '',
            country TEXT NOT NULL DEFAULT 'Sénégal',
            password_hash TEXT NOT NULL,
            is_verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS quotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT DEFAULT '',
            company TEXT DEFAULT '',
            product TEXT DEFAULT '',
            quantity INTEGER DEFAULT 1,
            message TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Nouveau',
            admin_note TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)
        user_cols = [r[1] for r in db.execute("PRAGMA table_info(users)").fetchall()]
        if "is_verified" not in user_cols:
            db.execute("ALTER TABLE users ADD COLUMN is_verified INTEGER NOT NULL DEFAULT 0")

        quote_cols = [r[1] for r in db.execute("PRAGMA table_info(quotations)").fetchall()]
        if "user_id" not in quote_cols:
            db.execute("ALTER TABLE quotations ADD COLUMN user_id INTEGER")

        count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count == 0:
            db.executemany("""
                INSERT INTO products (name, category, brand, description, price, condition, stock)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, [
                ("Switch manageable 24 ports", "Switch", "Cisco", "Switch Ethernet manageable pour réseau d'entreprise.", 0, "Occasion", 2),
                ("Routeur professionnel", "Routeur", "MikroTik", "Routeur pour PME et infrastructure réseau.", 0, "Occasion", 3),
                ("Point d'accès Wi-Fi", "Wi-Fi", "Ubiquiti", "Point d'accès sans fil pour couverture professionnelle.", 0, "Neuf", 4),
            ])


def csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    with get_db() as db:
        return db.execute(
            "SELECT id, full_name, company, email, phone, country, is_verified FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


@app.context_processor
def inject_globals():
    return {
        "csrf_token": csrf_token,
        "badge_catalog": {
            "Nouveau": "new",
            "En cours": "progress",
            "Envoyé": "sent",
            "Terminé": "done",
            "Annulé": "cancelled",
        },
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
        return ""
    if not allowed_file(file.filename):
        raise ValueError("Format d'image non autorisé. Utilisez PNG, JPG, JPEG, WEBP ou GIF.")
    safe_name = secure_filename(file.filename)
    extension = safe_name.rsplit(".", 1)[1].lower()
    filename = f"{secrets.token_hex(8)}.{extension}"
    file.save(UPLOAD_DIR / filename)
    return filename


def delete_image(filename):
    if filename:
        path = UPLOAD_DIR / Path(filename).name
        if path.exists() and path.is_file():
            path.unlink()


def get_product_or_404(product_id):
    with get_db() as db:
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if product is None:
        abort(404)
    return product


@app.route("/")
def index():
    with get_db() as db:
        products = db.execute(
            "SELECT * FROM products WHERE active = 1 ORDER BY created_at DESC LIMIT 6"
        ).fetchall()
    return render_template("index.html", products=products)


@app.route("/catalogue")
def catalogue():
    category = request.args.get("category", "").strip()
    search = request.args.get("q", "").strip()
    sql = "SELECT * FROM products WHERE active = 1"
    params = []
    if category:
        sql += " AND category = ?"
        params.append(category)
    if search:
        sql += " AND (name LIKE ? OR brand LIKE ? OR description LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term, term])
    sql += " ORDER BY created_at DESC"
    with get_db() as db:
        products = db.execute(sql, params).fetchall()
        categories = db.execute(
            "SELECT DISTINCT category FROM products WHERE active = 1 ORDER BY category"
        ).fetchall()
    return render_template("catalogue.html", products=products, categories=categories,
                           selected_category=category, search=search)


@app.route("/about")
@app.route("/a-propos")
def about():
    return render_template("about.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("devis"))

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
        with get_db() as db:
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

    with get_db() as db:
        user = db.execute("SELECT id, full_name, is_verified FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            flash("Aucun compte associé à ce lien.", "error")
            return redirect(url_for("register"))

        if not user["is_verified"]:
            db.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user["id"],))

        session["user_id"] = user["id"]
        session["_csrf_token"] = secrets.token_urlsafe(32)

    flash(f"Adresse e-mail confirmée ! Bienvenue sur WATEX, {user['full_name']}.", "success")
    return redirect(url_for("devis"))


@app.route("/resend-verification", methods=["GET", "POST"])
def resend_verification():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        with get_db() as db:
            user = db.execute(
                "SELECT full_name, is_verified FROM users WHERE email = ?", (email,)
            ).fetchone()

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
        return redirect(url_for("devis"))

    next_url = request.args.get("next", "")
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")

        with get_db() as db:
            user = db.execute(
                "SELECT id, full_name, email, password_hash, is_verified FROM users WHERE email = ?",
                (email,),
            ).fetchone()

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
            return redirect(url_for("devis"))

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
    if request.method == "POST":
        name = request.form.get("name", "").strip() or (current["full_name"] if current else "")
        email = request.form.get("email", "").strip() or (current["email"] if current else "")
        phone = request.form.get("phone", "").strip() or (current["phone"] if current else "")
        company = request.form.get("company", "").strip() or (current["company"] if current else "")
        product = request.form.get("product", "").strip()
        message = request.form.get("message", "").strip()
        try:
            quantity = max(1, int(request.form.get("quantity", "1")))
        except ValueError:
            quantity = 1
        if not name or not email:
            flash("Veuillez renseigner votre nom et votre adresse e-mail.", "error")
            return redirect(url_for("devis"))
        with get_db() as db:
            db.execute("""
                INSERT INTO quotations (user_id, name, email, phone, company, product, quantity, message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (session.get("user_id"), name, email, phone, company, product, quantity, message))
        flash("Votre demande de devis a bien été envoyée.", "success")
        return redirect(url_for("devis"))
    with get_db() as db:
        products = db.execute(
            "SELECT id, name FROM products WHERE active = 1 ORDER BY name"
        ).fetchall()
    return render_template("devis.html", products=products, user=current)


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
    with get_db() as db:
        stats = {
            "total": db.execute("SELECT COUNT(*) FROM quotations").fetchone()[0],
            "nouveau": db.execute("SELECT COUNT(*) FROM quotations WHERE status = 'Nouveau'").fetchone()[0],
            "en_cours": db.execute("SELECT COUNT(*) FROM quotations WHERE status = 'En cours'").fetchone()[0],
            "envoye": db.execute("SELECT COUNT(*) FROM quotations WHERE status = 'Envoyé'").fetchone()[0],
        }
        q_sql = "SELECT * FROM quotations"
        q_params = []
        if status_filter:
            q_sql += " WHERE status = ?"
            q_params.append(status_filter)
        q_sql += " ORDER BY created_at DESC"
        quotations = db.execute(q_sql, q_params).fetchall()
        products = db.execute("SELECT * FROM products ORDER BY created_at DESC").fetchall()
    statuses = ["Nouveau", "En cours", "Envoyé", "Terminé", "Annulé"]
    return render_template(
        "admin.html", login_mode=False, stats=stats, quotations=quotations,
        products=products, statuses=statuses, status_filter=status_filter
    )


@app.route("/admin/products/add", methods=["POST"])
@admin_required
def admin_add_product():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Le nom du produit est obligatoire.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        price = max(0, float(request.form.get("price", "0") or 0))
        stock = max(0, int(request.form.get("stock", "0") or 0))
    except ValueError:
        flash("Prix ou stock invalide.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        image = save_uploaded_image(request.files.get("image_file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_dashboard"))
    with get_db() as db:
        db.execute("""
            INSERT INTO products (name, category, brand, description, price, condition, stock, image, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, (
            name, request.form.get("category", "Réseaux").strip(),
            request.form.get("brand", "").strip(), request.form.get("description", "").strip(),
            price, request.form.get("condition", "Occasion").strip(), stock, image
        ))
    flash("Produit ajouté au catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:product_id>/edit", methods=["POST"])
@admin_required
def admin_edit_product(product_id):
    old = get_product_or_404(product_id)
    name = request.form.get("name", "").strip()
    if not name:
        flash("Le nom du produit est obligatoire.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        price = max(0, float(request.form.get("price", "0") or 0))
        stock = max(0, int(request.form.get("stock", "0") or 0))
    except ValueError:
        flash("Prix ou stock invalide.", "error")
        return redirect(url_for("admin_dashboard"))
    image = old["image"] or ""
    try:
        uploaded = save_uploaded_image(request.files.get("image_file"))
        if uploaded:
            image = uploaded
            delete_image(old["image"])
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_dashboard"))
    with get_db() as db:
        db.execute("""
            UPDATE products SET name=?, category=?, brand=?, description=?, price=?,
            condition=?, stock=?, image=?, active=? WHERE id=?
        """, (
            name, request.form.get("category", "Réseaux").strip(),
            request.form.get("brand", "").strip(), request.form.get("description", "").strip(),
            price, request.form.get("condition", "Occasion").strip(), stock, image,
            1 if request.form.get("active") == "on" else 0, product_id
        ))
    flash("Produit mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_delete_product(product_id):
    product = get_product_or_404(product_id)
    with get_db() as db:
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
    delete_image(product["image"])
    flash("Produit supprimé.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/status", methods=["POST"])
@admin_required
def admin_update_quotation_status(quote_id):
    status = request.form.get("status", "")
    allowed = {"Nouveau", "En cours", "Envoyé", "Terminé", "Annulé"}
    if status not in allowed:
        abort(400, description="Statut non autorisé.")
    with get_db() as db:
        result = db.execute(
            "UPDATE quotations SET status=?, admin_note=? WHERE id=?",
            (status, request.form.get("admin_note", "").strip(), quote_id)
        )
        if result.rowcount == 0:
            abort(404)
    flash("Statut de la demande mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/delete", methods=["POST"])
@admin_required
def admin_delete_quotation(quote_id):
    with get_db() as db:
        result = db.execute("DELETE FROM quotations WHERE id = ?", (quote_id,))
        if result.rowcount == 0:
            abort(404)
    flash("Demande de devis supprimée.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/export.csv")
@admin_required
def export_quotations_csv():
    with get_db() as db:
        rows = db.execute("SELECT * FROM quotations ORDER BY created_at DESC").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Nom", "Email", "Téléphone", "Entreprise", "Produit", "Quantité", "Message", "Statut", "Note admin", "Date"])
    for row in rows:
        writer.writerow([row["id"], row["name"], row["email"], row["phone"], row["company"],
                         row["product"], row["quantity"], row["message"], row["status"],
                         row["admin_note"], row["created_at"]])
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


with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")