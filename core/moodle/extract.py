"""Text out of Moodle files, ON THE MAC ONLY (Step 7.5). Each file → [(unit, text)] where unit is a citation label:
"p.3" (PDF page), "slide 2", "sheet", "cell 4", "" (whole file).

- PDF: Apple PDFKit, page by page; a page without text (a scan) is rendered and read with Apple Vision OCR.
- Images: Apple Vision OCR (core/media.py, English + Hindi).
- pptx / docx / xlsx: their XML, read from the zip (no Office needed).
- ipynb: markdown + code cells. html: tags removed. txt / md / py / c / csv …: as text.
Files are only READ. Text is outside content: whoever shows it wraps it as untrusted.
"""

import html
import json
import re
import zipfile
from pathlib import Path

MAX_PAGES = 200
EXTRACT_V = 2  # bump when extraction improves: every file is read and indexed again
_BULLETS = re.compile("[\u2022\u25aa\u25ab\u25e6\u25b8\u25ba\u25cf\u25cb\u25a0\u25a1\u27a2\u27a4\u2713\u2714"
                      "\u21ad\u2192\u2023\u2043\u2219\uf0b7\uf0a7\uf0d8\uf076]")
TEXT_EXT = {".txt", ".md", ".py", ".c", ".h", ".cpp", ".java", ".js", ".ts", ".csv", ".json", ".r", ".m", ".tex",
            ".sql", ".sh", ".go", ".rs"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".heic", ".gif", ".tif", ".tiff", ".bmp", ".webp"}


def extract(path: Path) -> list[tuple[str, str]]:
    return [(u, clean_text(t)) for u, t in _extract(path)]


def _extract(path: Path) -> list[tuple[str, str]]:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf(path)
        if ext in IMAGE_EXT:
            return _ocr([path])
        if ext == ".pptx":
            return _pptx(path)
        if ext == ".docx":
            return [("", _xml_text(_zip_read(path, "word/document.xml"), "w:p", "w:t"))]
        if ext == ".xlsx":
            return _xlsx(path)
        if ext == ".ipynb":
            return _ipynb(path)
        if ext in (".html", ".htm"):
            return [("", strip_html(path.read_text(encoding="utf-8", errors="replace")))]
        if ext in TEXT_EXT:
            return [("", path.read_text(encoding="utf-8", errors="replace"))]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return []
    return []


