import csv
import hmac
import io
import os
import secrets
import uuid
from functools import wraps
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    Response,
    session,
    abort,
    g,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from database import init_db, get_db

app = Flask(__name__)

# Clé secrète : utilise SECRET_KEY en production, sinon génère une clé aléatoire au démarrage
env_secret = os.environ.get("SECRET_KEY", "").strip()
app.config["SECRET_KEY"] = env_secret if env_secret else secrets.token_hex(32)
if not env_secret:
    app.logger.warning(
        "SECRET_KEY non définie dans l'environnement : une clé aléatoire temporaire a été générée."
    )

# Authentification admin : privilégie ADMIN_USER + ADMIN_PASS_HASH (ou ADMIN_PASS)
app.config["ADMIN_USER"] = os.environ.get("ADMIN_USER", "admin").strip() or "admin"
env_pass_hash = os.environ.get("ADMIN_PASS_HASH", "").strip()
env_plain_pass = os.environ.get("ADMIN_PASS", "").strip()

if env_pass_hash:
    app.config["ADMIN_PASS_HASH"] = env_pass_hash
elif env_plain_pass:
    app.config["ADMIN_PASS_HASH"] = generate_password_hash(env_plain_pass)
else:
    app.config["ADMIN_PASS_HASH"] = generate_password_hash("watex2026")
    app.logger.warning(
        "Aucun mot de passe admin configuré via ADMIN_PASS_HASH ou ADMIN_PASS. Définissez ces variables avant toute mise en ligne."
    )

app.config["DATABASE"] = os.path.join(app.instance_path, "watex.sqlite")
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "static", "img")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 Mo max par upload

ALLOWED_STATUSES = ("Nouveau", "En cours", "Devis envoyé", "Clôturé")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(app.instance_path, exist_ok=True)
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
init_db(app.config["DATABASE"])


def ensure_admin_columns(db_path):
    db = get_db(db_path)
    try:
        cols = [row["name"] for row in db.execute("PRAGMA table_info(quotations)").fetchall()]
        if "admin_note" not in cols:
            db.execute("ALTER TABLE quotations ADD COLUMN admin_note TEXT DEFAULT ''")
            db.commit()
    finally:
        db.close()


ensure_admin_columns(app.config["DATABASE"])


def connect_db():
    if "db" not in g:
        g.db = get_db(app.config["DATABASE"])
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf():
    sent_token = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
    expected_token = session.get("_csrf_token", "")
    if not sent_token or not expected_token or not hmac.compare_digest(sent_token, expected_token):
        abort(400, description="Jeton CSRF invalide ou manquant.")


app.jinja_env.globals["csrf_token"] = get_csrf_token


def is_valid_image_bytes(header_bytes):
    """Vérifie la signature réelle d'une image JPEG, PNG ou WebP."""
    if len(header_bytes) < 12:
        return False
    # JPEG : FF D8 FF
    if header_bytes.startswith(b"\xff\xd8\xff"):
        return True
    # PNG : 89 50 4E 47 0D 0A 1A 0A
    if header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    # WebP : RIFF....WEBP
    if header_bytes.startswith(b"RIFF") and header_bytes[8:12] == b"WEBP":
        return True
    return False


def save_uploaded_product_image(file_storage, default_image="mikrotik-rb5009.jpg"):
    """Valide l'extension et le contenu binaire d'une image, puis l'enregistre en sécurité."""
    if not file_storage or not file_storage.filename:
        return default_image, None

    cleaned_name = secure_filename(file_storage.filename)
    if "." not in cleaned_name:
        return None, "Nom de fichier invalide."

    ext = cleaned_name.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return None, "Format d'image non autorisé (JPG, JPEG, PNG ou WEBP uniquement)."

    header = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    if not is_valid_image_bytes(header):
        return None, "Le contenu du fichier ne correspond pas à une image valide."

    safe_ext = "jpg" if ext == "jpeg" else ext
    final_filename = f"watex-{uuid.uuid4().hex[:12]}.{safe_ext}"
    destination = os.path.join(app.config["UPLOAD_FOLDER"], final_filename)
    file_storage.save(destination)
    return final_filename, None


