import os
import re
import csv
import io
import secrets
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, Response, send_from_directory)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, desc, inspect, text
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "ganti-di-produksi")
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # batas unggahan 3 MB

# Aturan peminjaman (bisa diubah lewat environment variable)
LAMA_PINJAM = int(os.environ.get("LAMA_PINJAM", 7))          # hari
DENDA_PER_HARI = int(os.environ.get("DENDA_PER_HARI", 1000))  # rupiah
NOTIF_HARI = int(os.environ.get("NOTIF_HARI", 2))             # pengingat H-2
MAKS_PINJAM = int(os.environ.get("MAKS_PINJAM", 3))           # maksimal pinjaman aktif per anggota

# Folder sampul buku yang diunggah admin
SAMPUL_DIR = os.path.join(app.instance_path, "sampul")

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
    role = db.Column(db.String(10), nullable=False, default="anggota")  # admin / anggota (viewer = akun lama)
    anggota_id = db.Column(db.Integer, db.ForeignKey("anggota.id"), nullable=True)  # akun milik anggota mana
    aktif = db.Column(db.Integer, nullable=False, default=1)  # 0 = menunggu persetujuan admin, 1 = aktif
    anggota = db.relationship("Anggota")


class Buku(db.Model):
    __tablename__ = "buku"
    id = db.Column(db.Integer, primary_key=True)
    judul = db.Column(db.String(200), nullable=False)
    penulis = db.Column(db.String(100), nullable=False)
    tahun = db.Column(db.Integer, nullable=False)
    stok = db.Column(db.Integer, nullable=False, default=1)
    kategori = db.Column(db.String(50), nullable=True)
    deskripsi = db.Column(db.Text, nullable=True)
    sampul = db.Column(db.String(100), nullable=True)  # nama file sampul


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
    # diajukan -> dipinjam -> kembali (atau ditolak)
    status = db.Column(db.String(10), nullable=False, default="dipinjam")
    tgl_jatuh_tempo = db.Column(db.Date, nullable=True)
    denda = db.Column(db.Integer, nullable=True, default=0)  # denda yang dicatat saat dikembalikan
    buku = db.relationship("Buku")
    anggota = db.relationship("Anggota")

    @property
    def jatuh_tempo(self):
        # data lama tanpa jatuh tempo memakai lama pinjam bawaan
        return self.tgl_jatuh_tempo or (self.tgl_pinjam + timedelta(days=LAMA_PINJAM))

    @property
    def sisa_hari(self):
        return (self.jatuh_tempo - date.today()).days

    @property
    def hari_terlambat(self):
        akhir = self.tgl_kembali if (self.status == "kembali" and self.tgl_kembali) else date.today()
        return max((akhir - self.jatuh_tempo).days, 0)

    @property
    def denda_total(self):
        if self.status == "kembali":
            return self.denda or 0
        if self.status != "dipinjam":
            return 0
        return self.hari_terlambat * DENDA_PER_HARI


def migrasi():
    """Menambah kolom baru pada database lama (db.create_all tidak mengubah tabel yang sudah ada)."""
    kolom_baru = {
        "buku": {"kategori": "VARCHAR(50)", "deskripsi": "TEXT", "sampul": "VARCHAR(100)"},
        "peminjaman": {"tgl_jatuh_tempo": "DATE", "denda": "INTEGER DEFAULT 0"},
        "users": {"anggota_id": "INTEGER REFERENCES anggota(id)", "aktif": "INTEGER DEFAULT 1"},
    }
    insp = inspect(db.engine)
    for tabel, kolom in kolom_baru.items():
        ada = {c["name"] for c in insp.get_columns(tabel)}
        for nama, tipe in kolom.items():
            if nama not in ada:
                db.session.execute(text(f"ALTER TABLE {tabel} ADD COLUMN {nama} {tipe}"))
    db.session.commit()


def init_db():
    db.create_all()
    migrasi()
    if not User.query.filter_by(username="admin").first():
        pw = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.session.add(User(nama="Administrator", username="admin",
                            password_hash=generate_password_hash(pw), role="admin"))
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


def anggota_required(f):
    """Hanya untuk akun anggota yang sudah terhubung ke data anggota."""
    @wraps(f)
    @login_required
    def wrapper(*a, **kw):
        if session.get("role") == "admin" or not session.get("anggota_id"):
            abort(403)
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


