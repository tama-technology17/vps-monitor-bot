"""Test renderer murni (dataclass monitor → HTML Telegram)."""

from __future__ import annotations

from zoneinfo import ZoneInfo

from bot.monitors.cpu import CpuInfo, ProcInfo
from bot.monitors.disk import DiskInfo, PartitionInfo
from bot.monitors.docker import ContainerInfo, ContainerStats, DockerDisk, DockerImage
from bot.monitors.memory import MemoryInfo
from bot.monitors.network import ListeningPort, NetworkInfo
from bot.monitors.security import SecurityInfo
from bot.monitors.services import ServiceStatus
from bot.monitors.sensors import FanReading, SensorInfo, TempReading
from bot.monitors.uptime import UptimeResult
from bot.utils import renderers

TZ = ZoneInfo("Asia/Jakarta")


def test_render_dashboard_escapes_and_bars():
    cpu = CpuInfo(percent=42.5, load=(0.5, 0.4, 0.3), temp_c=55.0, cores=4, uptime_seconds=90061)
    mem = MemoryInfo(total=8 * 1024**3, available=4 * 1024**3, used=4 * 1024**3, free=1 * 1024**3, cached=2 * 1024**3, buffers=1 * 1024**3, percent=50.0, swap_total=2 * 1024**3, swap_used=0, swap_free=2 * 1024**3, swap_percent=0.0)
    disk = DiskInfo(partitions=[PartitionInfo("/dev/sda1", "/", "ext4", 100 * 1024**3, 95 * 1024**3, 5 * 1024**3, 95.0)])
    text = renderers.render_dashboard(cpu=cpu, mem=mem, disk=disk, hostname="vps-<1>&", tz=TZ)
    assert "Dashboard VPS" in text
    assert "vps-&lt;1&gt;&amp;" in text
    assert "▰" in text and "▱" in text
    assert "42.5%" in text and "95.0%" in text
    assert "1 hari 1 jam" in text
    assert "55.0°C" in text
    assert "Diperbarui" in text


def test_render_cpu_and_memory():
    procs = [ProcInfo(pid=123, name="nginx", user="www-data", cpu=12.5, mem=3.2, rss=1024 * 1024)]
    cpu = CpuInfo(percent=50.0, per_core=[10.0, 90.0], load=(1.0, 0.8, 0.5), freq_mhz=2400.0, temp_c=72.0, temp_label="coretemp:Package", cores=2, procs=procs, uptime_seconds=100)
    text = renderers.render_cpu(cpu, TZ)
    assert "Detail CPU" in text
    assert "C0" in text and "C1" in text
    assert "2400 MHz" in text and "72.0°C" in text
    assert "nginx" in text and "12.5%" in text
    no_temp = CpuInfo(percent=5.0, cores=1)
    assert "tidak tersedia" in renderers.render_cpu(no_temp, TZ)

    mem = MemoryInfo(total=1000, available=400, used=600, free=100, cached=200, buffers=100, percent=60.0, swap_total=500, swap_used=50, swap_free=450, swap_percent=10.0, top_procs=procs)
    text = renderers.render_memory(mem, TZ)
    assert "RAM" in text and "Swap" in text
    assert "Top 5 proses" in text
    assert "nginx" in text


def test_render_sensors_and_processes():
    info = SensorInfo(
        temps=[
            TempReading(chip="coretemp", label="Package id 0", current_c=65.4),
            TempReading(chip="coretemp", label="Core 0", current_c=92.0),
        ],
        fans=[FanReading(chip="it87", label="fan1", rpm=1450)],
    )
    text = renderers.render_sensors(info, TZ)
    assert "Suhu" in text and "Fan" in text
    assert "Package id 0" in text and "65.4°C" in text
    assert "92.0°C" in text
    assert "fan1" in text and "1450 RPM" in text
    empty = renderers.render_sensors(SensorInfo(), TZ)
    assert "tidak tersedia" in empty.lower()

    procs = [ProcInfo(pid=42, name="python", user="root", cpu=33.3, mem=5.5, rss=2 * 1024**2)]
    cpu = CpuInfo(percent=40.0, load=(1.0, 0.8, 0.5), procs=procs, cores=2)
    mem = MemoryInfo(1000, 400, 600, 100, 200, 100, 60.0, top_procs=procs)
    text = renderers.render_processes(cpu, mem, TZ)
    assert "Top Proses" in text
    assert "python" in text and "33.3%" in text
    assert "Top CPU" in text and "Top RAM" in text
    assert "Diperbarui" in text


def test_render_disk_network():
    disk = DiskInfo(
        partitions=[PartitionInfo("/dev/sda1", "/", "ext4", 1000, 800, 200, 80.0, inode_total=1000, inode_used=120, inode_percent=12.0)],
        read_bytes=1024, write_bytes=2048, read_rate=100.0, write_rate=200.0, io_supported=True,
    )
    text = renderers.render_disk(disk, TZ)
    assert "Detail Disk" in text
    assert "/dev/sda1" in text and "Inode" in text and "12.0%" in text
    assert "I/O Disk" in text
    assert "tidak tersedia" in renderers.render_disk(DiskInfo(io_supported=False), TZ)

    net = NetworkInfo(
        bytes_sent=1024, bytes_recv=2048, up_rate=512.0, down_rate=1024.0, active_conns=3,
        listening=[ListeningPort("tcp", "0.0.0.0:22", 100, "sshd")],
    )
    text = renderers.render_network(net, TZ)
    assert "Network" in text
    assert "512 B/s" in text and "1.0 KB/s" in text
    assert "Koneksi aktif" in text and "sshd" in text
    denied = NetworkInfo(bytes_sent=0, bytes_recv=0, up_rate=0.0, down_rate=0.0, connections_ok=False)
    assert "perlu akses root" in renderers.render_network(denied, TZ)


