import os
import csv
import io
import secrets
from datetime import date, datetime
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, Response)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "ganti-di-produksi")

db_url = os.environ.get("DATABASE_URL", "sqlite:///perpus.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
db = SQLAlchemy(app)


# ---------- Model (sesuai ERD) ----------
class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    nama = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False, default="viewer")  # admin / viewer


class Buku(db.Model):
    __tablename__ = "buku"
    id = db.Column(db.Integer, primary_key=True)
    judul = db.Column(db.String(200), nullable=False)
    penulis = db.Column(db.String(100), nullable=False)
    tahun = db.Column(db.Integer, nullable=False)
    stok = db.Column(db.Integer, nullable=False, default=1)


class Anggota(db.Model):
    __tablename__ = "anggota"
    id = db.Column(db.Integer, primary_key=True)
    nama = db.Column(db.String(100), nullable=False)
    nim = db.Column(db.String(30), unique=True, nullable=False)


class Peminjaman(db.Model):
    __tablename__ = "peminjaman"
    id = db.Column(db.Integer, primary_key=True)
    buku_id = db.Column(db.Integer, db.ForeignKey("buku.id"), nullable=False)
    anggota_id = db.Column(db.Integer, db.ForeignKey("anggota.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    tgl_pinjam = db.Column(db.Date, nullable=False, default=date.today)
    tgl_kembali = db.Column(db.Date, nullable=True)
    status = db.Column(db.String(10), nullable=False, default="dipinjam")  # dipinjam / kembali
    buku = db.relationship("Buku")
    anggota = db.relationship("Anggota")


def init_db():
    db.create_all()
    if not User.query.filter_by(username="admin").first():
        pw = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.session.add(User(nama="Administrator", username="admin",
                            password_hash=generate_password_hash(pw), role="admin"))
        db.session.add(User(nama="Anggota", username="anggota",
                            password_hash=generate_password_hash("anggota123"), role="viewer"))
        db.session.commit()


with app.app_context():
    init_db()


# ---------- Helper ----------
def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a, **kw):
        if session.get("role") != "admin":
            abort(403)
        return f(*a, **kw)
    return wrapper


@app.before_request
def cek_csrf():
    if request.method == "POST":
        token = session.get("csrf")
        if not token or token != request.form.get("csrf"):
            abort(400)


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf_token": session["csrf"], "role": session.get("role"),
            "nama_user": session.get("nama")}


