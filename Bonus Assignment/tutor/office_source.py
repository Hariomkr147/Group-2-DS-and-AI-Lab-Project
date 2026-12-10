import re
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError as WordPackageNotFound
from docx.table import Table
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.exc import PackageNotFoundError as SlidePackageNotFound


class OfficeSourceError(ValueError):
    pass


def validate_archive(content):
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 3000 or sum(entry.file_size for entry in entries) > 120 * 1024 * 1024:
            raise OfficeSourceError("Split the file into smaller documents.")
        if any(entry.file_size > 8 * 1024 * 1024 for entry in entries if entry.filename.endswith((".xml", ".rels"))):
            raise OfficeSourceError("Split the file into smaller documents.")


def table_text(rows):
    return "\n".join(" | ".join(" ".join(cell.split()) for cell in row) for row in rows if any(cell.strip() for cell in row))


def word_text(content):
    document = Document(BytesIO(content))
    blocks = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            if body := table_text([[cell.text for cell in row.cells] for row in block.rows]):
                blocks.append(body)
            continue
        text = block.text.strip()
        if not text:
            continue
        style = block.style.name if block.style else ""
        heading = re.fullmatch(r"Heading ([1-9])", style, re.IGNORECASE)
        if heading or style == "Title":
            depth = min(6, int(heading[1])) if heading else 1
            text = "#" * depth + " " + " ".join(text.split())
        elif style.startswith(("List Bullet", "List Number")):
            text = "- " + text
        blocks.append(text)
    return "\n\n".join(blocks)


def slide_text(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from slide_text(shape.shapes)
        elif shape.has_table:
            if body := table_text([["" if cell.is_spanned else cell.text for cell in row.cells] for row in shape.table.rows]):
                yield body
        elif shape.has_text_frame and (body := shape.text.strip()):
            yield body


def slide_records(content):
    slides = Presentation(BytesIO(content)).slides
    if len(slides) > 500:
        raise OfficeSourceError("Split the presentation into files of up to 500 slides.")
    for number, slide in enumerate(slides, 1):
        title_shape = slide.shapes.title
        title = " ".join(title_shape.text.split()) if title_shape is not None else ""
        shapes = (shape for shape in slide.shapes if title_shape is None or shape.shape_id != title_shape.shape_id)
        blocks = [f"# {title}"] if title else []
        blocks.extend(slide_text(shapes))
        yield f"Slide {number}", "\n\n".join(blocks)


def read_office(content, suffix):
    try:
        validate_archive(content)
        return word_text(content) if suffix == ".docx" else list(slide_records(content))
    except OfficeSourceError:
        raise
    except (BadZipFile, WordPackageNotFound, SlidePackageNotFound, KeyError, SyntaxError, TypeError, ValueError, RuntimeError) as exc:
        raise OfficeSourceError("Open the file in Word or PowerPoint and save a fresh copy.") from exc
