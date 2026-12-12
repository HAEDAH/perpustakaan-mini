import re
import os
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
from datetime import date, timedelta
from io import BytesIO
from app import app, db, Buku, Anggota, Peminjaman


def token(c, url="/login"):
    return re.search(r'name="csrf" value="(\w+)"', c.get(url).get_data(as_text=True)).group(1)


def login(c, u, p):
    return c.post("/login", data={"username": u, "password": p, "csrf": token(c)}, follow_redirects=True)


def test_semua():
    c = app.test_client()
    assert c.get("/").status_code == 200                    # beranda publik
    assert c.get("/dashboard").status_code == 302           # dashboard wajib login
    assert "salah" in login(c, "admin", "x").get_data(as_text=True)
    assert "Dashboard" in login(c, "admin", "admin123").get_data(as_text=True)
    t = token(c, "/buku/tambah")
    c.post("/buku/tambah", data={"judul": "Basis Data", "penulis": "Budi", "tahun": "2022", "stok": "1", "csrf": t})
    c.post("/anggota/tambah", data={"nama": "Siti", "nim": "B01", "csrf": t})
    assert "Basis Data" in c.get("/buku?q=basis").get_data(as_text=True)
    c.post("/peminjaman/tambah", data={"buku_id": "1", "anggota_id": "1", "csrf": t})
    with app.app_context():
        assert Buku.query.get(1).stok == 0                 # stok berkurang
    assert "Stok buku habis" in c.post("/peminjaman/tambah", data={"buku_id": "1", "anggota_id": "1", "csrf": t},
                                       follow_redirects=True).get_data(as_text=True)
    assert "tidak bisa dihapus" in c.post("/buku/1/hapus", data={"csrf": t}, follow_redirects=True).get_data(as_text=True)
    c.post("/peminjaman/1/kembali", data={"csrf": t})
    with app.app_context():
        assert Buku.query.get(1).stok == 1                 # stok kembali
    assert "Basis Data" in c.get("/peminjaman/export").get_data(as_text=True)
    assert c.post("/buku/1/hapus", data={}).status_code == 400
    # anggota yang dibuat admin dengan password -> bisa login, tapi tidak bisa mengelola data
    c.post("/anggota/tambah", data={"nama": "Dewi", "nim": "B77", "password": "rahasia1", "csrf": t})
    v = app.test_client()
    login(v, "B77", "rahasia1")
    assert "Rekomendasi Buku" in v.get("/").get_data(as_text=True)
    assert "Basis Data" in v.get("/buku").get_data(as_text=True)   # daftar lengkap di menu Buku
    assert v.get("/buku").status_code == 200
    assert v.get("/buku/tambah").status_code == 403


def test_beranda_detail_sampul():
    c = app.test_client()
    login(c, "admin", "admin123")
    t = token(c, "/buku/tambah")
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    r = c.post("/buku/tambah", data={"judul": "Laskar Pelangi", "penulis": "Andrea Hirata", "tahun": "2005",
                                      "stok": "3", "kategori": "Novel", "deskripsi": "Kisah anak Belitung.",
                                      "sampul": (BytesIO(png), "a.png"), "csrf": t},
               content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        b = Buku.query.filter_by(judul="Laskar Pelangi").first()
        nama, bid = b.sampul, b.id
    assert nama and nama.endswith(".png")
    anon = app.test_client()                                  # tanpa login
    home = anon.get("/").get_data(as_text=True)
    assert "Rekomendasi Buku" in home and "Laskar Pelangi" in home
    detail = anon.get(f"/buku/{bid}").get_data(as_text=True)
    assert "Kisah anak Belitung" in detail and "Novel" in detail
    assert anon.get(f"/sampul/{nama}").status_code == 200
    assert anon.get("/sampul/../app.py").status_code == 404
    assert anon.get("/buku").status_code == 302              # daftar lengkap butuh login
    palsu = c.post("/buku/tambah", data={"judul": "X", "penulis": "Y", "tahun": "2020", "stok": "1",
                                          "sampul": (BytesIO(b"bukan gambar"), "a.png"), "csrf": t},
                   content_type="multipart/form-data", follow_redirects=True)
    assert "PNG, JPG, atau WEBP" in palsu.get_data(as_text=True)


def test_denda_dan_notifikasi():
    c = app.test_client()
    login(c, "admin", "admin123")
    t = token(c, "/peminjaman/tambah")
    c.post("/buku/tambah", data={"judul": "Jaringan", "penulis": "Ani", "tahun": "2021", "stok": "5", "csrf": t})
    c.post("/anggota/tambah", data={"nama": "Rudi", "nim": "B99", "csrf": t})
    hari = date.today()
    with app.app_context():
        bid = Buku.query.filter_by(judul="Jaringan").first().id
        aid = Anggota.query.filter_by(nim="B99").first().id
    # pinjam 10 hari lalu, lama 7 hari -> terlambat 3 hari
    r = c.post("/peminjaman/tambah", data={"buku_id": str(bid), "anggota_id": str(aid), "csrf": t,
                                            "tgl_pinjam": (hari - timedelta(days=10)).isoformat(), "lama": "7"})
    assert r.status_code == 302
    # jatuh tempo besok dan hari ini
    c.post("/peminjaman/tambah", data={"buku_id": str(bid), "anggota_id": str(aid), "csrf": t,
                                        "tgl_pinjam": (hari - timedelta(days=6)).isoformat(), "lama": "7"})
    c.post("/peminjaman/tambah", data={"buku_id": str(bid), "anggota_id": str(aid), "csrf": t,
                                        "tgl_pinjam": (hari - timedelta(days=7)).isoformat(), "lama": "7"})
    assert c.post("/peminjaman/tambah", data={"buku_id": str(bid), "anggota_id": str(aid), "csrf": t,
                                               "tgl_pinjam": (hari + timedelta(days=1)).isoformat()}).status_code == 200
    with app.app_context():
        ps = Peminjaman.query.filter_by(buku_id=bid).all()
        telat = [p for p in ps if p.sisa_hari < 0][0]
        assert telat.hari_terlambat == 3 and telat.denda_total == 3000
        pid = telat.id
    halaman = c.get("/notifikasi").get_data(as_text=True)
    assert "Terlambat 3 hari" in halaman and "Jatuh tempo hari ini" in halaman and "1 hari lagi" in halaman
    assert "Rp3.000" in c.get("/dashboard").get_data(as_text=True)
    r = c.post(f"/peminjaman/{pid}/kembali", data={"csrf": t}, follow_redirects=True)
    assert "denda Rp3.000" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Peminjaman, pid).denda == 3000
    assert "3000" in c.get("/peminjaman/export").get_data(as_text=True)


