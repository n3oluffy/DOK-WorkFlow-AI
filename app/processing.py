import re
from pathlib import Path

EMAIL_RE = re.compile(r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b', re.I)
PHONE_RE = re.compile(r'(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)')
REF_RE = re.compile(r'\b(?:reference|ref|policy|document)\s*(?:no\.?|number|#|:)?\s*[:#-]?\s*([A-Z0-9/-]{4,})', re.I)

def extract_text(path: str, suffix: str) -> tuple[str, str]:
    """Extract text from PDF or image. OCR is optional and runs locally."""
    suffix = suffix.lower().lstrip('.')
    if suffix == 'pdf':
        try:
            from pypdf import PdfReader
            reader = PdfReader(path)
            return '\n'.join(page.extract_text() or '' for page in reader.pages), 'processed'
        except Exception as exc:
            return f'PDF text extraction failed: {exc}', 'needs_review'
    try:
        from PIL import Image
        import pytesseract
        text = pytesseract.image_to_string(Image.open(path))
        return text, 'processed' if text.strip() else 'needs_review'
    except ImportError:
        return 'OCR unavailable. Install the optional OCR dependencies and Tesseract to read images.', 'needs_review'
    except Exception as exc:
        return f'OCR failed: {exc}', 'needs_review'

def suggest_fields(text: str) -> dict:
    emails = EMAIL_RE.findall(text or '')
    phones = PHONE_RE.findall(text or '')
    ref = REF_RE.search(text or '')
    return {
        'reference': ref.group(1) if ref else '',
        'person_name': '',
        'email': emails[0] if emails else '',
        'phone': phones[0].strip() if phones else '',
        'notes': 'Review extracted values before using them. Name extraction is intentionally left for human confirmation.'
    }

def validate_record(data: dict) -> list[str]:
    errors = []
    if data.get('email') and not EMAIL_RE.fullmatch(data['email'].strip()):
        errors.append('Email address format looks invalid.')
    if data.get('phone') and len(re.sub(r'\D', '', data['phone'])) < 7:
        errors.append('Phone number looks too short.')
    if not any(data.get(k, '').strip() for k in ('reference','person_name','email','phone')):
        errors.append('Add at least one identifying field before saving.')
    return errors
