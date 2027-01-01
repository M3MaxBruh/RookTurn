"""Text shared by memory notes and search, independent of the board and the index."""
import unicodedata


def clean_note(value):
    """Keep line breaks and indentation. Count characters after trimming."""
    if not isinstance(value, str):
        raise ValueError("Note must be text.")
    for char in value:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF or code == 0x7F or (code < 0x20 and char not in "\t\n\r"):
            raise ValueError("Note contains invalid characters.")
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
    if not text:
        raise ValueError("Note is empty.")
    if len(text) > 1000:
        raise ValueError("Note is too long.")
    return text


def search_terms(query):
    """Return distinct runs of Unicode letters and numbers in first-seen order."""
    if not isinstance(query, str):
        raise ValueError("Search must be text.")
    if len(query) > 256:
        raise ValueError("Search is longer than 256 characters.")
    if any(0xD800 <= ord(char) <= 0xDFFF for char in query):
        raise ValueError("Search contains invalid characters.")
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", query).casefold())
    terms = []
    seen = set()
    current = []

    def flush():
        if not current:
            return
        term = "".join(current)
        current.clear()
        if len(term) > 64:
            raise ValueError("A search term is longer than 64 characters.")
        if term not in seen:
            seen.add(term)
            terms.append(term)
            if len(terms) > 12:
                raise ValueError("Search has more than 12 distinct terms.")

    for char in folded:
        if unicodedata.category(char)[0] in ("L", "N"):
            current.append(char)
        else:
            flush()
    flush()
    return tuple(terms)