def test_migrasi_database_lama(tmp_path):
    import sqlite3, subprocess, sys
    db_file = tmp_path / "lama.db"
    con = sqlite3.connect(db_file)
    con.executescript("""CREATE TABLE buku (id INTEGER PRIMARY KEY, judul VARCHAR(200) NOT NULL, penulis VARCHAR(100) NOT NULL, tahun INTEGER NOT NULL, stok INTEGER NOT NULL);
    CREATE TABLE peminjaman (id INTEGER PRIMARY KEY, buku_id INTEGER, anggota_id INTEGER, user_id INTEGER, tgl_pinjam DATE, tgl_kembali DATE, status VARCHAR(10));
    INSERT INTO buku VALUES (1,'Lama','Penulis',2020,2);""")
    con.commit(); con.close()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_file}")
    out = subprocess.run([sys.executable, "-c", "import os;from app import app\nwith app.app_context():\n from app import Buku;b=Buku.query.first();print(b.judul,b.kategori)"],
                         env=env, capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    assert "Lama None" in out.stdout, out.stderr


def test_akun_anggota_dan_pengajuan():
    admin = app.test_client()
    login(admin, "admin", "admin123")
    ta = token(admin, "/anggota/tambah")
    admin.post("/buku/tambah", data={"judul": "Algoritma", "penulis": "Eko", "tahun": "2020", "stok": "2", "csrf": ta})
    admin.post("/buku/tambah", data={"judul": "Kosong", "penulis": "Eko", "tahun": "2020", "stok": "0", "csrf": ta})
    with app.app_context():
        bid = Buku.query.filter_by(judul="Algoritma").first().id
        b0 = Buku.query.filter_by(judul="Kosong").first().id
    # pendaftaran mandiri
    a1 = app.test_client()
    r = a1.post("/daftar", data={"nama": "Rina", "nim": "C01", "password": "abc12", "csrf": token(a1, "/daftar")})
    assert "minimal 6" in r.get_data(as_text=True)
    r = a1.post("/daftar", data={"nama": "Rina", "nim": "C01", "password": "abc123", "csrf": token(a1, "/daftar")},
                follow_redirects=True)
    assert "Pendaftaran berhasil" in r.get_data(as_text=True)
    dobel = a1.post("/daftar", data={"nama": "Rina2", "nim": "C01", "password": "abc123", "csrf": token(a1, "/daftar")},
                    follow_redirects=True)
    assert "sudah terdaftar" in dobel.get_data(as_text=True)
    assert "salah" in login(a1, "C01", "salah").get_data(as_text=True)
    assert "belum disetujui" in login(a1, "C01", "abc123").get_data(as_text=True)   # belum aktif
    with app.app_context():
        rid = Anggota.query.filter_by(nim="C01").first().id
    assert "Menunggu persetujuan" in admin.get("/anggota").get_data(as_text=True)
    assert admin.post(f"/anggota/{rid}/setujui-akun", data={"csrf": ta}).status_code == 302
    login(a1, "C01", "abc123")
    assert "Halo, Rina" in a1.get("/dashboard").get_data(as_text=True)
    assert "Algoritma" in a1.get("/buku").get_data(as_text=True)
    assert "Algoritma" in a1.get("/buku?kategori=").get_data(as_text=True)
    # anggota tidak boleh membuka data anggota dan tidak bisa mengelola
    assert a1.get("/anggota").status_code == 403
    assert a1.get("/peminjaman/tambah").status_code == 403
    t1 = token(a1, f"/buku/{bid}")
    # ajukan pinjam
    assert "Ajukan Pinjam" in a1.get(f"/buku/{bid}").get_data(as_text=True)
    r = a1.post(f"/buku/{bid}/ajukan", data={"csrf": t1}, follow_redirects=True)
    assert "Pengajuan terkirim" in r.get_data(as_text=True)
    assert "sudah mengajukan" in a1.post(f"/buku/{bid}/ajukan", data={"csrf": t1}, follow_redirects=True).get_data(as_text=True)
    assert "Stok buku habis" in a1.post(f"/buku/{b0}/ajukan", data={"csrf": t1}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Buku, bid).stok == 2      # stok belum berkurang sebelum disetujui
        pid = Peminjaman.query.filter_by(buku_id=bid, status="diajukan").first().id
    # anggota lain tidak bisa melihat atau membatalkan pengajuan ini
    a2 = app.test_client()
    a2.post("/daftar", data={"nama": "Tono", "nim": "C02", "password": "abc123", "csrf": token(a2, "/daftar")})
    with app.app_context():
        tid = Anggota.query.filter_by(nim="C02").first().id
    admin.post(f"/anggota/{tid}/setujui-akun", data={"csrf": ta})
    login(a2, "C02", "abc123")
    # pendaftaran yang ditolak admin terhapus
    a3 = app.test_client()
    a3.post("/daftar", data={"nama": "Palsu", "nim": "C03", "password": "abc123", "csrf": token(a3, "/daftar")})
    with app.app_context():
        xid = Anggota.query.filter_by(nim="C03").first().id
    admin.post(f"/anggota/{xid}/tolak-akun", data={"csrf": ta})
    with app.app_context():
        assert Anggota.query.filter_by(nim="C03").first() is None
    assert admin.post(f"/anggota/{tid}/tolak-akun", data={"csrf": ta}).status_code == 400  # akun aktif tak bisa ditolak
    assert "Algoritma" not in a2.get("/peminjaman").get_data(as_text=True)
    assert a2.post(f"/peminjaman/{pid}/batal", data={"csrf": token(a2, "/peminjaman")}).status_code == 403
    assert a2.post(f"/peminjaman/{pid}/setujui", data={"csrf": token(a2, "/peminjaman")}).status_code == 403
    # admin menyetujui -> stok berkurang, jatuh tempo terisi
    ta = token(admin, "/peminjaman")
    assert "Setujui" in admin.get("/peminjaman?status=diajukan").get_data(as_text=True)
    admin.post(f"/peminjaman/{pid}/setujui", data={"csrf": ta})
    with app.app_context():
        p = db.session.get(Peminjaman, pid)
        assert p.status == "dipinjam" and p.tgl_jatuh_tempo == date.today() + timedelta(days=7)
        assert db.session.get(Buku, bid).stok == 1
        p.tgl_jatuh_tempo = date.today() - timedelta(days=2)   # dibuat terlambat
        db.session.commit()
    # notifikasi dan denda hanya untuk pemiliknya
    assert "Terlambat 2 hari" in a1.get("/notifikasi").get_data(as_text=True)
    assert "Rp2.000" in a1.get("/dashboard").get_data(as_text=True)
    assert "Terlambat" not in a2.get("/notifikasi").get_data(as_text=True)
    # anggota yang terlambat tidak boleh meminjam lagi
    admin.post("/buku/tambah", data={"judul": "Lain", "penulis": "Eko", "tahun": "2020", "stok": "2", "csrf": ta})
    with app.app_context():
        lain = Buku.query.filter_by(judul="Lain").first().id
    assert "Kembalikan dulu" in a1.post(f"/buku/{lain}/ajukan", data={"csrf": t1}, follow_redirects=True).get_data(as_text=True)
    # tolak pengajuan
    a2.post(f"/buku/{bid}/ajukan", data={"csrf": token(a2, f"/buku/{bid}")})
    with app.app_context():
        p2id = Peminjaman.query.filter_by(status="diajukan").first().id
    admin.post(f"/peminjaman/{p2id}/tolak", data={"csrf": ta})
    with app.app_context():
        assert db.session.get(Peminjaman, p2id).status == "ditolak"
    # CSV anggota hanya berisi miliknya
    csv1 = a1.get("/peminjaman/export").get_data(as_text=True)
    assert "Rina" in csv1 and "Tono" not in csv1
    # admin membuat akun untuk anggota lama
    admin.post("/anggota/tambah", data={"nama": "Lama", "nim": "L01", "csrf": ta})
    with app.app_context():
        lid = Anggota.query.filter_by(nim="L01").first().id
    admin.post(f"/anggota/{lid}/akun", data={"password": "baru123", "csrf": ta})
    ln = app.test_client()
    login(ln, "L01", "baru123")
    assert "Halo, Lama" in ln.get("/dashboard").get_data(as_text=True)
