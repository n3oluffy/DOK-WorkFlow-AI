import re

from pypdf.errors import PyPdfError

MAX_PDF_PAGES = 500
MAX_IMAGE_PIXELS = 40_000_000
MAX_EXTRACTED_TEXT_CHARS = 1_000_000
OCR_TIMEOUT_SECONDS = 30

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
REF_RE = re.compile(
    r"\b(?:reference|ref|policy|document)\s*(?:no\.?|number|#|:)?\s*[:#-]?\s*([A-Z0-9/-]{4,})",
    re.IGNORECASE,
)


def extract_text(path: str, suffix: str) -> tuple[str, str]:
    """Extract text from PDF or image. OCR is optional and runs locally."""
    suffix = suffix.lower().lstrip(".")
    if suffix == "pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(path, strict=True)
            if len(reader.pages) > MAX_PDF_PAGES:
                return (
                    f"PDF exceeds the {MAX_PDF_PAGES}-page processing limit.",
                    "needs_review",
                )
            parts = []
            total = 0
            for page in reader.pages:
                part = page.extract_text() or ""
                remaining = MAX_EXTRACTED_TEXT_CHARS - total
                if len(part) > remaining:
                    parts.append(part[:remaining])
                    return "\n".join(parts), "needs_review"
                parts.append(part)
                total += len(part)
            return "\n".join(parts), "processed"
        except (
            PyPdfError,
            OSError,
            ValueError,
            TypeError,
            IndexError,
            KeyError,
            AttributeError,
            ArithmeticError,
            RecursionError,
            NotImplementedError,
        ):
            return (
                "PDF text extraction failed. The file may be damaged or password-protected.",
                "needs_review",
            )
    try:
        import pytesseract
        from PIL import Image

        with Image.open(path) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                return (
                    f"Image exceeds the {MAX_IMAGE_PIXELS:,}-pixel processing limit.",
                    "needs_review",
                )
            text = pytesseract.image_to_string(image, timeout=OCR_TIMEOUT_SECONDS)
        if len(text) > MAX_EXTRACTED_TEXT_CHARS:
            return text[:MAX_EXTRACTED_TEXT_CHARS], "needs_review"
        return text, "processed" if text.strip() else "needs_review"
    except ImportError:
        return (
            "OCR unavailable. Install the optional OCR dependencies and Tesseract to read images.",
            "needs_review",
        )
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        AttributeError,
        Image.DecompressionBombError,
    ):
        return (
            "OCR failed. The image may be damaged or exceed processing limits.",
            "needs_review",
        )


def suggest_fields(text: str) -> dict:
    emails = EMAIL_RE.findall(text or "")
    phones = PHONE_RE.findall(text or "")
    ref = REF_RE.search(text or "")
    return {
        "reference": ref.group(1) if ref else "",
        "person_name": "",
        "email": emails[0] if emails else "",
        "phone": phones[0].strip() if phones else "",
        "notes": "Review extracted values before using them. Name extraction is intentionally left for human confirmation.",
    }


def validate_record(data: dict) -> list[str]:
    errors = []
    if data.get("email") and not EMAIL_RE.fullmatch(data["email"].strip()):
        errors.append("Email address format looks invalid.")
    if data.get("phone") and len(re.sub(r"\D", "", data["phone"])) < 7:
        errors.append("Phone number looks too short.")
    if not any(
        data.get(k, "").strip() for k in ("reference", "person_name", "email", "phone")
    ):
        errors.append("Add at least one identifying field before saving.")
    return errors
