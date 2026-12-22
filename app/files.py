"""Tratamento de arquivos: cada formato é convertido em ``Document``s do LangChain,
anonimizado pelo ``PresidioAnonymizerTransformer`` e reescrito no formato original.

- .txt .md .csv .tsv .json .log .xml .html .yaml -> mesmo formato (texto)
- .docx -> .docx preservando formatação (substituição run a run)
- .pdf  -> .pdf com tarjas (redaction real: o texto original é removido do arquivo)
- .xlsx -> .xlsx (células de texto)
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import pymupdf as fitz
from docx import Document as DocxDocument
from docx.text.hyperlink import Hyperlink
from langchain_core.documents import Document
from openpyxl import load_workbook

from .pipeline import PresidioAnonymizerTransformer

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".xml", ".html", ".htm", ".yaml", ".yml"}
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".docx", ".pdf", ".xlsx"}

MEDIA_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
}


class UnsupportedFile(ValueError):
    pass


@dataclass
class FileResult:
    data: bytes
    filename: str
    media_type: str
    entities_found: int


def process_file(filename: str, data: bytes, transformer: PresidioAnonymizerTransformer) -> FileResult:
    path = Path(filename or "arquivo.txt")
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFile(
            f"Extensão '{ext or '(nenhuma)'}' não suportada. Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    if ext == ".docx":
        out, count = _process_docx(data, transformer)
    elif ext == ".pdf":
        out, count = _process_pdf(data, transformer)
    elif ext == ".xlsx":
        out, count = _process_xlsx(data, transformer)
    else:
        out, count = _process_text(data, transformer)

    media_type = MEDIA_TYPES.get(ext, "text/plain; charset=utf-8")
    return FileResult(out, f"{path.stem}_anonimizado{ext}", media_type, count)


# --------------------------------------------------------------------------- #
def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _process_text(data: bytes, transformer: PresidioAnonymizerTransformer) -> Tuple[bytes, int]:
    [doc] = transformer.transform_documents([Document(page_content=_decode(data))])
    return doc.page_content.encode("utf-8"), len(doc.metadata["pii_items"])


# --------------------------------------------------------------------------- #
# DOCX
# --------------------------------------------------------------------------- #
def _iter_paragraphs(container):
    yield from container.paragraphs
    for table in getattr(container, "tables", []):
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_paragraphs(cell)


def _paragraph_runs(paragraph) -> list:
    runs = []
    for item in paragraph.iter_inner_content():
        runs.extend(item.runs if isinstance(item, Hyperlink) else [item])
    return runs


def apply_items_to_segments(segments: List[str], items: List[dict]) -> List[str]:
    """Aplica substituições (offsets sobre ''.join(segments)) mantendo cada segmento.

    O substituto vai para o primeiro segmento atingido; o restante do valor
    original é removido dos demais. Processa do fim para o início para que os
    offsets anteriores continuem válidos.
    """
    texts = list(segments)
    for it in sorted(items, key=lambda i: i["start"], reverse=True):
        s, e = it["start"], it["end"]
        hits, off = [], 0
        for idx, t in enumerate(texts):
            lo, hi = off, off + len(t)
            if lo < e and s < hi:
                hits.append((idx, max(s, lo) - lo, min(e, hi) - lo))
            off = hi
        for n, (idx, ls, le) in enumerate(hits):
            t = texts[idx]
            texts[idx] = t[:ls] + (it["replacement"] if n == 0 else "") + t[le:]
    return texts


def _process_docx(data: bytes, transformer: PresidioAnonymizerTransformer) -> Tuple[bytes, int]:
    doc = DocxDocument(io.BytesIO(data))

    containers = [doc]
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header,
                     section.first_page_footer, section.even_page_header, section.even_page_footer):
            if part is not None and not part.is_linked_to_previous:
                containers.append(part)

    seen, targets = set(), []
    for container in containers:
        for p in _iter_paragraphs(container):
            if id(p._p) in seen:
                continue
            seen.add(id(p._p))
            runs = _paragraph_runs(p)
            text = "".join(r.text for r in runs)
            if text.strip():
                targets.append((runs, text))

    docs = transformer.transform_documents([Document(page_content=t) for _, t in targets])
    count = 0
    for (runs, _), anon in zip(targets, docs):
        items = anon.metadata["pii_items"]
        if not items:
            continue
        count += len(items)
        new_texts = apply_items_to_segments([r.text for r in runs], items)
        for run, new in zip(runs, new_texts):
            if run.text != new:
                run.text = new

    # Remove metadados que podem identificar pessoas
    props = doc.core_properties
    props.author = ""
    props.last_modified_by = ""

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), count


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def _page_text_with_words(page) -> Tuple[str, List[Tuple[int, int, tuple]]]:
    """Reconstrói o texto da página a partir das palavras, guardando o span de cada uma."""
    words = page.get_text("words")
    parts: List[str] = []
    spans: List[Tuple[int, int, tuple]] = []
    pos, prev_line = 0, None
    for w in words:
        x0, y0, x1, y1, word, block, line, _ = w
        if prev_line is not None:
            sep = " " if (block, line) == prev_line else "\n"
            parts.append(sep)
            pos += 1
        parts.append(word)
        spans.append((pos, pos + len(word), w))
        pos += len(word)
        prev_line = (block, line)
    return "".join(parts), spans


def _redaction_rects(spans, start: int, end: int) -> List[fitz.Rect]:
    by_line: Dict[tuple, fitz.Rect] = {}
    for ws, we, (x0, y0, x1, y1, _w, block, line, _n) in spans:
        if ws >= end or we <= start:
            continue
        width = (x1 - x0) / max(we - ws, 1)
        rx0 = x0 + width * max(start - ws, 0)
        rx1 = x1 - width * max(we - end, 0)
        rect = fitz.Rect(rx0, y0, rx1, y1)
        key = (block, line)
        by_line[key] = by_line[key] | rect if key in by_line else rect
    return list(by_line.values())


def _fit_fontsize(text: str, rect: fitz.Rect) -> float:
    unit = fitz.get_text_length(text, fontname="helv", fontsize=1) or 1
    return max(3.0, min(rect.height * 0.75, (rect.width - 1) / unit))


def _process_pdf(data: bytes, transformer: PresidioAnonymizerTransformer) -> Tuple[bytes, int]:
    pdf = fitz.open(stream=data, filetype="pdf")
    pages = [_page_text_with_words(page) for page in pdf]
    if not any(text.strip() for text, _ in pages):
        raise UnsupportedFile("O PDF não possui texto extraível (provavelmente escaneado). OCR não é suportado.")

    docs = transformer.transform_documents(
        [Document(page_content=text, metadata={"page": i + 1}) for i, (text, _) in enumerate(pages)]
    )
    count = 0
    for page, (_, spans), anon in zip(pdf, pages, docs):
        items = anon.metadata["pii_items"]
        for it in items:
            for n, rect in enumerate(_redaction_rects(spans, it["start"], it["end"])):
                label = it["replacement"] if n == 0 else ""
                page.add_redact_annot(
                    rect,
                    text=label or None,
                    fontname="helv",
                    fontsize=_fit_fontsize(label, rect) if label else 6,
                    fill=(0.1, 0.1, 0.1),
                    text_color=(1, 1, 1),
                )
        if items:
            count += len(items)
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

    pdf.set_metadata({})
    out = pdf.tobytes(garbage=4, deflate=True)
    pdf.close()
    return out, count


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #
def _process_xlsx(data: bytes, transformer: PresidioAnonymizerTransformer) -> Tuple[bytes, int]:
    wb = load_workbook(io.BytesIO(data))
    def _cell_text(value):
        if isinstance(value, str) and value.strip() and not value.startswith("="):
            return value
        # números longos (CPF, telefone, cartão gravados como número)
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 10**7:
            return str(value)
        return None

    cells = [cell for ws in wb.worksheets for row in ws.iter_rows() for cell in row if _cell_text(cell.value)]
    docs = transformer.transform_documents([Document(page_content=_cell_text(c.value)) for c in cells])
    count = 0
    for cell, anon in zip(cells, docs):
        if anon.metadata["pii_items"]:
            count += len(anon.metadata["pii_items"])
            cell.value = anon.page_content
    wb.properties.creator = ""
    wb.properties.lastModifiedBy = ""
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), count