# ---------- Autentikasi ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = User.query.filter_by(username=request.form["username"].strip()).first()
        if u and check_password_hash(u.password_hash, request.form["password"]):
            session.clear()
            session.update(user_id=u.id, nama=u.nama, role=u.role, csrf=secrets.token_hex(16))
            return redirect(url_for("dashboard"))
        flash("Username atau password salah.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- Dashboard ----------
@app.route("/")
@login_required
def dashboard():
    terbaru = Peminjaman.query.order_by(Peminjaman.id.desc()).limit(5).all()
    return render_template("dashboard.html",
                           jml_buku=Buku.query.count(),
                           jml_anggota=Anggota.query.count(),
                           dipinjam=Peminjaman.query.filter_by(status="dipinjam").count(),
                           total=Peminjaman.query.count(), terbaru=terbaru)


# ---------- Buku ----------
def baca_form_buku(b):
    try:
        b.tahun = int(request.form["tahun"])
        b.stok = int(request.form["stok"])
    except (ValueError, KeyError):
        return "Tahun dan stok harus berupa angka."
    b.judul = request.form.get("judul", "").strip()
    b.penulis = request.form.get("penulis", "").strip()
    if not b.judul or not b.penulis or b.stok < 0 or b.tahun < 1000:
        return "Lengkapi data dengan benar."
    return None


@app.route("/buku")
@login_required
def buku():
    q = request.args.get("q", "").strip()
    query = Buku.query
    if q:
        query = query.filter(Buku.judul.ilike(f"%{q}%") | Buku.penulis.ilike(f"%{q}%"))
    return render_template("buku.html", data=query.order_by(Buku.judul).all(), q=q)


@app.route("/buku/tambah", methods=["GET", "POST"])
@admin_required
def buku_tambah():
    b = Buku()
    if request.method == "POST":
        err = baca_form_buku(b)
        if err:
            flash(err, "error")
        else:
            db.session.add(b)
            db.session.commit()
            flash("Buku ditambahkan.", "ok")
            return redirect(url_for("buku"))
    return render_template("form_buku.html", b=b, judul="Tambah Buku")


@app.route("/buku/<int:id>/edit", methods=["GET", "POST"])
@admin_required
def buku_edit(id):
    b = db.get_or_404(Buku, id)
    if request.method == "POST":
        err = baca_form_buku(b)
        if err:
            flash(err, "error")
            db.session.rollback()
        else:
            db.session.commit()
            flash("Data buku diubah.", "ok")
            return redirect(url_for("buku"))
    return render_template("form_buku.html", b=b, judul="Ubah Buku")


@app.route("/buku/<int:id>/hapus", methods=["POST"])
@admin_required
def buku_hapus(id):
    b = db.get_or_404(Buku, id)
    if Peminjaman.query.filter_by(buku_id=id).first():
        flash("Buku tidak bisa dihapus karena punya riwayat peminjaman.", "error")
    else:
        db.session.delete(b)
        db.session.commit()
        flash("Buku dihapus.", "ok")
    return redirect(url_for("buku"))


# ---------- Anggota ----------
@app.route("/anggota")
@login_required
def anggota():
    return render_template("anggota.html", data=Anggota.query.order_by(Anggota.nama).all())


@app.route("/anggota/tambah", methods=["GET", "POST"])
@admin_required
def anggota_tambah():
    if request.method == "POST":
        nama, nim = request.form["nama"].strip(), request.form["nim"].strip()
        if not nama or not nim:
            flash("Nama dan NIM wajib diisi.", "error")
        elif Anggota.query.filter_by(nim=nim).first():
            flash("NIM sudah terdaftar.", "error")
        else:
            db.session.add(Anggota(nama=nama, nim=nim))
            db.session.commit()
            flash("Anggota ditambahkan.", "ok")
            return redirect(url_for("anggota"))
    return render_template("form_anggota.html", judul="Tambah Anggota", a=None)


@app.route("/anggota/<int:id>/edit", methods=["GET", "POST"])
@admin_required
def anggota_edit(id):
    a = db.get_or_404(Anggota, id)
    if request.method == "POST":
        nama, nim = request.form["nama"].strip(), request.form["nim"].strip()
        dup = Anggota.query.filter(Anggota.nim == nim, Anggota.id != id).first()
        if not nama or not nim:
            flash("Nama dan NIM wajib diisi.", "error")
        elif dup:
            flash("NIM sudah dipakai anggota lain.", "error")
        else:
            a.nama, a.nim = nama, nim
            db.session.commit()
            flash("Data anggota diubah.", "ok")
            return redirect(url_for("anggota"))
    return render_template("form_anggota.html", judul="Ubah Anggota", a=a)


@app.route("/anggota/<int:id>/hapus", methods=["POST"])
@admin_required
def anggota_hapus(id):
    a = db.get_or_404(Anggota, id)
    if Peminjaman.query.filter_by(anggota_id=id).first():
        flash("Anggota tidak bisa dihapus karena punya riwayat peminjaman.", "error")
    else:
        db.session.delete(a)
        db.session.commit()
        flash("Anggota dihapus.", "ok")
    return redirect(url_for("anggota"))


# ---------- Peminjaman ----------
@app.route("/peminjaman")
@login_required
def peminjaman():
    status = request.args.get("status", "")
    q = Peminjaman.query
    if status in ("dipinjam", "kembali"):
        q = q.filter_by(status=status)
    return render_template("peminjaman.html", data=q.order_by(Peminjaman.id.desc()).all(), status=status)


@app.route("/peminjaman/tambah", methods=["GET", "POST"])
@admin_required
def peminjaman_tambah():
    if request.method == "POST":
        b = db.session.get(Buku, int(request.form.get("buku_id") or 0))
        a = db.session.get(Anggota, int(request.form.get("anggota_id") or 0))
        if not b or not a:
            flash("Pilih buku dan anggota.", "error")
        elif b.stok < 1:
            flash("Stok buku habis.", "error")
        else:
            b.stok -= 1
            db.session.add(Peminjaman(buku_id=b.id, anggota_id=a.id, user_id=session["user_id"]))
            db.session.commit()
            flash("Peminjaman dicatat.", "ok")
            return redirect(url_for("peminjaman"))
    return render_template("form_peminjaman.html",
                           bukus=Buku.query.filter(Buku.stok > 0).order_by(Buku.judul).all(),
                           anggota=Anggota.query.order_by(Anggota.nama).all())


@app.route("/peminjaman/<int:id>/kembali", methods=["POST"])
@admin_required
def peminjaman_kembali(id):
    p = db.get_or_404(Peminjaman, id)
    if p.status == "dipinjam":
        p.status = "kembali"
        p.tgl_kembali = date.today()
        p.buku.stok += 1
        db.session.commit()
        flash("Buku dikembalikan.", "ok")
    return redirect(url_for("peminjaman"))


@app.route("/peminjaman/export")
@login_required
def peminjaman_export():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Tanggal Pinjam", "Buku", "Peminjam", "Status", "Tanggal Kembali"])
    for p in Peminjaman.query.order_by(Peminjaman.id).all():
        w.writerow([p.tgl_pinjam, p.buku.judul, p.anggota.nama, p.status, p.tgl_kembali or ""])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=peminjaman.csv"})


@app.route("/health")
def health():
    return {"status": "ok"}


@app.errorhandler(403)
def forbidden(e):
    return render_template("pesan.html", kode=403, teks="Kamu tidak punya akses ke halaman ini."), 403


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