def daftar_notifikasi(anggota_id=None):
    """Peminjaman yang akan jatuh tempo (H-NOTIF_HARI), jatuh tempo hari ini, atau terlambat.
    Jika anggota_id diisi, hanya milik anggota itu."""
    hasil = []
    q = Peminjaman.query.filter_by(status="dipinjam")
    if anggota_id is not None:
        q = q.filter_by(anggota_id=anggota_id)
    for p in q.all():
        s = p.sisa_hari
        if s < 0:
            jenis = "telat"
        elif s == 0:
            jenis = "hari_ini"
        elif s <= NOTIF_HARI:
            jenis = "dekat"
        else:
            continue
        hasil.append({"jenis": jenis, "p": p, "sisa": s})
    hasil.sort(key=lambda n: n["sisa"])
    return hasil


@app.template_filter("rupiah")
def rupiah(n):
    return "Rp" + f"{int(n or 0):,}".replace(",", ".")


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    jml_notif = jml_pengajuan = jml_akun_baru = 0
    if "user_id" in session:
        if session.get("role") == "admin":
            jml_notif = len(daftar_notifikasi())
            jml_pengajuan = Peminjaman.query.filter_by(status="diajukan").count()
            jml_akun_baru = User.query.filter_by(aktif=0).count()
        else:
            jml_notif = len(daftar_notifikasi(session.get("anggota_id") or -1))
    return {"csrf_token": session["csrf"], "role": session.get("role"),
            "nama_user": session.get("nama"), "jml_notif": jml_notif,
            "jml_pengajuan": jml_pengajuan, "jml_akun_baru": jml_akun_baru,
            "denda_per_hari": DENDA_PER_HARI}


# ---------- Autentikasi ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = User.query.filter_by(username=request.form["username"].strip()).first()
        if u and check_password_hash(u.password_hash, request.form["password"]) and not u.aktif:
            flash("Akunmu belum disetujui admin. Silakan tunggu persetujuan.", "error")
        elif u and check_password_hash(u.password_hash, request.form["password"]):
            session.clear()
            session.update(user_id=u.id, nama=u.nama, role=u.role, anggota_id=u.anggota_id,
                           csrf=secrets.token_hex(16))
            # admin ke dashboard, anggota langsung ke katalog buku
            return redirect(url_for("dashboard" if u.role == "admin" else "beranda"))
        flash("Username atau password salah.", "error")
    return render_template("login.html")


def buat_akun(anggota, password, aktif=1):
    """Membuat akun login untuk seorang anggota. Username = NIM.
    aktif=0 berarti akun menunggu persetujuan admin."""
    db.session.add(User(nama=anggota.nama, username=anggota.nim, role="anggota", aktif=aktif,
                        password_hash=generate_password_hash(password), anggota_id=anggota.id))


@app.route("/daftar", methods=["GET", "POST"])
def daftar():
    """Pendaftaran mandiri: membuat data anggota sekaligus akun login (username = NIM)."""
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        nama = request.form.get("nama", "").strip()
        nim = request.form.get("nim", "").strip()
        pw = request.form.get("password", "")
        if not nama or not nim or not pw:
            flash("Semua kolom wajib diisi.", "error")
        elif len(pw) < 6:
            flash("Password minimal 6 karakter.", "error")
        elif Anggota.query.filter_by(nim=nim).first() or User.query.filter_by(username=nim).first():
            flash("NIM sudah terdaftar. Jika sudah punya data anggota, minta admin membuatkan akun.", "error")
        else:
            a = Anggota(nama=nama, nim=nim)
            db.session.add(a)
            db.session.flush()
            buat_akun(a, pw, aktif=0)
            db.session.commit()
            flash("Pendaftaran berhasil. Akunmu aktif setelah disetujui admin. Silakan masuk nanti memakai NIM sebagai username.", "ok")
            return redirect(url_for("login"))
    return render_template("daftar.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("beranda"))


# ---------- Beranda publik (bisa dibuka tanpa login) ----------
@app.route("/")
def beranda():
    """Beranda hanya menampilkan beberapa rekomendasi. Daftar lengkap ada di menu Buku."""
    # rekomendasi: buku yang paling sering dipinjam, lalu yang terbaru
    baris = (db.session.query(Buku, func.count(Peminjaman.id).label("n"))
             .outerjoin(Peminjaman, Peminjaman.buku_id == Buku.id)
             .group_by(Buku.id).order_by(desc("n"), Buku.id.desc()).limit(20).all())
    return render_template("beranda.html", rekomendasi=[b for b, n in baris], total=Buku.query.count())


@app.route("/buku/<int:id>")
def buku_detail(id):
    b = db.get_or_404(Buku, id)
    n_pinjam = Peminjaman.query.filter_by(buku_id=id, status="kembali").count() + \
        Peminjaman.query.filter_by(buku_id=id, status="dipinjam").count()
    saya = None
    if session.get("anggota_id"):
        saya = (Peminjaman.query.filter(Peminjaman.buku_id == id, Peminjaman.anggota_id == session["anggota_id"],
                                        Peminjaman.status.in_(["diajukan", "dipinjam"])).first())
    return render_template("detail_buku.html", b=b, n_pinjam=n_pinjam, saya=saya,
                           session_anggota=bool(session.get("anggota_id")))


@app.route("/sampul/<nama>")
def sampul_file(nama):
    if not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|webp)", nama):
        abort(404)
    return send_from_directory(SAMPUL_DIR, nama, max_age=86400)


