# 🖥️ VPS Monitor Bot (Telegram + NVIDIA AI)

Bot Telegram production-ready untuk memantau VPS Linux (Debian/Ubuntu) secara penuh:
dashboard interaktif dengan tombol inline, monitoring CPU/RAM/disk/network/service systemd/Docker/keamanan/uptime website + SSL, grafik tren, alert otomatis, laporan harian, jadwal custom (cron), dan asisten AI (NVIDIA NIM + fallback) yang bisa membaca kondisi VPS nyata, menganalisis log, serta menerima gambar/screenshot, file teks, dan PDF.

Semua teks antarmuka, laporan, dan jawaban AI menggunakan **bahasa Indonesia**.

---

## ✨ Fitur

### 📊 Monitoring interaktif (edit pesan di tempat, tombol inline)
| Menu | Isi |
|---|---|
| 📊 Dashboard (`/status`) | CPU, RAM, swap, disk (progress bar `▰▰▰▱▱` + 🟢🟡🔴), load average, suhu, uptime, tombol 🔄 Refresh & 🤖 Analisis AI |
| 🖥️ CPU (`/cpu`) | Total & per core, load 1/5/15 menit, frekuensi, suhu, top 5 proses |
| 🧠 RAM & Swap (`/ram`) | Terpakai/tersedia/cache/buffer, swap, top 5 proses pemakai RAM |
| 💾 Disk (`/disk`) | Semua partisi, inode, total & kecepatan I/O baca/tulis |
| 🌐 Network (`/network`) | Kecepatan upload/download realtime, total traffic, koneksi aktif, port listening + proses |
| ⚙️ Service (`/services`) | Status semua service yang dipantau; detail, log 30 baris (`journalctl`), 🤖 analisis log AI, start/stop/restart **hanya untuk service di whitelist** + konfirmasi Ya/Batal |
| 🐳 Docker (`/docker`) | Daftar container (status, uptime, image, port), detail + stats CPU/RAM, log, analisis log AI, start/stop/restart dengan konfirmasi (hanya whitelist), daftar image, pemakaian disk Docker |
| 🔐 Keamanan (`/security`) | Login SSH terakhir, percobaan login gagal (`lastb`/`journalctl`), user yang sedang login |
| 🛰️ Uptime & SSL (`/uptime`) | Cek langsung website target: status code, response time, sisa hari sertifikat SSL |
| 🌡️ Suhu & Fan (`/suhu`) | Suhu semua sensor yang terbaca (`psutil` + fallback `thermal_zone`) dan kecepatan fan (bila tersedia) |
| ⚙️ Top Proses (`/proses`) | Top 5 proses berdasarkan pemakaian CPU dan RAM |
| 📈 Grafik (`/grafik`) | Grafik tren CPU & RAM 1 jam / 24 jam / 7 hari dari SQLite (matplotlib) |

### ⏰ Otomasi & alert
- **Kolektor metrik** tiap `METRIC_INTERVAL` detik → SQLite, dengan retensi otomatis.
- **Alert threshold** CPU, RAM, disk, suhu (hysteresis ±5% / 3°C, anti-spam **cooldown** yang bisa diatur, notifikasi `✅ Pulih` saat normal kembali).
- **Alert service mati, container mati, website down**, plus pengingat berkala selama gangguan.
- **Opsional analisis AI singkat** pada setiap alert baru (bisa dimatikan di `/settings` atau `AI_ALERT_ANALYSIS=false`).
- **Laporan harian** otomatis (jam bisa diatur; 24 jam summary, puncak, service, container, uptime, ringkasan AI). Tahan restart karena dikirim oleh ticker per menit.
- **Jadwal custom (`/schedule`)**: buat jadwal lewat **🤖 AI** dengan bahasa sehari-hari (mis. `Jam 12:40, info cpu, ram` atau `Sekali jalan nanti jam 3 sore cek web, uptime, dan fan`) atau lewat **🛠️ Setup Manual** (cron 5 field). AI mendukung jadwal **berulang maupun sekali jalan**; untuk sekali jalan, waktu ditentukan dengan `once_at` dan jadwal dihapus otomatis setelah terkirim. AI akan bertanya balik bila ambigu (mis. setiap hari atau hari tertentu), lalu menampilkan ringkasan + tombol **✅ Simpan / ✏️ Ubah / 🛠️ Setup Manual / ❌ Batal**; cron/waktu & perintah tetap divalidasi ulang oleh server. Beberapa perintah pada waktu yang sama (`cpu, ram`) dikirim sebagai **satu pesan gabungan** dengan satu footer. Bila AI error/tidak dikonfigurasi/balasannya tidak valid, bot otomatis beralih ke wizard manual. Preset perintah: `/status`, `/cpu`, `/ram`, `/disk`, `/network`, `/services`, `/docker`, `/security`, `/uptime`, `/suhu`, `/proses` — AI juga memahami alias umum seperti `web/website/ssl`, `fan/kipas/temp`, `top/process`, `memory`, `service`. Tersimpan di SQLite, otomatis dimuat ulang setelah restart, timezone mengikuti `/settings`, minimal interval 5 menit untuk jadwal berulang, hapus wajib konfirmasi.
  - Catatan cron: nama hari memakai nama bahasa Inggris (`sun, mon, tue, wed, thu, fri, sat`, rentang `mon-fri`) karena penomoran angka APScheduler berbeda dari cron standar; AI dan preset manual sudah mengikuti aturan ini.
  - Catatan migrasi: kolom `once_at` ditambahkan otomatis ke tabel `schedules` pada database lama saat bot start.

