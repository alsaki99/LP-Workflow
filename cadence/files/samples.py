"""Built-in synthetic sample PDFs for the hosted demo, which accepts no uploaded files.

Both samples are tiny valid PDFs with the same file name and different content, so the demo can
show that each review round keeps its own version."""

from __future__ import annotations

SAMPLE_PREFIX = "sample-"
SAMPLE_NAME = "sample-markup.pdf"
SAMPLE_LABELS = {"a": "Sample markup, first version", "b": "Sample markup, second version"}


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 40 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 160] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


_SAMPLES = {
    "a": _pdf("Synthetic sample markup, version one"),
    "b": _pdf("Synthetic sample markup, version two"),
}


def sample_bytes(storage_id: str) -> bytes | None:
    """The bytes for a storage id like `sample-a-<token>` (the token keeps every id unique)."""
    return _SAMPLES.get(storage_id.split("-")[1] if storage_id.count("-") >= 2 else "")