# ---------- Dashboard ----------
@app.route("/dashboard")
@login_required
def dashboard():
    if session.get("role") != "admin":
        return dashboard_anggota()
    terbaru = Peminjaman.query.order_by(Peminjaman.id.desc()).limit(5).all()
    notif = daftar_notifikasi()
    aktif = Peminjaman.query.filter_by(status="dipinjam").all()
    return render_template("dashboard.html",
                           jml_buku=Buku.query.count(),
                           jml_anggota=Anggota.query.count(),
                           dipinjam=len(aktif),
                           total=Peminjaman.query.count(), terbaru=terbaru,
                           jml_telat=sum(1 for p in aktif if p.sisa_hari < 0),
                           denda_berjalan=sum(p.denda_total for p in aktif),
                           notif=notif[:5],
                           menunggu=Peminjaman.query.filter_by(status="diajukan").count(),
                           akun_baru=User.query.filter_by(aktif=0).count())


def dashboard_anggota():
    """Halaman 'Akun Saya': hanya data milik anggota yang sedang login."""
    aid = session.get("anggota_id")
    if not aid:
        return render_template("dashboard_anggota.html", saya=None, riwayat=[], notif=[], denda_berjalan=0,
                               dipinjam=0, diajukan=0, telat=0)
    semua = Peminjaman.query.filter_by(anggota_id=aid).order_by(Peminjaman.id.desc()).all()
    aktif = [p for p in semua if p.status == "dipinjam"]
    return render_template("dashboard_anggota.html", saya=db.session.get(Anggota, aid), riwayat=semua[:5],
                           notif=daftar_notifikasi(aid), dipinjam=len(aktif),
                           diajukan=sum(1 for p in semua if p.status == "diajukan"),
                           telat=sum(1 for p in aktif if p.sisa_hari < 0),
                           denda_berjalan=sum(p.denda_total for p in semua))


@app.route("/notifikasi")
@login_required
def notifikasi():
    aid = None if session.get("role") == "admin" else (session.get("anggota_id") or -1)
    return render_template("notifikasi.html", notif=daftar_notifikasi(aid), notif_hari=NOTIF_HARI)


# ---------- Buku ----------
def baca_form_buku(b):
    try:
        b.tahun = int(request.form["tahun"])
        b.stok = int(request.form["stok"])
    except (ValueError, KeyError):
        return "Tahun dan stok harus berupa angka."
    b.judul = request.form.get("judul", "").strip()
    b.penulis = request.form.get("penulis", "").strip()
    b.kategori = request.form.get("kategori", "").strip()[:50] or None
    b.deskripsi = request.form.get("deskripsi", "").strip()[:2000] or None
    if not b.judul or not b.penulis or b.stok < 0 or b.tahun < 1000:
        return "Lengkapi data dengan benar."
    return None


def baca_sampul():
    """Memeriksa file sampul yang diunggah. Mengembalikan (pesan_error, nama_file_baru)."""
    f = request.files.get("sampul")
    if not f or not f.filename:
        return None, None
    data = f.read()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = "webp"
    else:
        return "Sampul harus berupa gambar PNG, JPG, atau WEBP.", None
    nama = f"{secrets.token_hex(16)}.{ext}"
    os.makedirs(SAMPUL_DIR, exist_ok=True)
    with open(os.path.join(SAMPUL_DIR, nama), "wb") as out:
        out.write(data)
    return None, nama


