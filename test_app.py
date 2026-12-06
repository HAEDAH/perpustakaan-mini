import re
import os
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
from app import app, Buku


def token(c, url="/login"):
    return re.search(r'name="csrf" value="(\w+)"', c.get(url).get_data(as_text=True)).group(1)


def login(c, u, p):
    return c.post("/login", data={"username": u, "password": p, "csrf": token(c)}, follow_redirects=True)


def test_semua():
    c = app.test_client()
    assert c.get("/").status_code == 302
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
    v = app.test_client()
    login(v, "anggota", "anggota123")
    assert v.get("/buku").status_code == 200
    assert v.get("/buku/tambah").status_code == 403