def test_render_services_and_logs():
    statuses = [
        ServiceStatus(name="nginx", active="active", sub="running", load_state="loaded", unit_file_state="enabled", main_pid=123, memory=10 * 1024 * 1024, since="Mon", description="Web server"),
        ServiceStatus(name="bad<svc>", active="failed", sub="failed", load_state="loaded", unit_file_state="disabled"),
    ]
    text = renderers.render_services(statuses, ["nginx"], TZ)
    assert "Service Systemd" in text
    assert "🟢" in text and "🔴" in text
    assert "bad&lt;svc&gt;" in text
    assert "Belum ada service" in renderers.render_services([], [], TZ)

    detail = renderers.render_service_detail(statuses[0], True, TZ)
    assert "Service: nginx" in detail and "boleh dikontrol" in detail and "10.0 MB" in detail
    detail2 = renderers.render_service_detail(statuses[1], False, TZ)
    assert "hanya dipantau" in detail2

    logs = renderers.render_service_logs("nginx", "<script>alert(1)</script>\nline2", TZ)
    assert "&lt;script&gt;" in logs and "<script>" not in logs
    assert "(log kosong)" in renderers.render_service_logs("nginx", "", TZ)
    big = renderers.render_service_logs("nginx", "x" * 5000, TZ)
    assert "hanya bagian akhir" in big


def test_render_docker():
    containers = [
        ContainerInfo(name="web", id="abc123", image="nginx:latest", state="running", status="running", uptime_seconds=3600, ports="80→80/tcp"),
        ContainerInfo(name="db", state="exited", status="exited"),
        ContainerInfo(name="missing", state="missing"),
    ]
    text = renderers.render_containers(containers, TZ)
    assert "Container Docker" in text
    assert "web" in text and "nginx:latest" in text and "1 jam 0 mnt" in text
    assert "tidak ditemukan" in text
    assert "Belum ada container" in renderers.render_containers([], TZ)

    stats = ContainerStats(running=True, cpu_percent=12.5, mem_usage=50 * 1024**2, mem_limit=512 * 1024**2, mem_percent=9.8)
    detail = renderers.render_container_detail(containers[0], stats, True, TZ)
    assert "Container: web" in detail
    assert "12.50%" in detail and "50.0 MB" in detail
    assert "boleh dikontrol" in detail
    detail_stopped = renderers.render_container_detail(containers[1], None, False, TZ)
    assert "hanya dipantau" in detail_stopped and "hanya tersedia saat container berjalan" in detail_stopped
    assert "tidak ditemukan" in renderers.render_container_detail(containers[2], None, False, TZ)

    logs = renderers.render_container_logs("web", "<b>error</b>", TZ)
    assert "&lt;b&gt;error&lt;/b&gt;" in logs

    images = [DockerImage(id="abc123def456", tags=["docker.io/library/nginx:latest"], size=100 * 1024**2, created="2026-01-01T00:00:00")]
    itext = renderers.render_docker_images(images, TZ)
    assert "Image Docker" in itext and "nginx:latest" in itext and "100.0 MB" in itext
    assert "Belum ada image" in renderers.render_docker_images([], TZ)

    disk = DockerDisk(images_size=100, containers_size=20, volumes_size=10, build_cache_size=5, image_count=2, container_count=3, volume_count=1)
    dtext = renderers.render_docker_disk(disk, TZ)
    assert "Total" in dtext and "Images (2)" in dtext and "Volume (1)" in dtext


def test_render_security_and_uptime():
    info = SecurityInfo(
        last_logins=["admin pts/0 2026-01-01 <ok>"],
        failed_logins=["Failed password for root"],
        current_users=["admin pts/0"],
        notes=["catatan <x>"],
        failed_source="journalctl",
    )
    text = renderers.render_security(info, TZ)
    assert "Keamanan" in text
    assert "&lt;ok&gt;" in text and "catatan &lt;x&gt;" in text
    assert "journalctl" in text
    empty = renderers.render_security(SecurityInfo(), TZ)
    assert "tidak ada data" in empty

    results = [
        UptimeResult(url="https://ok.test", ok=True, status_code=200, response_ms=123.4, ssl_days=45),
        UptimeResult(url="https://soon.test", ok=True, status_code=200, response_ms=80.0, ssl_days=5),
        UptimeResult(url="https://expired.test", ok=True, status_code=200, response_ms=50.0, ssl_days=-2),
        UptimeResult(url="https://down.test", ok=False, error="timeout <x>"),
        UptimeResult(url="http://plain.test", ok=True, status_code=301, response_ms=10.0),
    ]
    text = renderers.render_uptime(results, TZ)
    assert "berlaku 45 hari" in text
    assert "segera perbarui" in text
    assert "kedaluwarsa 2 hari lalu" in text
    assert "timeout &lt;x&gt;" in text
    assert "bukan HTTPS" in text
    assert "Belum ada target uptime" in renderers.render_uptime([], TZ)


def test_render_chart_caption():
    rows = [{"ts": 1000.0, "cpu": 10.0, "ram": 20.0}, {"ts": 1060.0, "cpu": 30.0, "ram": 25.0}]
    text = renderers.render_chart_caption("cpu", "24 jam", rows, TZ)
    assert "Tren CPU" in text
    assert "Rata-rata: 20.0%" in text and "Puncak: 30.0%" in text
    empty = renderers.render_chart_caption("mem", "1 jam", [], TZ)
    assert "Belum ada data" in empty