def hapus_file_sampul(nama):
    if nama:
        try:
            os.remove(os.path.join(SAMPUL_DIR, nama))
        except OSError:
            pass


@app.route("/buku")
@login_required
def buku():
    q = request.args.get("q", "").strip()
    kategori = request.args.get("kategori", "").strip()
    query = Buku.query
    if q:
        query = query.filter(Buku.judul.ilike(f"%{q}%") | Buku.penulis.ilike(f"%{q}%"))
    if kategori:
        query = query.filter(Buku.kategori == kategori)
    daftar_kategori = [k for (k,) in db.session.query(Buku.kategori)
                       .filter(Buku.kategori.isnot(None), Buku.kategori != "")
                       .distinct().order_by(Buku.kategori).all()]
    return render_template("buku.html", data=query.order_by(Buku.judul).all(), q=q,
                           kategori=kategori, daftar_kategori=daftar_kategori)


@app.route("/buku/tambah", methods=["GET", "POST"])
@admin_required
def buku_tambah():
    b = Buku()
    if request.method == "POST":
        err = baca_form_buku(b)
        err_sampul, nama_sampul = (None, None) if err else baca_sampul()
        err = err or err_sampul
        if err:
            flash(err, "error")
        else:
            b.sampul = nama_sampul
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
        err_sampul, nama_sampul = (None, None) if err else baca_sampul()
        err = err or err_sampul
        if err:
            flash(err, "error")
            db.session.rollback()
        else:
            lama = b.sampul
            if nama_sampul:
                b.sampul = nama_sampul
            db.session.commit()
            if nama_sampul:
                hapus_file_sampul(lama)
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
        sampul = b.sampul
        db.session.delete(b)
        db.session.commit()
        hapus_file_sampul(sampul)
        flash("Buku dihapus.", "ok")
    return redirect(url_for("buku"))


# ---------- Anggota ----------
@app.route("/anggota")
@admin_required
def anggota():
    akun = {u.anggota_id: u for u in User.query.filter(User.anggota_id.isnot(None)).all()}
    return render_template("anggota.html", data=Anggota.query.order_by(Anggota.nama).all(), akun=akun)


@app.route("/anggota/tambah", methods=["GET", "POST"])
@admin_required
def anggota_tambah():
    if request.method == "POST":
        nama, nim = request.form["nama"].strip(), request.form["nim"].strip()
        pw = request.form.get("password", "")
        if not nama or not nim:
            flash("Nama dan NIM wajib diisi.", "error")
        elif Anggota.query.filter_by(nim=nim).first() or User.query.filter_by(username=nim).first():
            flash("NIM sudah terdaftar.", "error")
        elif pw and len(pw) < 6:
            flash("Password minimal 6 karakter.", "error")
        else:
            a = Anggota(nama=nama, nim=nim)
            db.session.add(a)
            db.session.flush()
            if pw:
                buat_akun(a, pw)
            db.session.commit()
            flash("Anggota ditambahkan." + (" Akun login dibuat (username = NIM)." if pw else ""), "ok")
            return redirect(url_for("anggota"))
    return render_template("form_anggota.html", judul="Tambah Anggota", a=None)


@app.route("/anggota/<int:id>/edit", methods=["GET", "POST"])
@admin_required
def anggota_edit(id):
    a = db.get_or_404(Anggota, id)
    if request.method == "POST":
        nama, nim = request.form["nama"].strip(), request.form["nim"].strip()
        dup = Anggota.query.filter(Anggota.nim == nim, Anggota.id != id).first()
        akun = User.query.filter_by(anggota_id=id).first()
        dup_user = User.query.filter(User.username == nim, User.anggota_id != id).first() \
            if akun else User.query.filter_by(username=nim).first()
        if not nama or not nim:
            flash("Nama dan NIM wajib diisi.", "error")
        elif dup or dup_user:
            flash("NIM sudah dipakai.", "error")
        else:
            a.nama, a.nim = nama, nim
            if akun:  # username akun mengikuti NIM
                akun.nama, akun.username = nama, nim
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
        User.query.filter_by(anggota_id=id).delete()
        db.session.delete(a)
        db.session.commit()
        flash("Anggota dihapus.", "ok")
    return redirect(url_for("anggota"))


