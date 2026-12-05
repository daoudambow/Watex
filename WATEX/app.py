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
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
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

STATUSES = ["Nouveau", "En cours", "Envoyé", "Archivé"]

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


def generate_verification_token(email: str) -> str:
    serializer = URLSafeTimedSerializer(app.secret_key)
    return serializer.dumps(email, salt="watex-email-verify")


def confirm_verification_token(token: str, max_age: int = 1800) -> str | None:
    serializer = URLSafeTimedSerializer(app.secret_key)
    try:
        return serializer.loads(token, salt="watex-email-verify", max_age=max_age)
    except (SignatureExpired, BadSignature):
        return None


def send_verification_email(to_email: str, full_name: str, verify_url: str) -> bool:
    host = os.getenv("MAIL_SERVER", "").strip()
    port = int(os.getenv("MAIL_PORT", "587"))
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
            server.starttls()
            server.ehlo()
            server.login(user, password)
            server.send_message(msg)
        return True
    except Exception as exc:
        app.logger.exception("Échec envoi e-mail de vérification à %s : %s", to_email, exc)
        return False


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
        "statuses": STATUSES,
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
                "Vérifiez votre adresse ou réessayez depuis la page de connexion.",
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
        session["_csrf_token"] = secrets.token_hex(24)
    finally:
        db.close()

    flash(f"Adresse e-mail confirmée ! Bienvenue sur WATEX, {user['full_name']}.", "success")
    return redirect(url_for("quote"))


@app.route("/resend-verification", methods=["GET", "POST"])
def resend_verification():
    if request.method == "POST":
        validate_csrf()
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
        validate_csrf()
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
    status_filter = request.args.get("status", "").strip()
    db = _open_db()
    try:
        all_quotations = db.execute("SELECT * FROM quotations ORDER BY id DESC").fetchall()
        products = db.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    finally:
        db.close()

    if status_filter and status_filter in STATUSES:
        quotations = [
            q for q in all_quotations if (q["status"] or "").strip() == status_filter
        ]
    else:
        status_filter = ""
        quotations = all_quotations

    stats = {
        "total": len(all_quotations),
        "nouveau": sum(1 for q in all_quotations if (q["status"] or "").strip() == "Nouveau"),
        "en_cours": sum(1 for q in all_quotations if (q["status"] or "").strip() == "En cours"),
        "envoye": sum(
            1 for q in all_quotations if (q["status"] or "").strip() in ("Envoyé", "Envoyée")
        ),
    }

    return render_template(
        "admin.html",
        login_mode=False,
        quotations=quotations,
        products=products,
        stats=stats,
        status_filter=status_filter,
        statuses=STATUSES,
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


@app.route("/admin/products/<int:product_id>/edit", methods=["POST"])
@admin_required
def admin_edit_product(product_id: int):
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
    else:
        flash("Nom et description du produit obligatoires.", "error")

    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_delete_product(product_id: int):
    validate_csrf()
    db = _open_db()
    try:
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
    finally:
        db.close()
    flash("Équipement supprimé du catalogue.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/status", methods=["POST"])
@admin_required
def admin_update_quotation_status(quote_id: int):
    validate_csrf()
    status = request.form.get("status", "Nouveau").strip()
    admin_note = request.form.get("admin_note", "").strip()
    db = _open_db()
    try:
        if "admin_note" in request.form:
            db.execute(
                "UPDATE quotations SET status = ?, admin_note = ? WHERE id = ?",
                (status, admin_note, quote_id),
            )
        else:
            db.execute("UPDATE quotations SET status = ? WHERE id = ?", (status, quote_id))
        db.commit()
    finally:
        db.close()
    flash("Cotation mise à jour.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/quotations/<int:quote_id>/delete", methods=["POST"])
@admin_required
def admin_delete_quotation(quote_id: int):
    validate_csrf()
    db = _open_db()
    try:
        db.execute("DELETE FROM quotations WHERE id = ?", (quote_id,))
        db.commit()
    finally:
        db.close()
    flash("Demande de cotation supprimée.", "success")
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