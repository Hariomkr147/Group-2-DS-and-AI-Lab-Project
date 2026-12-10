"""Extract page-aligned text and formula candidates from a private Kaggle PDF input."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from bisect import bisect_right
from pathlib import Path


BAD_GLYPH = re.compile(r"[\x00-\x08\x0b-\x1f\ue000-\uf8ff\ufffd]")


def install(*packages):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *packages], check=True)


def native_pages(path):
    import pymupdf

    pages = []
    with pymupdf.open(path) as document:
        bookmarks = [{"level": level, "title": title.strip(), "page": page}
                     for level, title, page in document.get_toc() if title.strip() and 1 <= page <= len(document)]
        headings = sorted(bookmarks, key=lambda item: (item["page"], item["level"]))
        heading_pages = [heading["page"] for heading in headings]
        for page in document:
            number = page.number + 1
            blocks = []
            for block in page.get_text("blocks", sort=True):
                if block[6] == 0 and block[4].strip():
                    blocks.append({"bounds": [round(value, 1) for value in block[:4]], "text": block[4].strip()})
            text = "\n\n".join(block["text"] for block in blocks)
            chapter = next((item["title"] for item in reversed(bookmarks)
                            if item["level"] == 1 and item["page"] <= number), None)
            label = page.get_label()
            nearest = bisect_right(heading_pages, number)
            pages.append({"page": number, "label": label if re.fullmatch(r"[ivxlcdm]+|\d+", label, re.I) else None,
                          "chapter": chapter, "section": headings[nearest - 1]["title"] if nearest else None,
                          "native": text, "native_blocks": blocks, "native_bad_glyphs": len(BAD_GLYPH.findall(text)),
                          "markdown": None, "formulas": 0})
    if not bookmarks or not any(page["native"].strip() for page in pages):
        raise ValueError("Expected indexed PDF bookmarks and a native text layer.")
    return bookmarks, pages


def formulas_and_layout(path, pages):
    import torch
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import ThreadedPdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    if not torch.cuda.is_available():
        raise RuntimeError("Formula extraction needs a Kaggle GPU.")
    print("Formula worker:", torch.cuda.get_device_name(0), flush=True)
    options = ThreadedPdfPipelineOptions(
        do_ocr=False, do_table_structure=True, do_formula_enrichment=True,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CUDA),
    )
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    for first in range(1, len(pages) + 1, 32):
        last = min(first + 31, len(pages))
        converted = converter.convert(path, page_range=(first, last), raises_on_error=False)
        print(f"PDF pages {first}–{last}: {converted.status.value}", flush=True)
        for page_no in range(first, last + 1):
            if page_no in converted.document.pages:
                pages[page_no - 1]["markdown"] = converted.document.export_to_markdown(page_no=page_no)
        for item, _ in converted.document.iterate_items():
            if item.label == "formula":
                for provenance in item.prov:
                    if first <= provenance.page_no <= last:
                        pages[provenance.page_no - 1]["formulas"] += 1
        yield


def save(path, source, bookmarks, pages):
    output = {"format": 1, "pdf": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "bookmarks": bookmarks, "pages": pages}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(output, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("/kaggle/working/linear-algebra-pages.json"))
    parser.add_argument("--formulas", action="store_true", default=os.getenv("PDF_FORMULAS") == "1")
    args = parser.parse_args()
    pdf = args.input or next(Path("/kaggle/input").rglob("M2_LINEARALGEBRA.pdf"))
    if str(pdf).startswith("/kaggle/"):
        install("pymupdf>=1.25,<2")
    bookmarks, pages = native_pages(pdf)
    save(args.output, pdf, bookmarks, pages)
    print(f"Indexed {len(pages)} pages and {len(bookmarks)} bookmarks.", flush=True)
    if args.formulas:
        install("docling>=2.70,<3")
        for _ in formulas_and_layout(pdf, pages):
            save(args.output, pdf, bookmarks, pages)
        print("Pages with formulas:", sum(bool(page["formulas"]) for page in pages), flush=True)


if __name__ == "__main__":
    main()
