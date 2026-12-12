import unicodedata


def normalize_text(text: str) -> str:
    """Comparable text: no case, accents or repeated spaces."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).split())
