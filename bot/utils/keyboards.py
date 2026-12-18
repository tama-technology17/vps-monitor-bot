"""Pembangun inline keyboard. Callback data dijaga pendek (<= 64 byte)."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import Settings

# ---------- menu utama ----------

def main_menu_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📊 Dashboard", callback_data="nav:status"), InlineKeyboardButton("🖥️ CPU", callback_data="nav:cpu")],
        [InlineKeyboardButton("🧠 RAM & Swap", callback_data="nav:mem"), InlineKeyboardButton("💾 Disk", callback_data="nav:disk")],
        [InlineKeyboardButton("🌐 Network", callback_data="nav:net"), InlineKeyboardButton("⚙️ Service", callback_data="nav:svc")],
        [InlineKeyboardButton("🐳 Docker", callback_data="nav:docker"), InlineKeyboardButton("🔐 Keamanan", callback_data="nav:sec")],
        [InlineKeyboardButton("🛰️ Uptime & SSL", callback_data="nav:uptime"), InlineKeyboardButton("📈 Grafik", callback_data="nav:chart")],
        [InlineKeyboardButton("🤖 Analisis AI", callback_data="nav:ai"), InlineKeyboardButton("💬 Chat dengan AI", callback_data="nav:chat")],
        [InlineKeyboardButton("🗓️ Jadwal", callback_data="nav:schedule"), InlineKeyboardButton("⚙️ Pengaturan", callback_data="nav:settings")],
        [InlineKeyboardButton("❓ Bantuan", callback_data="nav:help")],
    ]
    return InlineKeyboardMarkup(rows)


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")]])


# ---------- dashboard & monitor ----------

def dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Refresh", callback_data="nav:status"), InlineKeyboardButton("🤖 Analisis AI", callback_data="nav:ai")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ])


def refresh_back_keyboard(refresh_cb: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Refresh", callback_data=refresh_cb), InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ])


def charts_menu_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("🖥️ CPU 1 jam", callback_data="chart:cpu:1h"),
            InlineKeyboardButton("CPU 24 jam", callback_data="chart:cpu:24h"),
            InlineKeyboardButton("CPU 7 hari", callback_data="chart:cpu:7d"),
        ],
        [
            InlineKeyboardButton("🧠 RAM 1 jam", callback_data="chart:mem:1h"),
            InlineKeyboardButton("RAM 24 jam", callback_data="chart:mem:24h"),
            InlineKeyboardButton("RAM 7 hari", callback_data="chart:mem:7d"),
        ],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ]
    return InlineKeyboardMarkup(rows)


def chart_keyboard(kind: str, active_range: str) -> InlineKeyboardMarkup:
    def label(text: str, rng: str) -> str:
        return f"✅ {text}" if rng == active_range else text

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(label("1 jam", "1h"), callback_data=f"chart:{kind}:1h"),
            InlineKeyboardButton(label("24 jam", "24h"), callback_data=f"chart:{kind}:24h"),
            InlineKeyboardButton(label("7 hari", "7d"), callback_data=f"chart:{kind}:7d"),
        ],
        [InlineKeyboardButton("✖️ Tutup Grafik", callback_data="chart:close")],
    ])


# ---------- service & docker ----------

def services_list_keyboard(settings: Settings) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    current: list[InlineKeyboardButton] = []
    for idx, name in enumerate(settings.monitored_services):
        current.append(InlineKeyboardButton(name, callback_data=f"svc:d:{idx}"))
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    rows.append([InlineKeyboardButton("🔄 Refresh", callback_data="svc:list"), InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")])
    return InlineKeyboardMarkup(rows)


def service_detail_keyboard(settings: Settings, idx: int) -> InlineKeyboardMarkup:
    name = settings.monitored_services[idx]
    rows: list[list[InlineKeyboardButton]] = []
    if name in settings.controllable_services:
        rows.append([
            InlineKeyboardButton("▶️ Start", callback_data=f"svc:ask:start:{idx}"),
            InlineKeyboardButton("⏹️ Stop", callback_data=f"svc:ask:stop:{idx}"),
            InlineKeyboardButton("🔄 Restart", callback_data=f"svc:ask:restart:{idx}"),
        ])
    rows.append([
        InlineKeyboardButton("📜 Log 30", callback_data=f"svc:log:{idx}"),
        InlineKeyboardButton("🤖 Analisis Log AI", callback_data=f"svc:ai:{idx}"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 Refresh", callback_data=f"svc:d:{idx}"),
        InlineKeyboardButton("⬅️ Daftar Service", callback_data="svc:list"),
    ])
    return InlineKeyboardMarkup(rows)


def log_keyboard(reload_cb: str, ai_cb: str, back_cb: str, back_label: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Muat Ulang", callback_data=reload_cb), InlineKeyboardButton("🤖 Analisis Log AI", callback_data=ai_cb)],
        [InlineKeyboardButton(back_label, callback_data=back_cb)],
    ])


def containers_list_keyboard(settings: Settings) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    current: list[InlineKeyboardButton] = []
    for idx, name in enumerate(settings.monitored_containers):
        current.append(InlineKeyboardButton(name, callback_data=f"dk:d:{idx}"))
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    rows.append([
        InlineKeyboardButton("🔄 Refresh", callback_data="dk:list"),
        InlineKeyboardButton("🖼️ Images", callback_data="dk:images"),
        InlineKeyboardButton("💽 Disk", callback_data="dk:df"),
    ])
    rows.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")])
    return InlineKeyboardMarkup(rows)


def container_detail_keyboard(settings: Settings, idx: int) -> InlineKeyboardMarkup:
    name = settings.monitored_containers[idx]
    rows: list[list[InlineKeyboardButton]] = []
    if name in settings.controllable_containers:
        rows.append([
            InlineKeyboardButton("▶️ Start", callback_data=f"dk:ask:start:{idx}"),
            InlineKeyboardButton("⏹️ Stop", callback_data=f"dk:ask:stop:{idx}"),
            InlineKeyboardButton("🔄 Restart", callback_data=f"dk:ask:restart:{idx}"),
        ])
    rows.append([
        InlineKeyboardButton("📜 Log 30", callback_data=f"dk:log:{idx}"),
        InlineKeyboardButton("🤖 Analisis Log AI", callback_data=f"dk:ai:{idx}"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 Refresh", callback_data=f"dk:d:{idx}"),
        InlineKeyboardButton("⬅️ Daftar Container", callback_data="dk:list"),
    ])
    return InlineKeyboardMarkup(rows)


# ---------- konfirmasi ----------

def confirm_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Ya, lanjutkan", callback_data=f"act:y:{token}"), InlineKeyboardButton("❌ Batal", callback_data=f"act:n:{token}")],
    ])


def confirm_result_keyboard(back_cb: str, back_label: str = "⬅️ Kembali") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(back_label, callback_data=back_cb)], [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")]])


# ---------- pengaturan ----------

def settings_keyboard(values: dict[str, str]) -> InlineKeyboardMarkup:
    def flag(key: str) -> str:
        return "✅" if values.get(key, "1") == "1" else "❌"

    rows = [
        [
            InlineKeyboardButton(f"🔔 Alert {flag('alerts_enabled')}", callback_data="set:t:alerts_enabled"),
            InlineKeyboardButton(f"📰 Laporan {flag('report_enabled')}", callback_data="set:t:report_enabled"),
            InlineKeyboardButton(f"🤖 AI Alert {flag('alert_ai_analysis')}", callback_data="set:t:alert_ai_analysis"),
        ],
        [
            InlineKeyboardButton("🌡️ CPU", callback_data="set:e:threshold_cpu"),
            InlineKeyboardButton("🧠 RAM", callback_data="set:e:threshold_ram"),
            InlineKeyboardButton("💾 Disk", callback_data="set:e:threshold_disk"),
            InlineKeyboardButton("♨️ Suhu", callback_data="set:e:threshold_temp"),
        ],
        [
            InlineKeyboardButton("🕖 Jam Laporan", callback_data="set:e:report_hour"),
            InlineKeyboardButton("🌍 Timezone", callback_data="set:e:timezone"),
        ],
        [
            InlineKeyboardButton("🗄️ Retensi Metrik", callback_data="set:e:metric_retention_days"),
            InlineKeyboardButton("⏳ Cooldown Alert", callback_data="set:e:alert_cooldown_minutes"),
        ],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ]
    return InlineKeyboardMarkup(rows)


def timezone_keyboard() -> InlineKeyboardMarkup:
    zones = ["Asia/Jakarta", "Asia/Makassar", "Asia/Jayapura", "Asia/Singapore", "UTC"]
    rows = [
        [InlineKeyboardButton(zones[0], callback_data=f"set:z:{zones[0]}"), InlineKeyboardButton(zones[1], callback_data=f"set:z:{zones[1]}")],
        [InlineKeyboardButton(zones[2], callback_data=f"set:z:{zones[2]}"), InlineKeyboardButton(zones[3], callback_data=f"set:z:{zones[3]}")],
        [InlineKeyboardButton(zones[4], callback_data=f"set:z:{zones[4]}"), InlineKeyboardButton("🌍 Zona lain (ketik)", callback_data="set:z:custom")],
        [InlineKeyboardButton("⬅️ Kembali ke Pengaturan", callback_data="set:menu")],
    ]
    return InlineKeyboardMarkup(rows)


def input_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Batal", callback_data="set:menu")]])


# ---------- jadwal ----------

CRON_PRESETS: list[tuple[str, str]] = [
    ("Tiap jam (menit 0)", "0 * * * *"),
    ("Tiap hari 08:00", "0 8 * * *"),
    ("Tiap hari 20:00", "0 20 * * *"),
    ("Tiap Senin 09:00", "0 9 * * mon"),
    ("Tiap 15 menit", "*/15 * * * *"),
]


def schedule_menu_keyboard(schedules: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton("🤖 Tambah dengan AI", callback_data="sch:ai:start")],
        [InlineKeyboardButton("🛠️ Setup Manual", callback_data="sch:add")],
    ]
    current: list[InlineKeyboardButton] = []
    for schedule_id, name in schedules:
        current.append(InlineKeyboardButton(f"🗑️ {name}", callback_data=f"sch:askdel:{schedule_id}"))
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    rows.append([InlineKeyboardButton("🔄 Refresh", callback_data="sch:list"), InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")])
    return InlineKeyboardMarkup(rows)


def cron_presets_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(label, callback_data=f"sch:cron:{idx}")] for idx, (label, _) in enumerate(CRON_PRESETS)]
    rows.append([InlineKeyboardButton("❌ Batal", callback_data="sch:cancel")])
    return InlineKeyboardMarkup(rows)


def schedule_command_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📊 /status", callback_data="sch:cmd:status"), InlineKeyboardButton("🖥️ /cpu", callback_data="sch:cmd:cpu")],
        [InlineKeyboardButton("🧠 /ram", callback_data="sch:cmd:ram"), InlineKeyboardButton("💾 /disk", callback_data="sch:cmd:disk")],
        [InlineKeyboardButton("🌐 /network", callback_data="sch:cmd:network"), InlineKeyboardButton("⚙️ /services", callback_data="sch:cmd:services")],
        [InlineKeyboardButton("🐳 /docker", callback_data="sch:cmd:docker"), InlineKeyboardButton("🔐 /security", callback_data="sch:cmd:security")],
        [InlineKeyboardButton("🛰️ /uptime", callback_data="sch:cmd:uptime"), InlineKeyboardButton("🌡️ /suhu", callback_data="sch:cmd:suhu")],
        [InlineKeyboardButton("⚙️ /proses", callback_data="sch:cmd:proses"), InlineKeyboardButton("❌ Batal", callback_data="sch:cancel")],
    ]
    return InlineKeyboardMarkup(rows)


def schedule_ai_session_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛠️ Setup Manual", callback_data="sch:ai:manual")],
        [InlineKeyboardButton("❌ Batal", callback_data="sch:cancel")],
    ])


def schedule_ai_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Simpan", callback_data="sch:ai:save")],
        [InlineKeyboardButton("✏️ Ubah", callback_data="sch:ai:edit"), InlineKeyboardButton("🛠️ Setup Manual", callback_data="sch:ai:manual")],
        [InlineKeyboardButton("❌ Batal", callback_data="sch:cancel")],
    ])


# ---------- AI ----------

def chat_mode_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 Analisis VPS", callback_data="nav:ai"), InlineKeyboardButton("🧹 Hapus Riwayat", callback_data="ai:clear")],
        [InlineKeyboardButton("❌ Keluar dari Chat", callback_data="ai:stop")],
    ])


def ai_result_keyboard(refresh_cb: str, back_cb: str = "nav:status", back_label: str = "⬅️ Dashboard") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Analisis Ulang", callback_data=refresh_cb), InlineKeyboardButton(back_label, callback_data=back_cb)],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ])


def chat_start_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 Mulai Chat dengan AI", callback_data="nav:chat")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
    ])


def help_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")]])
