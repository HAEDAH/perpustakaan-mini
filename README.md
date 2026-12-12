# Aplikasi Peminjaman Buku Perpustakaan Berbasis Web (Proyek Akhir Cloud Computing)

Dibuat dengan Python Flask, database SQLite (lokal) atau PostgreSQL (cloud).

## Fitur
- Beranda publik (tanpa login): rekomendasi buku, pencarian, kategori, sampul, dan halaman detail buku.
- Pendaftaran anggota mandiri, pengajuan peminjaman oleh anggota, persetujuan oleh admin, dan data milik anggota hanya terlihat oleh pemiliknya.
- Login admin dan anggota, kelola buku (dengan unggah sampul), anggota, peminjaman, pengembalian, unduh CSV.
- Jatuh tempo, denda keterlambatan, dan notifikasi (H-2, hari jatuh tempo, terlambat) di Dashboard dan menu lonceng.
- Pengaturan lewat environment variable (opsional): `LAMA_PINJAM` (bawaan 7 hari), `DENDA_PER_HARI` (bawaan 1000), `NOTIF_HARI` (bawaan 2), `MAKS_PINJAM` (bawaan 3 buku aktif per anggota).
- Database lama otomatis ditambah kolom baru saat aplikasi dijalankan (tidak perlu hapus data).

## Akun
| Akun | Cara mendapatkan | Hak akses |
|---|---|---|
| admin (password awal admin123, ganti lewat `ADMIN_PASSWORD`) | dibuat otomatis | Kelola buku, anggota, akun anggota, peminjaman, setujui atau tolak pengajuan |
| anggota (username = NIM) | daftar sendiri di `/daftar` (aktif setelah disetujui admin), atau dibuatkan admin di menu Anggota | Melihat dan mengajukan peminjaman, serta melihat riwayat, denda, dan notifikasi miliknya sendiri |

## Jalankan di komputer (Windows, VS Code)
    python -m venv .venv
    .venv\Scripts\activate
    pip install Flask Flask-SQLAlchemy
    python app.py
Buka http://localhost:5000

## Deploy PaaS (Render)
Build Command: `pip install -r requirements.txt`
Start Command: `gunicorn app:app`
Environment: `SECRET_KEY`, `ADMIN_PASSWORD`, (opsional) `DATABASE_URL` dari PostgreSQL Render.

## Deploy IaaS (VPS Ubuntu + Docker)
    sudo apt update && sudo apt install -y docker.io docker-compose-v2 git
    git clone <URL_REPOSITORY> && cd perpustakaan
    sudo docker compose up -d --build
Buka http://IP_VPS

## ERD
- users (id, nama, username, password_hash, role, anggota_id FK)
- buku (id, judul, penulis, tahun, stok, kategori, deskripsi, sampul)
- anggota (id, nama, nim)
- peminjaman (id, buku_id FK, anggota_id FK, user_id FK, tgl_pinjam, tgl_jatuh_tempo, tgl_kembali, status [diajukan/dipinjam/kembali/ditolak], denda)

## Tes
    pip install pytest && pytest