def clean_text(text: str) -> str:
    """Readable text: Unicode NFKC (ligatures ﬁ ﬂ ﬀ → fi fl ff), the "!" some PDF fonts put for "ff" ("Payo!s" →
    "Payoffs"), bullets (•, ▪, ↭ …) → "- ", tidy spaces."""
    import unicodedata

    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"(?<=[a-z])!(?=[a-z])", "ff", t)
    t = _BULLETS.sub("\n- ", t)
    t = re.sub(r"[ \t\u00a0]+", " ", t)
    t = re.sub(r"\n\s*-\s*\n", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def needs_spacing(text: str) -> bool:
    """A page whose words ran together ("AsetofstrategiesisaNashequilibrium")."""
    letters = sum(ch.isalpha() for ch in text)
    return letters > 40 and (text.count(" ") / max(letters, 1) < 0.07 or bool(re.search(r"[A-Za-z]{28,}", text)))


def spaced_from_bounds(chars: list[tuple[str, float, float, float, float]]) -> str:
    """Rebuild word spacing from each character's box (x, y, width, height): a gap wider than ~18 % of the letter
    height is a space; a jump in y is a new line."""
    out, prev = [], None
    for ch, x, y, w, h in chars:
        if prev is not None:
            px, py, pw, ph = prev
            if abs(y - py) > max(ph, h) * 0.6:
                if out and out[-1] not in "\n ":
                    out.append("\n")
            elif x - (px + pw) > max(h, ph, 1.0) * 0.18 and out and out[-1] not in " \n" and ch != " ":
                out.append(" ")
        out.append(ch)
        if ch.strip():
            prev = (x, y, w, h)
    return "".join(out)


def strip_html(text: str) -> str:
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text or "")
    t = re.sub(r"<(?:br|/p|/li|/h\d|/div|/tr)[^>]*>", "\n", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\n\s*\n+", "\n", "\n".join(" ".join(x.split()) for x in t.splitlines())).strip()


def _zip_read(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode("utf-8", errors="replace")


def _xml_text(xml: str, para: str, run: str) -> str:
    paras = re.findall(rf"<{para}[ >].*?</{para}>|<{para}>.*?</{para}>", xml, flags=re.S) or [xml]
    out = []
    for p in paras:
        words = re.findall(rf"<{run}(?: [^>]*)?>(.*?)</{run}>", p, flags=re.S)
        line = html.unescape("".join(words)).strip()
        if line:
            out.append(line)
    return "\n".join(out)


def _pptx(path: Path) -> list[tuple[str, str]]:
    with zipfile.ZipFile(path) as z:
        slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        out = []
        for n in slides[:MAX_PAGES]:
            xml = z.read(n).decode("utf-8", errors="replace")
            text = "\n".join(html.unescape(t).strip() for t in re.findall(r"<a:t>(.*?)</a:t>", xml, flags=re.S)
                             if t.strip())
            if text:
                out.append((f"slide {re.search(r'(\d+)', n.rsplit('/', 1)[1]).group(1)}", text))
        return out


def _xlsx(path: Path) -> list[tuple[str, str]]:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        strings = []
        if "xl/sharedStrings.xml" in names:
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", errors="replace")
            strings = [html.unescape(re.sub(r"<[^>]+>", "", si)) for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]
        out = []
        for n in sorted(x for x in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", x))[:20]:
            xml = z.read(n).decode("utf-8", errors="replace")
            rows = []
            for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S)[:2000]:
                cells = []
                for attrs, val in re.findall(r"<c([^>]*)>.*?<v>(.*?)</v>.*?</c>", row, re.S):
                    cells.append(strings[int(val)] if 't="s"' in attrs and val.isdigit() and int(val) < len(strings)
                                 else val)
                if cells:
                    rows.append(" | ".join(cells))
            if rows:
                out.append((f"sheet {re.search(r'(\d+)', n.rsplit('/', 1)[1]).group(1)}", "\n".join(rows)))
        return out


def _ipynb(path: Path) -> list[tuple[str, str]]:
    nb = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    out = []
    for i, c in enumerate(nb.get("cells") or [], 1):
        src = c.get("source") or ""
        src = "".join(src) if isinstance(src, list) else str(src)
        if src.strip() and c.get("cell_type") in ("markdown", "code"):
            out.append((f"cell {i}", src.strip()))
    return out


def _ocr(files: list[Path]) -> list[tuple[str, str]]:
    from core import media

    got = media.ocr_files([str(f) for f in files])
    return [("", got[str(f)]) for f in files if got.get(str(f))]


def _pdf(path: Path) -> list[tuple[str, str]]:
    try:
        from Foundation import NSData
        from Quartz import PDFDocument
    except ImportError:
        return []
    data = path.read_bytes()
    doc = PDFDocument.alloc().initWithData_(NSData.dataWithBytes_length_(data, len(data)))
    if doc is None:
        return []
    out, scanned = [], []
    for i in range(min(doc.pageCount(), MAX_PAGES)):
        page = doc.pageAtIndex_(i)
        text = str(page.string() or "").strip()
        if text and needs_spacing(text):  # words ran together: rebuild the spaces from where each letter sits
            try:
                raw = str(page.string() or "")
                chars = []
                for k, ch in enumerate(raw[:20000]):
                    r = page.characterBoundsAtIndex_(k)
                    chars.append((ch, r.origin.x, r.origin.y, r.size.width, r.size.height))
                text = spaced_from_bounds(chars).strip() or text
            except Exception:
                pass
        if text:
            out.append((f"p.{i + 1}", clean_text(text)))
        else:
            scanned.append(i)
    if scanned:  # a scanned PDF: render those pages and read them with Apple Vision OCR (on device)
        out += _ocr_pages(doc, scanned, path)
        out.sort(key=lambda u: int(u[0][2:]))
    return out


def _ocr_pages(doc, pages: list[int], path: Path) -> list[tuple[str, str]]:
    import tempfile

    from core import media, paths

    if not media.ocr_available():
        return []
    try:
        from AppKit import NSBitmapImageRep
    except ImportError:
        return []
    out = []
    with tempfile.TemporaryDirectory(dir=paths.subdir("cache"), prefix="pdfocr-") as tmp:
        files = {}
        for i in pages[:40]:
            img = doc.pageAtIndex_(i).thumbnailOfSize_forBox_((1700, 2200), 0)
            rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
            png = rep.representationUsingType_properties_(4, None)  # NSBitmapImageFileTypePNG
            f = Path(tmp) / f"page{i + 1}.png"
            png.writeToFile_atomically_(str(f), True)
            files[i] = str(f)
        got = media.ocr_files(list(files.values()))
        for i, f in files.items():
            if got.get(f):
                out.append((f"p.{i + 1}", got[f]))
    return out


def chunks(units: list[tuple[str, str]], size: int = 900, overlap: int = 150) -> list[tuple[str, str]]:
    """Split each unit's text into ~size-character pieces (overlapping), keeping the unit label for citations."""
    out = []
    for unit, text in units:
        t = re.sub(r"[ \t]+", " ", text or "").strip()
        if not t:
            continue
        start = 0
        while start < len(t):
            piece = t[start:start + size]
            if start + size < len(t):  # end on a sentence or line if possible
                cut = max(piece.rfind(". "), piece.rfind("\n"))
                if cut > size // 2:
                    piece = piece[:cut + 1]
            out.append((unit, piece.strip()))
            if start + len(piece) >= len(t):
                break
            start += max(len(piece) - overlap, 1)
    return out
