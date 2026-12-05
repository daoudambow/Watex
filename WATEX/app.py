import csv, io, os, secrets, uuid
from functools import wraps
from pathlib import Path
from dotenv import load_dotenv
from flask import Flask, abort, flash, make_response, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename
from database import get_db, init_db

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / '.env')
DB_PATH = BASE / 'instance' / 'watex.sqlite'
UPLOAD_DIR = BASE / 'static' / 'img' / 'products'
ALLOWED = {'jpg', 'jpeg', 'png', 'webp'}
STATUSES = ['Nouveau', 'En cours', 'Devis envoyé', 'Clôturé']
BADGES = {
 'stock_dakar': {'label': 'En Stock Dakar (Livraison 24h)', 'css': 'badge-dakar'},
 'express_europe': {'label': 'Commande Express Europe (5 à 7j)', 'css': 'badge-europe'},
 'grade_a': {'label': 'Reconditionné Certifié Grade A', 'css': 'badge-grade-a'}
}
app = Flask(__name__)
app.config.update(SECRET_KEY=os.getenv('SECRET_KEY', 'dev-only-change-this-secret-key'),
                  DATABASE=os.getenv('DATABASE_PATH', str(DB_PATH)), MAX_CONTENT_LENGTH=6*1024*1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=bool(os.getenv('RENDER')))
ADMIN_USER = os.getenv('ADMIN_USER', 'admin')
ADMIN_PASS = os.getenv('ADMIN_PASS', '')
ADMIN_PASS_HASH = os.getenv('ADMIN_PASS_HASH', '')
WHATSAPP_NUMBER = os.getenv('WHATSAPP_NUMBER', '221771434837')

def db_open(): return get_db(app.config['DATABASE'])
def csrf_token():
    if '_csrf_token' not in session: session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']
def validate_csrf():
    token, saved = request.form.get('csrf_token', ''), session.get('_csrf_token', '')
    if not token or not saved or not secrets.compare_digest(token, saved): abort(403, description='Jeton CSRF invalide ou expiré.')
@app.context_processor
def globals_template(): return {'csrf_token': csrf_token, 'badge_catalog': BADGES, 'whatsapp_number': WHATSAPP_NUMBER}
def admin_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        if not session.get('is_admin'): return redirect(url_for('admin_login'))
        return fn(*a, **kw)
    return wrapped
def save_image(upload):
    if not upload or not upload.filename: return None
    safe = secure_filename(upload.filename)
    if '.' not in safe or safe.rsplit('.',1)[1].lower() not in ALLOWED: raise ValueError('Image refusée : JPG, JPEG, PNG ou WEBP uniquement.')
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ext = safe.rsplit('.',1)[1].lower(); name = f'{uuid.uuid4().hex}.{ext}'
    target = UPLOAD_DIR / name
    upload.save(target)
    if target.stat().st_size > 5*1024*1024:
        target.unlink(missing_ok=True); raise ValueError('Image trop volumineuse : 5 Mo maximum.')
    return 'products/' + name
def delete_image(name):
    if not name or not name.startswith('products/'): return
    target = (BASE / 'static' / 'img' / name).resolve()
    if UPLOAD_DIR.resolve() in target.parents and target.is_file(): target.unlink(missing_ok=True)

init_db(app.config['DATABASE'])

@app.route('/')
def index():
    db=db_open()
    try: products=db.execute('SELECT * FROM products ORDER BY id DESC LIMIT 6').fetchall()
    finally: db.close()
    return render_template('index.html', products=products)

@app.route('/catalogue')
def catalogue():
    category=request.args.get('category','').strip(); brand=request.args.get('brand','').strip(); badge=request.args.get('badge','').strip()
    sql='SELECT * FROM products WHERE 1=1'; params=[]
    if category: sql+=' AND category=?'; params.append(category)
    if brand: sql+=' AND brand=?'; params.append(brand)
    if badge in BADGES: sql+=' AND badge=?'; params.append(badge)
    sql+=' ORDER BY id DESC'; db=db_open()
    try: products=db.execute(sql,params).fetchall()
    finally: db.close()
    return render_template('catalogue.html',products=products,selected_category=category,selected_brand=brand,selected_badge=badge)