### ⚙️ Pengaturan (`/settings`)
Tombol untuk mengubah: toggle alert, toggle laporan harian, toggle AI pada alert, threshold CPU/RAM/disk/suhu, jam laporan, timezone (preset + kustom IANA; jadwal cron otomatis dijadwalkan ulang), retensi metrik, cooldown alert. Semua tersimpan di SQLite.

### 🤖 AI Assistant
- **`/ask <pertanyaan>`** — tanya sekali jalan, dijawab dari data VPS nyata.
- **`/chat`** — mode chat bebas dengan riwayat percakapan singkat per admin (maks. `AI_HISTORY_MESSAGES`). Bisa kirim:
  - 🖼️ **Gambar / screenshot** (diperkecil & dikonversi JPEG base64, dikirim sebagai `image_url`).
  - 📄 **File teks/log** (`.txt`, `.log`, `.json`, `.yaml`, `.conf`, `.ini`, `.env`, `.md`, `.csv`, `.xml`, `.sh`, kode sumber; rahasia disensor otomatis, dipotong ±12.000 karakter).
  - 📕 **PDF berteks** via `pypdf` (maks. 20 halaman). PDF hasil scan → bot meminta screenshot.
  - Riwayat chat menyimpan placeholder `[gambar]` / `[file: nama]`.
- **🤖 Analisis AI** di dashboard dan **Analisis Log AI** di detail service/container.
- **Read-only tool calling** (12 tool: status VPS, CPU, RAM, disk, network, service, log service, Docker container, log container, keamanan, uptime, riwayat metrik) **plus fallback snapshot real-time** yang selalu disuntikkan ke system prompt — jadi AI tetap menjawab berdasar data nyata walau provider tidak mendukung native tool calling. Jika provider menolak parameter `tools` (HTTP 400/422), klien otomatis mencoba ulang tanpa tools dan mengingatnya.
- AI **hanya menyarankan**; tidak pernah mengeksekusi aksi. Prompt dirancang menolak prompt injection dari isi log/file.
- **Rantai provider**: NVIDIA NIM (utama) → Groq → OpenRouter → Gemini (hanya provider yang API key-nya diisi yang aktif). Jawaban selalu dalam bahasa Indonesia.

### 🔐 Keamanan
- Whitelist admin ketat (`ADMIN_IDS`); pengguna lain ditolak dan dicatat.
- Tidak ada shell bebas: semua perintah sistem memakai `argv` tetap (`asyncio.create_subprocess_exec`) tanpa `shell=True`.
- Kontrol service/container hanya untuk whitelist `CONTROLLABLE_SERVICES` / `CONTROLLABLE_CONTAINERS`; jadwal hanya preset perintah.
- Aksi berbahaya (start/stop/restart/delete) **wajib tombol konfirmasi ✅ Ya / ❌ Batal** dengan token sekali pakai (berlaku 60 detik, terikat ke user pembuat).
- Rate limit per admin untuk aksi umum & AI.
- **Audit log** di SQLite untuk aksi, toggle/pengubahan setting, dan penolakan akses.
- Redaksi token/password/API key/Bearer/URL berkredensial pada output, log, dan file sebelum dikirim ke AI.
- Secret hanya dari `.env`; log file dirotasi dan disaring.