@app.route("/anggota/<int:id>/setujui-akun", methods=["POST"])
@admin_required
def anggota_setujui_akun(id):
    akun = User.query.filter_by(anggota_id=id).first_or_404()
    akun.aktif = 1
    db.session.commit()
    flash(f"Akun {akun.nama} disetujui. Sudah bisa login.", "ok")
    return redirect(url_for("anggota"))


@app.route("/anggota/<int:id>/tolak-akun", methods=["POST"])
@admin_required
def anggota_tolak_akun(id):
    a = db.get_or_404(Anggota, id)
    akun = User.query.filter_by(anggota_id=id).first_or_404()
    if akun.aktif or Peminjaman.query.filter_by(anggota_id=id).first():
        abort(400)
    db.session.delete(akun)
    db.session.delete(a)
    db.session.commit()
    flash("Pendaftaran ditolak dan dihapus.", "ok")
    return redirect(url_for("anggota"))


@app.route("/anggota/<int:id>/akun", methods=["GET", "POST"])
@admin_required
def anggota_akun(id):
    """Membuat akun login untuk anggota, atau mengatur ulang passwordnya."""
    a = db.get_or_404(Anggota, id)
    akun = User.query.filter_by(anggota_id=id).first()
    if request.method == "POST":
        pw = request.form.get("password", "")
        if len(pw) < 6:
            flash("Password minimal 6 karakter.", "error")
        elif not akun and User.query.filter_by(username=a.nim).first():
            flash("Username (NIM) sudah dipakai akun lain.", "error")
        else:
            if akun:
                akun.password_hash = generate_password_hash(pw)
            else:
                buat_akun(a, pw)
            db.session.commit()
            flash("Password diatur ulang." if akun else "Akun dibuat. Username = NIM.", "ok")
            return redirect(url_for("anggota"))
    return render_template("form_akun.html", a=a, akun=akun)


# ---------- Peminjaman ----------
@app.route("/peminjaman")
@login_required
def peminjaman():
    status = request.args.get("status", "")
    q = Peminjaman.query
    if session.get("role") != "admin":  # anggota hanya melihat miliknya sendiri
        q = q.filter_by(anggota_id=session.get("anggota_id") or -1)
    if status in ("diajukan", "dipinjam", "kembali", "ditolak"):
        q = q.filter_by(status=status)
    return render_template("peminjaman.html", data=q.order_by(Peminjaman.id.desc()).all(), status=status)


@app.route("/peminjaman/tambah", methods=["GET", "POST"])
@admin_required
def peminjaman_tambah():
    if request.method == "POST":
        try:
            b = db.session.get(Buku, int(request.form.get("buku_id") or 0))
            a = db.session.get(Anggota, int(request.form.get("anggota_id") or 0))
            lama = int(request.form.get("lama") or LAMA_PINJAM)
            tgl = date.fromisoformat(request.form.get("tgl_pinjam") or date.today().isoformat())
        except ValueError:
            b = a = None
            lama, tgl = LAMA_PINJAM, date.today()
        if not b or not a:
            flash("Pilih buku dan anggota dengan benar.", "error")
        elif not 1 <= lama <= 60:
            flash("Lama pinjam harus antara 1 sampai 60 hari.", "error")
        elif tgl > date.today():
            flash("Tanggal pinjam tidak boleh di masa depan.", "error")
        elif b.stok < 1:
            flash("Stok buku habis.", "error")
        else:
            b.stok -= 1
            db.session.add(Peminjaman(buku_id=b.id, anggota_id=a.id, user_id=session["user_id"],
                                      tgl_pinjam=tgl, tgl_jatuh_tempo=tgl + timedelta(days=lama)))
            db.session.commit()
            flash("Peminjaman dicatat.", "ok")
            return redirect(url_for("peminjaman"))
    return render_template("form_peminjaman.html", lama_default=LAMA_PINJAM, hari_ini=date.today().isoformat(),
                           bukus=Buku.query.filter(Buku.stok > 0).order_by(Buku.judul).all(),
                           anggota=Anggota.query.order_by(Anggota.nama).all())


