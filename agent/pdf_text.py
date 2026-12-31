"""Reads a PDF from its input and prints its title and text as JSON. For web_pages.py.

A PDF from the web is written by a stranger, and a broken one can keep a reader busy for ever. So this runs as a program of its own, which is stopped
after a few seconds. It only takes the text out: nothing in the PDF is run, and no link in it is opened.
"""

import io
import json
import logging
import sys

MOST_PAGES = 60
MOST_TEXT = 400_000  # characters


def main():
    from pypdf import PdfReader
    logging.disable(logging.CRITICAL)
    book = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
    if book.is_encrypted and not book.decrypt(""):
        print(json.dumps({"trouble": "the PDF has a password"}))
        return
    parts, size = [], 0
    for number, page in enumerate(book.pages[:MOST_PAGES], 1):
        try:
            text = page.extract_text() or ""
        except Exception:  # one broken page
            continue
        if text.strip():
            parts.append(f"(page {number})\n{text}")
            size += len(text)
        if size > MOST_TEXT:
            break
    try:
        title = str((book.metadata or {}).get("/Title") or "")
    except Exception:
        title = ""
    print(json.dumps({"title": title[:300], "text": "\n\n".join(parts)[:MOST_TEXT], "pages": len(book.pages)}))


if __name__ == "__main__":
    main()
