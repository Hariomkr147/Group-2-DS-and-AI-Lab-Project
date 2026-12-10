import re
from html.parser import HTMLParser


TOPIC_HEADERS = {
    "topic", "topics", "lecture topic", "lecture topics", "lesson", "lessons", "lesson title", "module title", "unit title",
    "learning objective", "learning objectives", "learning outcome", "learning outcomes",
}
BLOCKS = {"p", "div", "section", "br", "tr"}
IGNORED = {"head", "nav", "aside", "footer", "script", "style", "template"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class CourseHTML(HTMLParser):
    def __init__(self, outline):
        super().__init__()
        self.outline = outline
        self.body = []
        self.main = []
        self.body_notes = []
        self.main_notes = []
        self.in_main = False
        self.ignored_depth = 0
        self.table_depth = 0
        self.rows = []
        self.row = []
        self.cell = None
        self.caption = None
        self.in_caption = False
        self.complex_table = False

    @property
    def destination(self):
        return self.main if self.in_main else self.body

    def handle_starttag(self, tag, attrs):
        if tag in IGNORED:
            self.ignored_depth += 1
        if self.ignored_depth:
            return
        if tag == "main":
            self.in_main = True
        elif tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self.rows, self.row, self.cell = [], [], None
                self.caption = []
                self.in_caption = False
                self.complex_table = False
            else:
                self.complex_table = True
        elif self.table_depth:
            if self.table_depth == 1 and tag == "caption":
                self.in_caption = True
            elif self.table_depth == 1 and tag == "tr":
                self.finish_row()
            elif self.table_depth == 1 and tag in {"td", "th"}:
                self.finish_cell()
                self.cell = (tag == "th", [])
                if any(name in {"rowspan", "colspan"} and value != "1" for name, value in attrs):
                    self.complex_table = True
            elif self.cell and tag in BLOCKS | HEADINGS | {"li", "td", "th"}:
                self.cell[1].append(" ")
        elif tag in HEADINGS:
            self.destination.append("\n" + "#" * int(tag[1]) + " ")
        elif tag in BLOCKS:
            self.destination.append("\n")
        elif tag == "li":
            self.destination.append("\n- ")

    def handle_data(self, data):
        if self.ignored_depth:
            return
        words = re.sub(r"\s+", " ", data)
        if self.cell:
            self.cell[1].append(words)
        elif self.in_caption:
            self.caption.append(words)
        elif not self.table_depth:
            self.destination.append(words)

    def handle_endtag(self, tag):
        if tag in IGNORED and self.ignored_depth:
            self.ignored_depth -= 1
        elif self.ignored_depth:
            return
        elif tag == "main":
            self.in_main = False
        elif tag == "table" and self.table_depth:
            self.table_depth -= 1
            if not self.table_depth:
                self.render_table()
        elif self.table_depth == 1 and tag in {"td", "th"}:
            self.finish_cell()
        elif self.table_depth == 1 and tag == "caption":
            self.in_caption = False
        elif self.table_depth == 1 and tag == "tr":
            self.finish_row()
        elif not self.table_depth and tag in HEADINGS:
            self.destination.append("\n")

    def finish_cell(self):
        if self.cell:
            header, parts = self.cell
            self.row.append((header, " ".join("".join(parts).split())))
            self.cell = None

    def finish_row(self):
        self.finish_cell()
        if self.row:
            self.rows.append(self.row)
            self.row = []

    def render_table(self):
        self.finish_row()
        if not self.rows:
            return
        first, *data = self.rows
        headers = [label for _, label in first]
        topic_columns = [index for index, header in enumerate(headers) if header.casefold() in TOPIC_HEADERS]
        caption = " ".join("".join(self.caption).split())
        if caption:
            self.destination.append("\n" + caption)
        if self.complex_table or any(len(row) != len(headers) for row in data):
            notes = self.main_notes if self.in_main else self.body_notes
            notes.append("Review the table against the original. Merged cells or unequal rows could not be aligned.")
            self.destination.extend("\n" + " | ".join(value for _, value in row) for row in self.rows)
            return
        if self.outline and len(topic_columns) == 1:
            topics = [row[topic_columns[0]][1] for row in data if row[topic_columns[0]][1]]
            if topics:
                self.destination.append(f"\n## {caption or 'Course topics'}\n" +
                                        "\n".join("- " + topic for topic in dict.fromkeys(topics)) + "\n")
        if data and (any(is_header for is_header, _ in first) or topic_columns):
            for row in data:
                fields = [f"{label}: {value}" if label else value for label, (_, value) in zip(headers, row) if value]
                self.destination.append("\n" + " | ".join(fields))
        else:
            self.destination.extend("\n" + " | ".join(value for _, value in row) for row in self.rows)
        self.destination.append("\n")


def html_text(text, outline):
    parser = CourseHTML(outline)
    parser.feed(text)
    parser.close()
    if parser.table_depth:
        parser.render_table()
    main = "".join(parser.main)
    return (main, parser.main_notes) if main.strip() else ("".join(parser.body), parser.body_notes)
