# Dockerfile opsional untuk menjalankan VPS Monitor Bot di dalam container.
#
# Catatan: menjalankan bot di dalam container membatasi apa yang bisa dipantau
# (systemd/journalctl/SSH log host tidak terlihat, dan kontrol service systemd
# tidak tersedia). Untuk pemantauan VPS penuh, gunakan instalasi systemd (lihat README).
# Container ini cocok untuk mode monitoring metrik host + Docker lewat socket.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    TZ=Asia/Jakarta

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot
RUN mkdir -p /app/data /app/logs

VOLUME ["/app/data", "/app/logs"]

CMD ["python", "-m", "bot.main"]
