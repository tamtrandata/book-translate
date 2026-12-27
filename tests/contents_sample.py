"""A small book with a contents page, set the way the reported book sets its own: dot leaders with a space
between the dots, two spaces before one-digit unit numbers, page numbers flush right. All titles are invented."""
import pymupdf

FONT, SIZE = "times-roman", 11.0
LEFT, LEADER_RIGHT, NUMBER_RIGHT = 70.0, 492.0, 520.0
DOT_PITCH = 4.4
ENTRIES = [  # (title as printed, page number, Vietnamese answer)
    ("Preface", "5", "Lời nói đầu"),
    ("Unit  1: The Village Library and Its Readers", "7", "Bài 1: Thư viện làng và bạn đọc"),
    ("Unit  2: Rivers", "12", "Bài 2: Sông ngòi"),
    ("Unit 10: Weather and Seasons", "67", "Bài 10: Thời tiết và các mùa"),
    ("Appendix 1: A List of the Public Gardens, Museums and Reading Rooms of the Old Town", "228",
     "Phụ lục 1: Danh sách các vườn hoa công cộng, bảo tàng và phòng đọc sách của khu phố cổ trong thành phố"),
    ("Index", "284", "Mục tra cứu"),
]
BASELINES = [180.0 + 13.5 * i for i in range(len(ENTRIES))]
BODY = ["The library opens its doors early in the morning and the first readers",
        "are already waiting on the steps with the books they took home last week."]


def width(text):
    return pymupdf.get_text_length(text, fontname=FONT, fontsize=SIZE)


def make_book(path):
    """Page 1: the contents. Page 2: prose. Page 3: a form with two dotted lines, which is not a contents page.
    The second entry is a link to page 2, as contents entries of e-books are."""
    with pymupdf.open() as doc:
        for _ in range(3):
            doc.new_page(width=595, height=842)
        page = doc[0]
        page.insert_text((250, 120), "Contents", fontname="times-bold", fontsize=16)
        for (title, number, _), y in zip(ENTRIES, BASELINES):
            page.insert_text((LEFT, y), title, fontname=FONT, fontsize=SIZE)
            x = LEADER_RIGHT - width(".")
            while x > LEFT + width(title) + 3:
                page.insert_text((x, y), ".", fontname=FONT, fontsize=SIZE)
                x -= DOT_PITCH
            page.insert_text((NUMBER_RIGHT - width(number), y), number, fontname=FONT, fontsize=SIZE)
        page.insert_link({"kind": pymupdf.LINK_GOTO, "page": 1, "to": pymupdf.Point(70, 100),
                          "from": pymupdf.Rect(LEFT, BASELINES[1] - 9, NUMBER_RIGHT, BASELINES[1] + 2)})
        for i, line in enumerate(BODY):
            doc[1].insert_text((LEFT, 200 + 14 * i), line, fontname=FONT, fontsize=SIZE)
        for i, line in enumerate(["Apples in the basket ................ 12", "Pears in the basket ................ 30"]):
            doc[2].insert_text((LEFT, 200 + 20 * i), line, fontname=FONT, fontsize=SIZE)
        doc.save(path)
    return path


def printed_rows(path, number=1, below=170.0):
    """What stands on each baseline of the page below the heading: its words without the leader, where it
    starts, where the leader ends and where the page number ends."""
    rows = {}
    with pymupdf.open(path) as doc:
        for block in doc[number - 1].get_text("rawdict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    for c in span["chars"]:
                        if c["origin"][1] > below:
                            rows.setdefault(round(c["origin"][1]), []).append(c)
    out = []
    for baseline, chars in sorted(rows.items()):
        # A space is read back from the hole it leaves: writers differ in whether they put the character there.
        chars = sorted((c for c in chars if not c["c"].isspace()), key=lambda c: c["origin"][0])
        dots = [i for i, c in enumerate(chars) if c["c"] == "."]
        first_dot, last_dot = dots[0], dots[-1]
        words, previous = "", None
        for c in chars[:first_dot]:
            if previous and c["bbox"][0] - previous["bbox"][2] > 1:
                words += " "
            words += c["c"]
            previous = c
        out.append({"baseline": baseline, "title": " ".join(words.split()),
                    "number": "".join(c["c"] for c in chars[last_dot + 1:]).strip(),
                    "start": chars[0]["origin"][0], "title_end": chars[first_dot - 1]["bbox"][2],
                    "leader_start": chars[first_dot]["bbox"][0], "leader_end": chars[last_dot]["bbox"][2],
                    "number_end": chars[-1]["bbox"][2], "dots": len(dots)})
    return out
