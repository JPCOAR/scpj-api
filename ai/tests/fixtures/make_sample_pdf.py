"""
PDF fixture helper for tests.

Provides a minimal valid PDF bytes constant that can be used in unit tests
without requiring any external PDF library for generation.

Usage in tests:
    from tests.fixtures.make_sample_pdf import MINIMAL_PDF, MINIMAL_PDF_WITH_TEXT

    # Use MINIMAL_PDF as the raw bytes for a mock HTTP response
    mock_response.content = MINIMAL_PDF
"""

# Minimal valid PDF-1.4 document with no content stream.
# Suitable for testing PDF detection logic (content-type or URL extension).
# pdfminer.six will parse this without raising PDFSyntaxError but will
# return an empty text string since there is no text stream.
MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj\n"
    b"<< /Type /Catalog /Pages 2 0 R >>\n"
    b"endobj\n"
    b"2 0 obj\n"
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>\n"
    b"endobj\n"
    b"3 0 obj\n"
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\n"
    b"endobj\n"
    b"xref\n"
    b"0 4\n"
    b"0000000000 65535 f\n"
    b"0000000009 00000 n\n"
    b"0000000068 00000 n\n"
    b"0000000125 00000 n\n"
    b"trailer\n"
    b"<< /Size 4 /Root 1 0 R >>\n"
    b"startxref\n"
    b"191\n"
    b"%%EOF"
)

# Minimal valid PDF-1.4 document with a text content stream.
# This PDF contains the ASCII text "Hello Policy" encoded in a content stream.
# pdfminer.six should be able to extract this text.
MINIMAL_PDF_WITH_TEXT = (
    b"%PDF-1.4\n"
    b"1 0 obj\n"
    b"<< /Type /Catalog /Pages 2 0 R >>\n"
    b"endobj\n"
    b"2 0 obj\n"
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>\n"
    b"endobj\n"
    b"3 0 obj\n"
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]\n"
    b"   /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\n"
    b"endobj\n"
    b"4 0 obj\n"
    b"<< /Length 44 >>\n"
    b"stream\n"
    b"BT /F1 12 Tf 100 700 Td (Hello Policy) Tj ET\n"
    b"endstream\n"
    b"endobj\n"
    b"5 0 obj\n"
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\n"
    b"endobj\n"
    b"xref\n"
    b"0 6\n"
    b"0000000000 65535 f\n"
    b"0000000009 00000 n\n"
    b"0000000068 00000 n\n"
    b"0000000125 00000 n\n"
    b"0000000274 00000 n\n"
    b"0000000374 00000 n\n"
    b"trailer\n"
    b"<< /Size 6 /Root 1 0 R >>\n"
    b"startxref\n"
    b"450\n"
    b"%%EOF"
)


def get_minimal_pdf() -> bytes:
    """Return the minimal valid PDF bytes fixture."""
    return MINIMAL_PDF


def get_minimal_pdf_with_text() -> bytes:
    """Return a minimal PDF with an extractable text stream."""
    return MINIMAL_PDF_WITH_TEXT