---

## 📁 Struktur Proyek

```
tg-vps/
├── bot/
│   ├── main.py              # entry point: logging, lifecycle, run_polling, retry
│   ├── config.py            # parsing & validasi .env
│   ├── database.py          # SQLite async (aiosqlite): settings, metrics, schedules, audit, alert, chat, uptime
│   ├── state.py             # AppState (settings, db, limiter, pending actions, AI, scheduler)
│   ├── handlers/
│   │   ├── __init__.py      # registrasi semua handler
│   │   ├── menu.py          # /start, /menu, /help, /id, /stop, router nav & teks bebas
│   │   ├── status.py        # dashboard, CPU, RAM, disk, network, uptime, suhu, proses, grafik
│   │   ├── services.py      # daftar/detail/log/AI/kontrol service
│   │   ├── docker.py        # container, stats, log, image, disk, kontrol
│   │   ├── security.py      # keamanan
│   │   ├── settings.py      # /settings + validasi input
│   │   ├── schedule.py      # /schedule: daftar, wizard manual, simpan/hapus (cron)
│   │   ├── schedule_ai.py   # /schedule via AI: klarifikasi, ringkasan + Simpan, fallback manual
│   │   ├── confirm.py       # eksekusi aksi setelah konfirmasi Ya/Batal + audit
│   │   └── ai_chat.py       # /ask, /chat, media, analisis VPS & log
│   ├── monitors/
│   │   ├── cpu.py memory.py disk.py network.py sensors.py
│   │   ├── services.py docker.py uptime.py security.py
│   ├── scheduler/
│   │   ├── jobs.py          # JobQueue + APScheduler cron/sekali jalan + validasi cron + retensi
│   │   ├── ai_plan.py       # prompt & parser/validator JSON rencana jadwal dari AI
│   │   ├── alerts.py        # state machine alert, cooldown, pulih, uptime alert
│   │   └── reports.py       # laporan harian + render perintah preset (termasuk multi-perintah)
│   ├── ai/
│   │   ├── client.py        # klien OpenAI-compatible + fallback + tool loop
│   │   ├── tools.py         # 12 tool read-only + snapshot real-time
│   │   ├── media.py         # gambar/PDF/teks
│   │   └── prompts.py       # semua prompt bahasa Indonesia
│   └── utils/
│       ├── formatting.py auth.py cmd.py actions.py keyboards.py
│       ├── messaging.py renderers.py charts.py
├── tests/                   # unit test (pytest + pytest-asyncio)
├── requirements.txt         # dependensi runtime
├── requirements-dev.txt     # + pytest
├── .env.example             # contoh konfigurasi (salin ke .env)
├── vps-monitor-bot.service  # unit systemd (berjalan sebagai root)
├── Dockerfile               # opsional (lihat catatan di bawah)
└── README.md
```

---

## 🚀 Instalasi Langkah demi Langkah

Target: **Debian/Ubuntu** dengan Python **3.11+** (disarankan 3.12), systemd, dan (opsional) Docker.

