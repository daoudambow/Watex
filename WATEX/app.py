import os
import csv
import io
import secrets
import sqlite3
from functools import wraps
from pathlib import Path
from datetime import datetime
from flask import (
    Flask, render_template, request, redirect, url_for, session, flash,
    abort, send_file, current_app
)
from werkzeug.security import check_password_hash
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
        CREATE TABLE IF NOT EXISTS quotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        # Exemple initial uniquement si le catalogue est vide.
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
    }


@app.before_request
def protect_post_requests():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        saved = session.get("_csrf_token", "")
        if not sent or not saved or not secrets.compare_digest(sent, saved):
            abort(400, description="Jeton de sécurité invalide. Rechargez la page et réessayez.")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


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
def about():
    return render_template("about.html")


@app.route("/devis", methods=["GET", "POST"])
def devis():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        company = request.form.get("company", "").strip()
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
                INSERT INTO quotations (name, email, phone, company, product, quantity, message)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (name, email, phone, company, product, quantity, message))
        flash("Votre demande de devis a bien été envoyée.", "success")
        return redirect(url_for("devis"))
    with get_db() as db:
        products = db.execute(
            "SELECT id, name FROM products WHERE active = 1 ORDER BY name"
        ).fetchall()
    return render_template("devis.html", products=products)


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