@app.route('/a-propos')
@app.route('/about')
def about(): return render_template('about.html')

@app.route('/demander-un-devis',methods=['GET','POST'])
@app.route('/devis',methods=['GET','POST'])
@app.route('/quote',methods=['GET','POST'],endpoint='quote')
def devis():
    selected=request.args.get('produit','').strip()
    if request.method=='POST':
        validate_csrf()
        values=[request.form.get(k,'').strip() for k in ['name','company','email','phone','country','product','quantity','details']]
        name,company,email,phone,country,product,quantity,details=values
        if not name or not email or not product:
            flash('Le nom, l’email et le matériel sont obligatoires.','error')
            return render_template('devis.html',selected_product=product),400
        db=db_open()
        try:
            db.execute("INSERT INTO quotations(name,company,email,phone,country,product,quantity,details,status) VALUES(?,?,?,?,?,?,?,?,'Nouveau')",values); db.commit()
        finally: db.close()
        flash('Votre demande de cotation a été enregistrée.','success'); return redirect(url_for('quote'))
    return render_template('devis.html',selected_product=selected)

@app.route('/admin/login',methods=['GET','POST'])
def admin_login():
    if session.get('is_admin'): return redirect(url_for('admin_dashboard'))
    if request.method=='POST':
        validate_csrf(); user=request.form.get('username','').strip(); password=request.form.get('password','')
        user_ok=secrets.compare_digest(user,ADMIN_USER)
        pass_ok=check_password_hash(ADMIN_PASS_HASH,password) if ADMIN_PASS_HASH else bool(ADMIN_PASS) and secrets.compare_digest(password,ADMIN_PASS)
        if user_ok and pass_ok:
            session.clear(); session['is_admin']=True; session['_csrf_token']=secrets.token_hex(32)
            return redirect(url_for('admin_dashboard'))
        flash('Identifiants incorrects. Vérifie ton fichier .env.','error')
    return render_template('admin.html',login_mode=True)

@app.route('/admin')
@admin_required
def admin_dashboard():
    filt=request.args.get('statut','').strip(); db=db_open()
    try:
        products=db.execute('SELECT * FROM products ORDER BY id DESC').fetchall()
        stats={k:db.execute(q).fetchone()[0] for k,q in {
          'total':'SELECT COUNT(*) FROM quotations', 'nouveau':"SELECT COUNT(*) FROM quotations WHERE status='Nouveau'",
          'en_cours':"SELECT COUNT(*) FROM quotations WHERE status='En cours'", 'envoye':"SELECT COUNT(*) FROM quotations WHERE status='Devis envoyé'"}.items()}
        if filt in STATUSES: quotations=db.execute('SELECT * FROM quotations WHERE status=? ORDER BY id DESC',(filt,)).fetchall()
        else: filt=''; quotations=db.execute('SELECT * FROM quotations ORDER BY id DESC').fetchall()
    finally: db.close()
    return render_template('admin.html',login_mode=False,products=products,quotations=quotations,stats=stats,status_filter=filt,statuses=STATUSES)

@app.route('/admin/products/add',methods=['POST'])
@admin_required
def admin_add_product():
    validate_csrf(); name=request.form.get('name','').strip(); category=request.form.get('category','').strip(); desc=request.form.get('description','').strip(); brand=request.form.get('brand','Multi-marques').strip(); badge=request.form.get('badge','stock_dakar')
    try: image=save_image(request.files.get('image_file'))
    except ValueError as e: flash(str(e),'error'); return redirect(url_for('admin_dashboard'))
    if not name or not category or not desc:
        delete_image(image); flash('Nom, catégorie et description obligatoires.','error'); return redirect(url_for('admin_dashboard'))
    if badge not in BADGES: badge='stock_dakar'
    db=db_open()
    try: db.execute('INSERT INTO products(name,category,description,brand,image,badge) VALUES(?,?,?,?,?,?)',(name,category,desc,brand,image or 'mikrotik-rb5009.jpg',badge)); db.commit()
    finally: db.close()
    flash('Produit ajouté.','success'); return redirect(url_for('admin_dashboard'))