@app.route("/buku/<int:id>/ajukan", methods=["POST"])
@anggota_required
def buku_ajukan(id):
    b = db.get_or_404(Buku, id)
    aid = session["anggota_id"]
    aktif = Peminjaman.query.filter(Peminjaman.anggota_id == aid,
                                    Peminjaman.status.in_(["diajukan", "dipinjam"])).all()
    if b.stok < 1:
        flash("Stok buku habis.", "error")
    elif any(p.buku_id == id for p in aktif):
        flash("Kamu sudah mengajukan atau sedang meminjam buku ini.", "error")
    elif len(aktif) >= MAKS_PINJAM:
        flash(f"Batas peminjaman aktif adalah {MAKS_PINJAM} buku.", "error")
    elif any(p.status == "dipinjam" and p.sisa_hari < 0 for p in aktif):
        flash("Kembalikan dulu buku yang sudah terlambat sebelum meminjam lagi.", "error")
    else:
        db.session.add(Peminjaman(buku_id=id, anggota_id=aid, user_id=session["user_id"], status="diajukan"))
        db.session.commit()
        flash("Pengajuan terkirim. Tunggu persetujuan petugas.", "ok")
        return redirect(url_for("peminjaman"))
    return redirect(url_for("buku_detail", id=id))


@app.route("/peminjaman/<int:id>/batal", methods=["POST"])
@anggota_required
def peminjaman_batal(id):
    p = db.get_or_404(Peminjaman, id)
    if p.anggota_id != session["anggota_id"] or p.status != "diajukan":
        abort(403)
    db.session.delete(p)
    db.session.commit()
    flash("Pengajuan dibatalkan.", "ok")
    return redirect(url_for("peminjaman"))


@app.route("/peminjaman/<int:id>/setujui", methods=["POST"])
@admin_required
def peminjaman_setujui(id):
    p = db.get_or_404(Peminjaman, id)
    if p.status == "diajukan":
        if p.buku.stok < 1:
            flash("Stok buku habis, pengajuan belum bisa disetujui.", "error")
        else:
            p.buku.stok -= 1
            p.status = "dipinjam"
            p.tgl_pinjam = date.today()
            p.tgl_jatuh_tempo = date.today() + timedelta(days=LAMA_PINJAM)
            p.user_id = session["user_id"]  # admin yang menyetujui
            db.session.commit()
            flash("Pengajuan disetujui. Jatuh tempo " + p.tgl_jatuh_tempo.strftime("%d-%m-%Y") + ".", "ok")
    return redirect(url_for("peminjaman", status="diajukan"))


@app.route("/peminjaman/<int:id>/tolak", methods=["POST"])
@admin_required
def peminjaman_tolak(id):
    p = db.get_or_404(Peminjaman, id)
    if p.status == "diajukan":
        p.status = "ditolak"
        db.session.commit()
        flash("Pengajuan ditolak.", "ok")
    return redirect(url_for("peminjaman", status="diajukan"))


@app.route("/peminjaman/<int:id>/kembali", methods=["POST"])
@admin_required
def peminjaman_kembali(id):
    p = db.get_or_404(Peminjaman, id)
    if p.status == "dipinjam":
        p.status = "kembali"
        p.tgl_kembali = date.today()
        p.denda = p.hari_terlambat * DENDA_PER_HARI
        p.buku.stok += 1
        db.session.commit()
        if p.denda:
            flash(f"Buku dikembalikan. Terlambat {p.hari_terlambat} hari, denda {rupiah(p.denda)}.", "error")
        else:
            flash("Buku dikembalikan tepat waktu.", "ok")
    return redirect(url_for("peminjaman"))


@app.route("/peminjaman/export")
@login_required
def peminjaman_export():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Tanggal Pinjam", "Buku", "Peminjam", "Status", "Jatuh Tempo", "Tanggal Kembali", "Denda (Rp)"])
    q = Peminjaman.query
    if session.get("role") != "admin":
        q = q.filter_by(anggota_id=session.get("anggota_id") or -1)
    for p in q.order_by(Peminjaman.id).all():
        ada_tempo = p.status in ("dipinjam", "kembali")
        w.writerow([p.tgl_pinjam, p.buku.judul, p.anggota.nama, p.status,
                    p.jatuh_tempo if ada_tempo else "", p.tgl_kembali or "", p.denda_total])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=peminjaman.csv"})


@app.route("/health")
def health():
    return {"status": "ok"}


@app.errorhandler(413)
def terlalu_besar(e):
    return render_template("pesan.html", kode=413, teks="Ukuran file terlalu besar (maksimal 3 MB)."), 413


@app.errorhandler(403)
def forbidden(e):
    return render_template("pesan.html", kode=403, teks="Kamu tidak punya akses ke halaman ini."), 403


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
