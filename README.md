# Aplikasi Peminjaman Buku Perpustakaan Berbasis Web (Proyek Akhir Cloud Computing)

Dibuat dengan Python Flask, database SQLite (lokal) atau PostgreSQL (cloud).

## Akun bawaan
| Username | Password | Hak akses |
|---|---|---|
| admin | admin123 | Kelola buku, anggota, peminjaman |
| anggota | anggota123 | Hanya melihat |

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
- users (id, nama, username, password_hash, role)
- buku (id, judul, penulis, tahun, stok)
- anggota (id, nama, nim)
- peminjaman (id, buku_id FK, anggota_id FK, user_id FK, tgl_pinjam, tgl_kembali, status)

## Tes
    pip install pytest && pytest