def requires_admin(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth = request.authorization
        if (
            not auth
            or not auth.username
            or not auth.password
            or not hmac.compare_digest(auth.username, app.config["ADMIN_USER"])
            or not check_password_hash(app.config["ADMIN_PASS_HASH"], auth.password)
        ):
            return Response(
                "Accès réservé à l'administration WATEX.",
                401,
                {"WWW-Authenticate": 'Basic realm="WATEX Admin"'},
            )
        return f(*args, **kwargs)

    return decorated


@app.route("/")
def index():
    db = connect_db()
    products = db.execute("SELECT * FROM products ORDER BY id LIMIT 6").fetchall()
    return render_template("index.html", products=products)


@app.route("/catalogue")
def catalogue():
    db = connect_db()
    category = request.args.get("categorie", "").strip()
    if category:
        products = db.execute(
            "SELECT * FROM products WHERE category = ? ORDER BY name", (category,)
        ).fetchall()
    else:
        products = db.execute("SELECT * FROM products ORDER BY name").fetchall()
    categories = db.execute("SELECT DISTINCT category FROM products ORDER BY category").fetchall()
    return render_template(
        "catalogue.html", products=products, categories=categories, selected=category
    )


@app.route("/demander-un-devis", methods=["GET", "POST"])
def quote():
    db = connect_db()
    products = db.execute("SELECT * FROM products ORDER BY name").fetchall()
    selected_product = request.args.get("produit", "").strip()
    if request.method == "POST":
        verify_csrf()
        name = request.form.get("name", "").strip()
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        country = request.form.get("country", "").strip()
        product = request.form.get("product", "").strip()
        quantity = request.form.get("quantity", "").strip()
        details = request.form.get("details", "").strip()
        if not name or not email or not product:
            flash(
                "Merci de renseigner au minimum votre nom, votre e-mail et le matériel recherché.",
                "error",
            )
            return render_template("devis.html", products=products, selected_product=product)
        db.execute(
            """INSERT INTO quotations
            (name, company, email, phone, country, product, quantity, details)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (name, company, email, phone, country, product, quantity, details),
        )
        db.commit()
        flash(
            "Votre demande a bien été enregistrée. L'équipe WATEX vous recontactera sous 24h.",
            "success",
        )
        return redirect(url_for("quote"))
    return render_template("devis.html", products=products, selected_product=selected_product)


@app.route("/admin", methods=["GET", "POST"])
@requires_admin
def admin():
    db = connect_db()
    if request.method == "POST":
        verify_csrf()
        action = request.form.get("action", "update_quote")

        if action == "update_quote":
            qid = request.form.get("qid")
            status = request.form.get("status", "Nouveau").strip()
            admin_note = request.form.get("admin_note", "").strip()
            if qid and status in ALLOWED_STATUSES:
                db.execute(
                    "UPDATE quotations SET status = ?, admin_note = ? WHERE id = ?",
                    (status, admin_note, qid),
                )
                db.commit()
                flash(f"Cotation #{qid} mise à jour ({status}).", "success")

        elif action == "delete_quote":
            qid = request.form.get("qid")
            if qid:
                db.execute("DELETE FROM quotations WHERE id = ?", (qid,))
                db.commit()
                flash(f"Cotation #{qid} supprimée.", "success")

        elif action == "add_product":
            name = request.form.get("name", "").strip()
            brand = request.form.get("brand", "").strip()
            category = request.form.get("category", "").strip()
            description = request.form.get("description", "").strip()

            image_filename, err = save_uploaded_product_image(
                request.files.get("image_file"), default_image="mikrotik-rb5009.jpg"
            )
            if err:
                flash(err, "error")
                return redirect(url_for("admin"))

            if name and brand and category:
                db.execute(
                    "INSERT INTO products (name, brand, category, description, image) VALUES (?, ?, ?, ?, ?)",
                    (name, brand, category, description, image_filename),
                )
                db.commit()
                flash(f"Équipement « {name} » ajouté au catalogue.", "success")
            else:
                flash("Renseignez au minimum le nom, la marque et la catégorie.", "error")

        elif action == "edit_product":
            pid = request.form.get("pid")
            name = request.form.get("name", "").strip()
            brand = request.form.get("brand", "").strip()
            category = request.form.get("category", "").strip()
            description = request.form.get("description", "").strip()
            current_image = request.form.get("current_image", "mikrotik-rb5009.jpg").strip()
            safe_current_image = os.path.basename(current_image) or "mikrotik-rb5009.jpg"

            image_filename, err = save_uploaded_product_image(
                request.files.get("image_file"), default_image=safe_current_image
            )
            if err:
                flash(err, "error")
                return redirect(url_for("admin"))

            if pid and name and brand and category:
                db.execute(
                    """UPDATE products
                       SET name = ?, brand = ?, category = ?, description = ?, image = ?
                       WHERE id = ?""",
                    (name, brand, category, description, image_filename, pid),
                )
                db.commit()
                flash(f"Équipement « {name} » mis à jour.", "success")

        elif action == "delete_product":
            pid = request.form.get("pid")
            if pid:
                db.execute("DELETE FROM products WHERE id = ?", (pid,))
                db.commit()
                flash("Équipement supprimé du catalogue.", "success")

        return redirect(url_for("admin"))

    status_filter = request.args.get("statut", "").strip()
    if status_filter in ALLOWED_STATUSES:
        quotations = db.execute(
            "SELECT * FROM quotations WHERE status = ? ORDER BY created_at DESC", (status_filter,)
        ).fetchall()
    else:
        quotations = db.execute("SELECT * FROM quotations ORDER BY created_at DESC").fetchall()

    products = db.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    stats = {
        "total": db.execute("SELECT COUNT(*) FROM quotations").fetchone()[0],
        "nouveau": db.execute(
            "SELECT COUNT(*) FROM quotations WHERE status = 'Nouveau' OR status IS NULL"
        ).fetchone()[0],
        "en_cours": db.execute(
            "SELECT COUNT(*) FROM quotations WHERE status = 'En cours'"
        ).fetchone()[0],
        "envoye": db.execute(
            "SELECT COUNT(*) FROM quotations WHERE status = 'Devis envoyé'"
        ).fetchone()[0],
        "cloture": db.execute(
            "SELECT COUNT(*) FROM quotations WHERE status = 'Clôturé'"
        ).fetchone()[0],
    }
    return render_template(
        "admin.html",
        quotations=quotations,
        products=products,
        stats=stats,
        status_filter=status_filter,
    )


@app.route("/admin/export-csv")
@requires_admin
def export_quotations_csv():
    db = connect_db()
    rows = db.execute("SELECT * FROM quotations ORDER BY created_at DESC").fetchall()
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "ID",
            "Date",
            "Nom",
            "Entreprise",
            "Email",
            "Telephone",
            "Pays",
            "Produit",
            "Quantite",
            "Details",
            "Statut",
            "Note_Admin",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["created_at"],
                r["name"],
                r["company"],
                r["email"],
                r["phone"],
                r["country"],
                r["product"],
                r["quantity"],
                r["details"],
                r["status"] or "Nouveau",
                r["admin_note"] or "",
            ]
        )
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=watex_cotations.csv"},
    )


@app.route("/a-propos")
def about():
    return render_template("about.html")


@app.errorhandler(400)
def bad_request(error):
    return render_template("404.html", message=getattr(error, "description", "Requête invalide.")), 400


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug_mode)