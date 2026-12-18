"""Persiapan media untuk AI multimodal: gambar, PDF, dan file teks/log."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import PurePath

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader

from bot.utils.formatting import redact

MAX_TEXT_CHARS = 12000
MAX_PDF_PAGES = 20
MAX_IMAGE_DIM = 1568
MAX_IMAGE_BYTES = 3_000_000

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
TEXT_EXTENSIONS = {
    ".txt", ".log", ".json", ".yaml", ".yml", ".conf", ".cfg", ".ini", ".env", ".md", ".csv",
    ".xml", ".sh", ".py", ".service", ".toml", ".sql", ".html", ".htm", ".js", ".ts", ".css",
}
TEXT_MIME_PREFIXES = ("text/",)
TEXT_MIME_EXACT = {"application/json", "application/xml", "application/x-yaml", "application/yaml", "application/x-sh"}


class MediaError(ValueError):
    """Media tidak didukung atau gagal diproses."""


def classify_document(filename: str | None, mime: str | None) -> str:
    """Kembalikan 'image', 'pdf', 'text', atau 'unsupported'."""
    suffix = PurePath(filename or "").suffix.lower()
    mime_l = (mime or "").lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix == ".pdf" or mime_l == "application/pdf":
        return "pdf"
    if suffix in TEXT_EXTENSIONS or mime_l.startswith(TEXT_MIME_PREFIXES) or mime_l in TEXT_MIME_EXACT:
        return "text"
    if mime_l.startswith("image/"):
        return "image"
    return "unsupported"


def build_image_part(data: bytes, max_dim: int = MAX_IMAGE_DIM, max_bytes: int = MAX_IMAGE_BYTES) -> dict:
    """Perkecil gambar dan ubah ke JPEG base64 data URI untuk content part image_url."""
    if not data:
        raise MediaError("File gambar kosong.")
    try:
        with Image.open(BytesIO(data)) as opened:
            img = ImageOps.exif_transpose(opened)
            if img.mode in ("RGBA", "LA"):
                background = Image.new("RGB", img.size, (255, 255, 255))
                alpha = img.split()[-1]
                background.paste(img, mask=alpha)
                img = background
            else:
                img = img.convert("RGB")
            img.thumbnail((max_dim, max_dim))
            jpeg = _encode_jpeg(img, max_bytes)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise MediaError("Gambar tidak dapat dibaca atau formatnya tidak didukung.") from exc
    encoded = base64.b64encode(jpeg).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def _encode_jpeg(img: Image.Image, max_bytes: int) -> bytes:
    current = img
    for _ in range(4):
        for quality in (85, 75, 65, 55):
            buffer = BytesIO()
            current.save(buffer, format="JPEG", quality=quality, optimize=True)
            data = buffer.getvalue()
            if len(data) <= max_bytes:
                return data
        # masih terlalu besar: perkecil dimensi lalu coba kualitas lagi
        new_size = (max(64, int(current.width * 0.75)), max(64, int(current.height * 0.75)))
        current = current.resize(new_size, Image.LANCZOS)
    buffer = BytesIO()
    current.save(buffer, format="JPEG", quality=50, optimize=True)
    return buffer.getvalue()


def extract_pdf_text(data: bytes, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Ekstrak teks dari PDF (maks 20 halaman). String kosong berarti PDF hasil scan."""
    if not data:
        raise MediaError("File PDF kosong.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            try:
                if reader.decrypt("") == 0:
                    raise MediaError("PDF terenkripsi dan tidak bisa dibuka.")
            except MediaError:
                raise
            except Exception as exc:
                raise MediaError("PDF terenkripsi dan tidak bisa dibuka.") from exc
        chunks: list[str] = []
        total_pages = len(reader.pages)
        for idx, page in enumerate(reader.pages[:MAX_PDF_PAGES]):
            try:
                text = (page.extract_text() or "").strip()
            except Exception:
                text = ""
            if text:
                chunks.append(f"--- Halaman {idx + 1} ---\n{text}")
        if total_pages > MAX_PDF_PAGES:
            chunks.append(f"... (hanya {MAX_PDF_PAGES} dari {total_pages} halaman yang dibaca)")
        return "\n\n".join(chunks)[:max_chars].strip()
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError("PDF rusak atau tidak dapat dibaca.") from exc


def decode_text_file(data: bytes, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Decode file teks/log, sensor secret, lalu potong sesuai batas."""
    if not data:
        raise MediaError("File kosong.")
    text = data.decode("utf-8", "replace").replace("\x00", "")
    text = redact(text)
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... (dipotong, total {len(text)} karakter)"
    return text
