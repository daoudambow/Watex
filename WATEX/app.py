import csv, io, os, secrets, smtplib, uuid
from email.message import EmailMessage
from functools import wraps
from pathlib import Path
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
)
from werkzeug.security import check_password_hash, generate_password_hash
from database import get_db, init_db

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "instance" / "watex.sqlite"

app = Flask(__name__)
app.config["DATABASE"] = str(DB_PATH)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER"):
    app.config["SESSION_COOKIE_SECURE"] = True

ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "")
ADMIN_PASS_HASH = os.environ.get("ADMIN_PASS_HASH", "")
WHATSAPP_NUMBER = os.environ.get("WHATSAPP_NUMBER", "221771434837")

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


def get_csrf_token() -> str:
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(24)
    return session["_csrf_token"]


def validate_csrf():
    token = request.form.get("csrf_token", "")
    if not token or token != session.get("_csrf_token"):
        abort(403, description="Jeton CSRF invalide ou expiré.")


def send_confirmation_email(to_email: str, full_name: str) -> bool:
    host = os.getenv("MAIL_SERVER", "").strip()
    port = int(os.getenv("MAIL_PORT", "587"))
    user = os.getenv("MAIL_USERNAME", "").strip()
    password = os.getenv("MAIL_PASSWORD", "").strip()
    sender = os.getenv("MAIL_DEFAULT_SENDER", user).strip()

    if not host or not user or not password or not sender:
        return False

    msg = EmailMessage()
    msg["Subject"] = "Confirmation de votre inscription — WATEX"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        f"Bonjour {full_name},\n\n"
        "Votre compte WATEX a bien été créé. Vous pouvez désormais vous connecter "
        "pour demander une cotation ou passer commande.\n\n"
        "Cordialement,\nL'équipe WATEX"
    )

    try:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.starttls()
            server.login(user, password)
            server.send_message(msg)
        return True
    except Exception:
        return False


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    db = _open_db()
    try:
        return db.execute(
            "SELECT id, full_name, company, email, phone, country FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    finally:
        db.close()


def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Veuillez vous inscrire ou vous connecter pour demander une cotation ou commander.", "error")
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped


@app.context_processor
def inject_globals():
    return {
        "csrf_token": get_csrf_token,
        "badge_catalog": BADGE_CATALOG,
        "whatsapp_number": WHATSAPP_NUMBER,
        "current_user": get_current_user(),
    }


def admin_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


def _bootstrap_db():
    try:
        init_db(app.config["DATABASE"])
    except TypeError:
        init_db()


_bootstrap_db()


def _open_db():
    try:
        return get_db(app.config["DATABASE"])
    except TypeError:
        return get_db()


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

    query = "SELECT * FROM products WHERE 1=1"
    params = []
    if category:
        query += " AND category = ?"
        params.append(category)
    if brand:
        query += " AND brand = ?"
        params.append(brand)
    if badge in BADGE_CATALOG:
        query += " AND badge = ?"
        params.append(badge)
    query += " ORDER BY id ASC"

    db = _open_db()
    try:
        products = db.execute(query, params).fetchall()
    finally:
        db.close()
    return render_template(
        "catalogue.html",
        products=products,
        selected_category=category,
        selected_brand=brand,
        selected_badge=badge,
    )


@app.route("/a-propos")
@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("quote"))

    if request.method == "POST":
        validate_csrf()
        full_name = request.form.get("full_name", "").strip()
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        country = request.form.get("country", "Sénégal").strip()
        password = request.form.get("password", "")

        if not full_name or not email or not password:
            flash("Veuillez renseigner votre nom complet, votre email et un mot de passe.", "error")
            return render_template("register.html")

        password_hash = generate_password_hash(password)
        db = _open_db()
        try:
            existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if existing:
                flash("Un compte existe déjà avec cette adresse email. Connectez-vous.", "error")
                return redirect(url_for("login"))

            db.execute(
                """
                INSERT INTO users (full_name, company, email, phone, country, password_hash)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (full_name, company, email, phone, country, password_hash),
            )
            db.commit()
            user = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        finally:
            db.close()

        sent = send_confirmation_email(email, full_name)
        if user:
            session["user_id"] = user["id"]
            session["_csrf_token"] = secrets.token_hex(24)

        if sent:
            flash("Inscription réussie ! Un email de confirmation vous a été envoyé.", "success")
        else:
            flash("Inscription réussie ! Votre compte est actif (email de confirmation non configuré ou indisponible).", "success")
        return redirect(url_for("quote"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("quote"))

    next_url = request.args.get("next", "")
    if request.method == "POST":
        validate_csrf()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")

        db = _open_db()
        try:
            user = db.execute(
                "SELECT id, full_name, email, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        finally:
            db.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["_csrf_token"] = secrets.token_hex(24)
            flash(f"Bienvenue {user['full_name']}, vous êtes connecté.", "success")
            if next_url.startswith("/"):
                return redirect(next_url)
            return redirect(url_for("quote"))

        flash("Email ou mot de passe incorrect.", "error")

    return render_template("login.html", next_url=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    validate_csrf()
    session.pop("user_id", None)
    flash("Vous êtes déconnecté.", "success")
    return redirect(url_for("index"))


@app.route("/demander-un-devis", methods=["GET", "POST"])
@app.route("/devis", methods=["GET", "POST"])
@app.route("/quote", methods=["GET", "POST"], endpoint="quote")
@login_required
def devis():
    selected_product = request.args.get("produit", "").strip()
    user = get_current_user()

    if request.method == "POST":
        validate_csrf()
        name = request.form.get("name", "").strip() or (user["full_name"] if user else "")
        company = request.form.get("company", "").strip() or (user["company"] if user else "")
        email = request.form.get("email", "").strip() or (user["email"] if user else "")
        phone = request.form.get("phone", "").strip() or (user["phone"] if user else "")
        country = request.form.get("country", "Sénégal").strip() or (user["country"] if user else "Sénégal")
        product = request.form.get("product", "").strip()
        quantity = request.form.get("quantity", "1").strip()
        details = request.form.get("details", "").strip()

        if not name or not email or not product:
            flash("Veuillez renseigner votre nom, votre email et le matériel souhaité (*).", "error")
            return render_template("devis.html", selected_product=product, user=user)

        db = _open_db()
        try:
            db.execute(
                """
                INSERT INTO quotations (user_id, name, company, email, phone, country, product, quantity, details, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Nouveau')
                """,
                (session["user_id"], name, company, email, phone, country, product, quantity, details),
            )
            db.commit()
        finally:
            db.close()

        flash("Votre demande de cotation B2B a été enregistrée. Notre équipe vous répond sous 2h.", "success")
        return redirect(url_for("quote"))

    return render_template("devis.html", selected_product=selected_product, user=user)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        validate_csrf()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        valid_user = secrets.compare_digest(username, ADMIN_USER)
        valid_pass = False
        if ADMIN_PASS_HASH:
            valid_pass = check_password_hash(ADMIN_PASS_HASH, password)
        elif ADMIN_PASS:
            valid_pass = secrets.compare_digest(password, ADMIN_PASS)

        if valid_user and valid_pass:
            session["is_admin"] = True
            session["_csrf_token"] = secrets.token_hex(24)
            return redirect(url_for("admin_dashboard"))

        flash("Identifiants administrateur incorrects.", "error")

    return render_template("admin.html", login_mode=True)


@app.route("/admin")
@admin_required
def admin_dashboard():
    db = _open_db()
    try:
        quotations = db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()
        products = db.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    finally:
        db.close()
    return render_template(
        "admin.html",
        login_mode=False,
        quotations=quotations,
        products=products,
    )


@app.route("/admin/products/add", methods=["POST"])
@admin_required
def admin_add_product():
    validate_csrf()
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Routage & switching").strip()
    description = request.form.get("description", "").strip()
    brand = request.form.get("brand", "Multi-marques").strip()
    image = request.form.get("image", "mikrotik-rb5009.jpg").strip()
    badge = request.form.get("badge", "stock_dakar").strip()
    if badge not in BADGE_CATALOG:
        badge = "stock_dakar"

    if name and description:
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
    else:
        flash("Nom et description du produit obligatoires.", "error")

    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/status", methods=["POST"])
@admin_required
def admin_update_quotation_status(quote_id: int):
    validate_csrf()
    status = request.form.get("status", "Nouveau").strip()
    db = _open_db()
    try:
        db.execute("UPDATE quotations SET status = ? WHERE id = ?", (status, quote_id))
        db.commit()
    finally:
        db.close()
    flash("Statut de la cotation mis à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    validate_csrf()
    session.clear()
    return redirect(url_for("index"))


@app.errorhandler(404)
def page_not_found(e):
    return render_template("404.html"), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)