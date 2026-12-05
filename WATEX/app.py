import os
import secrets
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
from werkzeug.security import check_password_hash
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


@app.context_processor
def inject_globals():
    return {
        "csrf_token": get_csrf_token,
        "badge_catalog": BADGE_CATALOG,
        "whatsapp_number": WHATSAPP_NUMBER,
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


@app.route("/demander-un-devis", methods=["GET", "POST"])
@app.route("/devis", methods=["GET", "POST"])
@app.route("/quote", methods=["GET", "POST"], endpoint="quote")
def devis():
    selected_product = request.args.get("produit", "").strip()
    if request.method == "POST":
        validate_csrf()
        name = request.form.get("name", "").strip()
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        country = request.form.get("country", "Sénégal").strip()
        product = request.form.get("product", "").strip()
        quantity = request.form.get("quantity", "1").strip()
        details = request.form.get("details", "").strip()

        if not name or not email or not product:
            flash("Veuillez renseigner votre nom, votre email et le matériel souhaité (*).", "error")
            return render_template("devis.html", selected_product=product)

        db = _open_db()
        try:
            db.execute(
                """
                INSERT INTO quotations (name, company, email, phone, country, product, quantity, details, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Nouveau')
                """,
                (name, company, email, phone, country, product, quantity, details),
            )
            db.commit()
        finally:
            db.close()

        flash("Votre demande de cotation B2B a été enregistrée. Notre équipe vous répond sous 2h.", "success")
        return redirect(url_for("quote"))

    return render_template("devis.html", selected_product=selected_product)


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