@app.route('/admin/products/<int:pid>/edit',methods=['POST'])
@admin_required
def admin_edit_product(pid):
    validate_csrf(); name=request.form.get('name','').strip(); category=request.form.get('category','').strip(); desc=request.form.get('description','').strip(); brand=request.form.get('brand','Multi-marques').strip(); badge=request.form.get('badge','stock_dakar')
    if not name or not category or not desc: flash('Champs obligatoires manquants.','error'); return redirect(url_for('admin_dashboard'))
    if badge not in BADGES: badge='stock_dakar'
    db=db_open()
    try:
        old=db.execute('SELECT image FROM products WHERE id=?',(pid,)).fetchone()
        if old is None: abort(404)
        new_image=save_image(request.files.get('image_file')); image=new_image or old['image']
        db.execute('UPDATE products SET name=?,category=?,description=?,brand=?,image=?,badge=? WHERE id=?',(name,category,desc,brand,image,badge,pid)); db.commit()
    except ValueError as e: flash(str(e),'error'); return redirect(url_for('admin_dashboard'))
    finally: db.close()
    if new_image: delete_image(old['image'])
    flash('Produit modifié.','success'); return redirect(url_for('admin_dashboard'))

@app.route('/admin/products/<int:pid>/delete',methods=['POST'])
@admin_required
def admin_delete_product(pid):
    validate_csrf(); db=db_open()
    try:
        row=db.execute('SELECT image FROM products WHERE id=?',(pid,)).fetchone()
        if row is None: abort(404)
        db.execute('DELETE FROM products WHERE id=?',(pid,)); db.commit()
    finally: db.close()
    delete_image(row['image']); flash('Produit supprimé.','success'); return redirect(url_for('admin_dashboard'))

@app.route('/admin/quotations/<int:qid>/status',methods=['POST'])
@admin_required
def admin_update_quotation_status(qid):
    validate_csrf(); status=request.form.get('status','')
    if status not in STATUSES: abort(400)
    db=db_open()
    try: db.execute('UPDATE quotations SET status=? WHERE id=?',(status,qid)); db.commit()
    finally: db.close()
    flash('Statut mis à jour.','success'); return redirect(url_for('admin_dashboard'))

@app.route('/admin/quotations/<int:qid>/delete',methods=['POST'])
@admin_required
def admin_delete_quotation(qid):
    validate_csrf(); db=db_open()
    try: db.execute('DELETE FROM quotations WHERE id=?',(qid,)); db.commit()
    finally: db.close()
    flash('Demande supprimée.','success'); return redirect(url_for('admin_dashboard'))

@app.route('/admin/export.csv')
@admin_required
def export_quotations_csv():
    db=db_open()
    try:
        rows=db.execute('SELECT * FROM quotations ORDER BY id DESC').fetchall(); out=io.StringIO(); w=csv.writer(out,delimiter=';')
        w.writerow(['ID','Date','Nom','Entreprise','Email','Téléphone','Pays','Produit','Quantité','Détails','Statut','Note interne'])
        for r in rows: w.writerow([r[k] for k in ['id','created_at','name','company','email','phone','country','product','quantity','details','status','admin_note']])
    finally: db.close()
    response=make_response('\ufeff'+out.getvalue()); response.headers['Content-Type']='text/csv; charset=utf-8'; response.headers['Content-Disposition']='attachment; filename=watex_cotations.csv'; return response

@app.route('/admin/logout',methods=['POST'])
@admin_required
def admin_logout(): validate_csrf(); session.clear(); return redirect(url_for('index'))

@app.errorhandler(404)
def not_found(e): return render_template('404.html'),404
@app.errorhandler(413)
def too_large(e): flash('Fichier trop volumineux. Maximum 5 Mo.','error'); return redirect(url_for('admin_dashboard'))

if __name__=='__main__': app.run(host='127.0.0.1',port=int(os.getenv('PORT',5000)),debug=False)
