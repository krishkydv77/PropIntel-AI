"""Generates test PDFs at runtime (digital text PDFs and an image-only 'scanned' PDF that forces OCR)."""
import warnings

warnings.filterwarnings("ignore")
import pymupdf  # noqa: E402


def digital_pdf(text: str) -> bytes:
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((72, 72), text, fontsize=11)
    return d.tobytes()


def scanned_pdf(text: str) -> bytes:
    src = pymupdf.open()
    pg = src.new_page()
    pg.insert_text((60, 100), text, fontsize=16)
    img = pg.get_pixmap(dpi=170).tobytes("jpeg")
    d = pymupdf.open()
    p2 = d.new_page()
    p2.insert_image(p2.rect, stream=img)
    return d.tobytes(deflate=True)


LEASE = "LEASE AGREEMENT\nProperty: 12 Main Street Apt 4, Jaipur\nLandlord: Raj Sharma\nMonthly Rent: Rs. 25,000\nArea: 1,080 sqft\nLease Start: 01 October 2026\nLease End: 30 September 2027\n"