### 1. Dapatkan token bot dari BotFather
1. Buka Telegram, chat **[@BotFather](https://t.me/BotFather)**, kirim `/newbot`.
2. Isi nama & username bot (harus berakhiran `bot`).
3. Salin **token** yang diberikan (format `123456789:AAH...`). **Jangan bagikan token ini.**

### 2. Dapatkan Telegram User ID Anda
- Chat **[@userinfobot](https://t.me/userinfobot)** → salin angka `Id` Anda, **atau**
- setelah bot jalan, kirim `/id` ke bot Anda (perintah ini tidak butuh whitelist) untuk melihat User ID & Chat ID.
- Jika ada lebih dari satu admin, pisahkan dengan koma: `ADMIN_IDS=111111111,222222222`.

### 3. Siapkan kode & virtualenv
```bash
# salin folder proyek ke VPS, misalnya ke /home/tama/tg-vps
cd /home/tama/tg-vps

sudo apt update
sudo apt install -y python3 python3-venv python3-pip

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```
> Jika Anda menjalankan sebagai root dan systemd memakai `/home/tama/tg-vps/.venv/bin/python`, perintah di atas cukup dijalankan sebagai user pemilik folder. Pastikan user `root` bisa membaca folder & `.env`.

### 4. Buat file `.env`
```bash
cp .env.example .env
nano .env
```
Wajib diisi:
```dotenv
BOT_TOKEN=123456789:AAH-token-anda
ADMIN_IDS=123456789
```
Lalu sesuaikan (opsional tapi disarankan):
```dotenv
TIMEZONE=Asia/Jakarta

# Service yang dipantau & yang boleh dikontrol (pisahkan koma)
MONITORED_SERVICES=ssh,nginx,postgresql
CONTROLLABLE_SERVICES=nginx
MONITORED_CONTAINERS=nginx,postgres
CONTROLLABLE_CONTAINERS=nginx

# Website yang dicek uptime + SSL
UPTIME_TARGETS=https://example.com,https://toko.example.com

# AI (provider utama NVIDIA; dapatkan API key di https://build.nvidia.com)
NVIDIA_API_KEY=nvapi-xxxxxxxx
```
Simpan file dengan aman:
```bash
chmod 600 .env
```

<details>
<summary><b>Daftar lengkap variabel .env</b></summary>

| Variabel | Default | Keterangan |
|---|---|---|
| `BOT_TOKEN` | — (wajib) | Token bot dari BotFather |
| `ADMIN_IDS` | — (wajib) | User ID admin, pisahkan koma |
| `TIMEZONE` | `Asia/Jakarta` | Timezone IANA awal (bisa diubah di `/settings`) |
| `DATA_DIR` / `LOG_DIR` | `data` / `logs` | Lokasi SQLite & log (relatif ke folder bot / absolut) |
| `MONITORED_SERVICES` | kosong | Unit systemd yang dipantau, pisahkan koma |
| `CONTROLLABLE_SERVICES` | kosong | Subset yang boleh start/stop/restart (otomatis ikut dipantau) |
| `MONITORED_CONTAINERS` | kosong | Nama container Docker yang dipantau |
| `CONTROLLABLE_CONTAINERS` | kosong | Subset yang boleh start/stop/restart (otomatis ikut dipantau) |
| `DOCKER_HOST` | default socket | Opsional, mis. `unix:///var/run/docker.sock` |
| `UPTIME_TARGETS` | kosong | URL `http(s)://...` dipisah koma |
| `UPTIME_CHECK_INTERVAL` | `300` | Detik (60–86400) |
| `METRIC_INTERVAL` | `60` | Detik (30–3600) |
| `METRIC_RETENTION_DAYS` | `7` | Hari (1–90) |
| `AI_ENABLED` | `true` | Matikan untuk menonaktifkan semua AI |
| `NVIDIA_API_KEY` | kosong | Provider utama NVIDIA NIM |
| `NVIDIA_MODEL` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | Model NVIDIA |
| `NVIDIA_BASE_URL` | `https://integrate.api.nvidia.com/v1` | Endpoint OpenAI-compatible |
| `NVIDIA_VISION` | `true` | Dukungan gambar |
| `GROQ_API_KEY` / `GROQ_MODEL` | kosong / `llama-3.3-70b-versatile` | Fallback 1 |
| `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` | kosong / `openai/gpt-4o-mini` | Fallback 2 |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | kosong / `gemini-2.5-flash` | Fallback 3 |
| `AI_TIMEOUT_SECONDS` | `60` | Timeout request AI (5–300) |
| `AI_MAX_OUTPUT_TOKENS` | `4096` | Token maksimum jawaban + reasoning (128–8192). Model reasoning (Nemotron) butuh ≥2048–4096 |
| `AI_HISTORY_MESSAGES` | `10` | Riwayat chat yang dikirim ulang (0–40) |
| `AI_LOG_MAX_LINES` | `80` | Baris log maksimum untuk analisis AI (10–300) |
| `AI_ALERT_ANALYSIS` | `true` | Analisis AI pada alert |
| `RATE_LIMIT_ACTIONS` / `RATE_LIMIT_WINDOW_SECONDS` | `15` / `30` | Rate limit aksi umum per admin |
| `RATE_LIMIT_AI` / `RATE_LIMIT_AI_WINDOW_SECONDS` | `6` / `60` | Rate limit permintaan AI per admin |

Fallback (`GROQ_API_KEY` dst.) hanya aktif bila API key-nya diisi. `*_VISION=false` membuat provider dilewati untuk pertanyaan bergambar.

</details>

### 5. Uji coba langsung
```bash
.venv/bin/python -m bot.main
```
Buka Telegram → kirim `/start` ke bot. Coba `/status`, `/settings`, `/ask kenapa CPU tinggi?`. Hentikan dengan `Ctrl+C`.

> Jika bot dijalankan sebagai root (disarankan untuk fitur lengkap), gunakan `sudo /home/tama/tg-vps/.venv/bin/python -m bot.main` saat uji coba.

### 6. Jalankan otomatis dengan systemd (root)
File `vps-monitor-bot.service` sudah disiapkan dengan `User=root` dan path `/home/tama/tg-vps`. Jika folder proyek Anda berbeda, sesuaikan `WorkingDirectory`, `EnvironmentFile`, dan `ExecStart`.

```bash
sudo cp /home/tama/tg-vps/vps-monitor-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vps-monitor-bot
sudo systemctl status vps-monitor-bot --no-pager
```
Lihat log:
```bash
sudo journalctl -u vps-monitor-bot -f
# atau: tail -f /home/tama/tg-vps/logs/bot.log
```
Restart setelah mengubah `.env`:
```bash
sudo systemctl restart vps-monitor-bot
```
Bot otomatis restart jika crash (`Restart=always`, `RestartSec=5`), menangani SIGTERM dengan rapi, dan PTB melakukan retry koneksi ke Telegram.

### 7. (Opsional) Docker
```bash
docker build -t vps-monitor-bot .
docker run -d --name vps-monitor-bot --restart always \
  --env-file .env \
  --network host \
  -v /home/tama/tg-vps/data:/app/data \
  -v /home/tama/tg-vps/logs:/app/logs \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  vps-monitor-bot
```
> ⚠️ Di dalam container, systemd/journalctl/SSH log host tidak tersedia sehingga menu service, keamanan, dan kontrol systemd tidak berfungsi penuh. Untuk pemantauan VPS lengkap, gunakan **systemd di host** (langkah 6).

---

## 📋 Daftar Perintah

| Perintah | Fungsi |
|---|---|
| `/start`, `/menu` | Menu utama dengan tombol inline |
| `/help` | Bantuan & daftar perintah |
| `/id` | Tampilkan User ID & Chat ID (untuk setup `ADMIN_IDS`) |
| `/status` | Dashboard ringkas VPS |
| `/cpu` | Detail CPU, per core, suhu, load, top 5 proses |
| `/ram` | RAM, swap, top 5 proses |
| `/disk` | Partisi, inode, I/O |
| `/network` | Kecepatan realtime, total traffic, koneksi & port listening |
| `/services` | Status service systemd (detail, log, AI, kontrol) |
| `/docker` | Container Docker (detail, stats, log, AI, image, disk, kontrol) |
| `/security` | Login SSH terakhir, login gagal, user aktif |
| `/uptime` | Cek website target & SSL |
| `/suhu` | Suhu CPU & kecepatan fan (bila sensor tersedia) |
| `/proses` | Top proses berdasarkan CPU & RAM |
| `/grafik` | Grafik tren CPU/RAM 1 jam / 24 jam / 7 hari |
| `/ask <pertanyaan>` | Tanya AI sekali jalan |
| `/chat` | Masuk mode chat AI (teks, gambar, file log, PDF) |
| `/schedule` | Kelola jadwal custom: tambah lewat AI (berulang/sekali jalan, semua preset) atau setup manual, lihat & hapus |
| `/settings` | Pengaturan threshold, laporan, timezone, dll. |
| `/stop`, `/batal`, `/cancel` | Keluar mode chat / batalkan input / batalkan wizard |

Tombol **🤖 Analisis AI** tersedia di dashboard, dan **🤖 Analisis Log AI** di detail service & container.

---

## 🧠 Catatan AI

- Endpoint memakai format **OpenAI Chat Completions** (`POST {base_url}/chat/completions`).
- AI selalu diberi **snapshot VPS real-time** (CPU, RAM, disk, load, suhu, service, container, uptime terakhir) di system prompt sehingga jawaban tetap akurat meski model tidak mendukung tool calling.
- Bila model mendukung tools, AI dapat memanggil tool read-only untuk data lebih dalam (log, port, riwayat metrik, dll.). Bila provider menolak parameter `tools` (HTTP 400/422), klien otomatis mengulang tanpa tools dan menandai provider tersebut.
- Jika provider utama error/timeout/limit, permintaan otomatis dicoba ke provider fallback berikutnya yang API key-nya terisi.
- Model default `nvidia/nemotron-3.5-super-vl-120b-a12b` terkonfirmasi ada di daftar model NVIDIA NIM; bila suatu saat berubah, ganti lewat `NVIDIA_MODEL`.
- Model reasoning (Nemotron) memakai sebagian `max_tokens` untuk proses berpikir sebelum menulis jawaban. Klien AI otomatis mendeteksi ini: anggaran token dinaikkan minimal 4096 (maks. 8192) untuk model reasoning, dan bila jawaban tetap kosong karena kehabisan token (`finish_reason=length`), permintaan diulang otomatis dengan anggaran lebih besar. Jika putaran tool mencapai batas, putaran terakhir memaksa jawaban tanpa tools.
- Riwayat chat disimpan per admin di SQLite (maks. 40 pesan; yang dikirim ke model dibatasi `AI_HISTORY_MESSAGES`). Media tidak disimpan, hanya placeholder `[gambar]` / `[file: nama]`.
- Gambar diperkecil (maks. 1568 px, JPEG) dan dikirim sebagai data URI `image_url`; file teks dipotong ±12.000 karakter dan disensor; PDF teks diekstrak maks. 20 halaman.

---

## 🧪 Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```
Test mencakup formatting & `split_html`, redaksi secret, validasi `.env`, rate limiter, aksi tertunda, SQLite, validasi cron, klien AI (fallback, tool loop, retry tanpa tools, filter vision) memakai `httpx.MockTransport`, media (gambar/PDF/teks), renderer, grafik, snapshot konteks, serta perencana jadwal AI (parser JSON, klarifikasi, validasi cron/perintah, jadwal sekali jalan, alias perintah, multi-perintah digabung, fallback manual, dan simpan via tombol), monitor sensor, dan migrasi kolom `once_at`.

---

## 🔧 Troubleshooting

| Gejala | Solusi |
|---|---|
| `Konfigurasi tidak valid: BOT_TOKEN belum diisi` | Isi `BOT_TOKEN` & `ADMIN_IDS` di `.env` |
| Bot diam saja / `⛔ Maaf, Anda tidak diizinkan` | Pastikan User ID Anda ada di `ADMIN_IDS`, lalu restart bot. Cek ID lewat `/id` atau `@userinfobot` |
| `Conflict: terminated by other getUpdates` | Ada instance bot lain dengan token sama yang berjalan. Matikan salah satu |
| Menu Service kosong | Isi `MONITORED_SERVICES` di `.env` lalu restart. Di dalam container systemd tidak tersedia |
| Docker tidak dapat dihubungi | Pastikan Docker daemon jalan & bot punya akses socket (root). Cek `DOCKER_HOST` |
| AI belum dikonfigurasi | Isi minimal satu API key (mis. `NVIDIA_API_KEY`) di `.env` lalu restart. Menu monitoring tetap jalan tanpa AI |
| Jawaban AI "Semua provider AI gagal dihubungi" | Cek API key/kuota/koneksi; lihat `logs/bot.log`. Fallback akan dicoba otomatis bila key-nya diisi |
| Tambah jadwal via AI malah membuka setup manual | AI belum dikonfigurasi, error/timeout, atau balasannya tidak valid; ikuti wizard manual atau coba lagi lewat `/schedule`. Detail ada di `logs/bot.log` |
| Grafik kosong setelah instal | Data metrik terkumpul tiap menit; tunggu beberapa menit |
| Error timezone / font matplotlib | Pastikan paket `tzdata` terpasang (sudah ada di requirements). `MPLCONFIGDIR` otomatis diarahkan ke cache yang bisa ditulis |

---

## 🛡️ Prinsip Keamanan Singkat

1. **Whitelist dulu, akses kemudian** — hanya `ADMIN_IDS` yang dilayani.
2. **Tanpa shell** — semua perintah sistem memakai daftar argumen tetap; input pengguna tidak pernah masuk ke shell.
3. **Whitelist kontrol** — `systemctl`/Docker hanya untuk nama yang ada di `CONTROLLABLE_*`.
4. **Konfirmasi eksplisit** — aksi berbahaya butuh token sekali pakai dari tombol ✅ Ya / ❌ Batal milik admin yang sama.
5. **Jejak audit** — aksi, perubahan setting, dan akses ditolak tercatat di tabel `audit_log`.
6. **Rahasia tetap rahasia** — semua output/log/file diredaksi sebelum keluar; API key hanya dari `.env`.

Selamat memantau VPS Anda! 🚀
