"""Test persiapan media AI: gambar, PDF, file teks."""

from __future__ import annotations

import base64
from io import BytesIO

import pytest
from PIL import Image
from pypdf import PdfWriter

from bot.ai import media


def _png(size=(400, 300), mode="RGBA") -> bytes:
    img = Image.new(mode, size, (255, 0, 0, 128) if mode == "RGBA" else (10, 20, 30))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _minimal_pdf(text: str = "Hello VPS") -> bytes:
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode(),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


@pytest.mark.parametrize(
    ("filename", "mime", "expected"),
    [
        ("foto.JPG", None, "image"),
        ("x.png", "application/octet-stream", "image"),
        ("laporan.pdf", None, "pdf"),
        ("tanpa-ext", "application/pdf", "pdf"),
        ("server.log", None, "text"),
        ("config.yaml", None, "text"),
        ("data.txt", "text/plain", "text"),
        ("unknown.blob", "text/csv", "text"),
        ("foto.bin", "image/webp", "image"),
        ("archive.zip", "application/zip", "unsupported"),
        (None, None, "unsupported"),
        ("script.sh", None, "text"),
    ],
)
def test_classify_document(filename, mime, expected):
    assert media.classify_document(filename, mime) == expected


def test_build_image_part_resizes_and_encodes_jpeg():
    part = media.build_image_part(_png((2000, 1000)))
    assert part["type"] == "image_url"
    url = part["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    assert raw[:3] == b"\xff\xd8\xff"  # magic JPEG
    with Image.open(BytesIO(raw)) as img:
        assert img.format == "JPEG"
        assert img.mode == "RGB"
        assert max(img.size) <= media.MAX_IMAGE_DIM


def test_build_image_part_rejects_bad_data():
    with pytest.raises(media.MediaError):
        media.build_image_part(b"")
    with pytest.raises(media.MediaError):
        media.build_image_part(b"bukan gambar sama sekali")


def test_extract_pdf_text_from_text_pdf():
    text = media.extract_pdf_text(_minimal_pdf("Hello VPS Monitor"))
    assert "Hello VPS Monitor" in text
    assert "Halaman 1" in text


def test_extract_pdf_text_blank_pdf_returns_empty():
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    assert media.extract_pdf_text(buf.getvalue()) == ""


def test_extract_pdf_text_invalid():
    with pytest.raises(media.MediaError):
        media.extract_pdf_text(b"")
    with pytest.raises(media.MediaError):
        media.extract_pdf_text(b"%PDF-rusak-total")


def test_decode_text_file_redacts_and_truncates():
    raw = b"password=hunter2\napi_key: abcdef123456\nbaris biasa\n\x00binary\xff"
    text = media.decode_text_file(raw)
    assert "hunter2" not in text
    assert "abcdef123456" not in text
    assert "baris biasa" in text
    assert "\x00" not in text

    long_text = ("a" * 500 + "\n") * 60
    out = media.decode_text_file(long_text.encode(), max_chars=1000)
    assert "dipotong" in out
    assert out.index("dipotong") < 1100

    with pytest.raises(media.MediaError):
        media.decode_text_file(b"")
