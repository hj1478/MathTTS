"""Split one OCR'd page into its numbered problems, with where each one is.

PaddleOCR-VL's layout model (PP-DocLayoutV3) returns the page as blocks, each
with a label, a bounding box and its text, in reading order. They are in the
`<stem>_res.json` that ocr_vl.run_image saves next to the markdown:

    {"width": 1458, "height": 2064, "parsing_res_list": [
        {"block_label": "text", "block_bbox": [116, 278, 529, 312],
         "block_order": 3, "block_content": "1. 다음 수에 대한 설명으로 옳지 않은 것은?"},
        {"block_label": "display_formula", ...}, ...]}

A block whose text starts with a problem number ("1.", "2)", "문제 3") opens a
new problem, and the blocks after it belong to it until the next number. The
number must go up, so a choice like "1)" inside problem 4 does not split it,
and "1.23은" (a decimal) is not a number label. Every problem on a page is
numbered the same way as the first one, so once the page uses "1.", a "3)"
sub-item or a "3번 학생" line inside a problem is not a new problem either.

A worksheet in sections ("7-1. 유리수와 순환소수", "7-2. 일차함수") starts its
numbers again under each heading. So right after a section heading, and only
there, a "1." opens a new problem although the number went down. Its label
carries the section ("2-1": the first problem of the page's second section) so
that labels stay unique on the page. A heading that starts further in than
the problem's own first line ("조건" over a box of conditions, a note beside the
problem) is not a section heading: when the numbers simply go on after it, the
text under it stays with the problem it is in.

Some books print the number with no mark at all ("34 삼차방정식 …"). That is
only tried when the page has no marked numbers, since a bare number at the
start of a line is much more often part of the text. Last comes a number alone
on the first line of a block (a textbook's exercises), and only if every such
number has text under it.

Pure, with no OCR or Modal import, so tests/test_problems.py can check it locally.
"""
import json
import re
from pathlib import Path

# Page furniture, never part of a problem.
SKIP_LABELS = {"header", "footer", "number", "footnote", "header_image", "footer_image",
               "aside_text", "seal", "doc_title"}
# Blocks with no text that still show part of a problem (a figure), so they
# belong in its highlight.
PICTURE_LABELS = {"image", "chart", "figure"}
# "1." "12)" "[3]" "3번" "문제 4", but not "1.23" or "1.5배"
NUMBER = re.compile(r"^\s*(?:\[\s*(\d{1,3})\s*\]|(\d{1,3})\s*([.)．]|번)(?!\d)|문제\s*(\d{1,3}))")
# A problem number jumps by at most this much: a larger jump is more likely a
# number inside the text (a year, a page number) than the next problem.
MAX_JUMP = 10
# "34 삼차방정식", "10 (13+5i)": a bare number, a space, then the text. Not
# "30 ① 31 ④" (an answer key), "3 + 4", "30 분 동안" or "2 cm".
BARE = re.compile(r"^\s*(\d{1,3})[ \t]+(?=[가-힣A-Za-z$(\[\\])"
                  r"(?!(?:개|명|분|초|시간|일|월|년|원|배|번째|회|점|도|쪽|살|권|장|대|"
                  r"km|cm|mm|m|kg|g|L|mL)(?![가-힣A-Za-z]))")


# "3", "4 ☀☀☀": a number on a line of its own, with at most a row of marks
# after it (a textbook's difficulty stars); the problem's text starts on the next line
ALONE = re.compile(r"^\s*(\d{1,2})[ \t]*[^\w\s$\\(\[]{0,6}[ \t]*(?=\n|$)")


def _label(text, bare=False):
    """(number, style) of the problem label a text starts with, or (None, None).
    The style is how it is written: "[]", ".", ")", "번" or "문제"; with `bare`,
    only a number with no mark counts (style "")."""
    if bare:
        m = (ALONE if bare == "alone" else BARE).match(text or "")
        return (int(m.group(1)), "") if m else (None, None)
    m = NUMBER.match(text or "")
    if not m:
        return None, None
    bracket, plain, mark, word = m.groups()
    if bracket:
        return int(bracket), "[]"
    if plain:
        return int(plain), "." if mark == "．" else mark
    return int(word), "문제"


def _opens(text, last, style, bare=False, restart=False):
    """The label's (number, style) if text starts the next problem, else None:
    the number goes up by at most MAX_JUMP and is written like the first one.
    With `restart` (a section heading came just before), a 1 also opens."""
    n, st = _label(text, bare)
    if n is None or (style is not None and st != style):
        return None
    if last is not None and not last < n <= last + MAX_JUMP and not (restart and n == 1):
        return None
    return n, st


def _merge(boxes):
    """Union the boxes that share any horizontal range: one rectangle per column."""
    out = []
    for b in boxes:
        b = list(b)
        merged = True
        while merged:
            merged = False
            for o in out:
                if b[0] < o[2] and o[0] < b[2]:  # x ranges overlap
                    out.remove(o)
                    b = [min(b[0], o[0]), min(b[1], o[1]), max(b[2], o[2]), max(b[3], o[3])]
                    merged = True
                    break
        out.append(b)
    return out


def _pieces(b, after, style, bare=False, restart=False):
    """One block -> [(bbox, text)]: split where a line starts the next problem
    number. OCR sometimes runs the end of one problem and the start of the next
    into one block, or an intro ("[1~2] 다음을 읽고") and problem 1; the box is
    cut at the same line, in proportion."""
    text = (b.get("block_content") or "").strip()
    bbox = b["block_bbox"]
    if bare == "alone":
        # A number alone on a line inside a block is far more often data (a list
        # of numbers, an answer) than a problem number: only a block's first line counts.
        return [(bbox, text)]
    lines = text.split("\n")
    cuts, last = [0], after
    for i, line in enumerate(lines):
        opened = _opens(line, last, style, bare, restart)
        if opened:
            if i:
                cuts.append(i)
            last, style = opened
            restart = False
    if len(cuts) == 1:
        return [(bbox, text)]
    x0, y0, x1, y1 = bbox
    out = []
    for k, c in enumerate(cuts):
        e = cuts[k + 1] if k + 1 < len(cuts) else len(lines)
        top = y0 + (y1 - y0) * c / len(lines)
        bottom = y0 + (y1 - y0) * e / len(lines)
        out.append(([x0, round(top), x1, round(bottom)], "\n".join(lines[c:e]).strip()))
    return out


def _owner(problems, bbox):
    """For a block outside the reading order (a figure, a table): the problem
    that starts above it in the same column, or else the nearest start."""
    # a problem's text can continue into the next column, so any of its boxes counts
    above = [(o[1], i) for i, p in enumerate(problems) for o in p["boxes"]
             if bbox[0] < o[2] and o[0] < bbox[2] and o[1] <= bbox[1]]
    if above:
        return problems[max(above)[1]]
    start = [p["boxes"][0] for p in problems]
    # At the top of a column, above the first problem that starts there: it is
    # the rest of the problem before that one, which began in the column before
    # (its own text up here may be a figure, or nothing the OCR kept).
    below = [(o[1], i) for i, o in enumerate(start)
             if bbox[0] < o[2] and o[0] < bbox[2] and o[1] > bbox[1]]
    if below and min(below)[1] > 0:
        return problems[min(below)[1] - 1]
    return problems[min(range(len(problems)),
                        key=lambda i: abs(start[i][1] - bbox[1]) + abs(start[i][0] - bbox[0]))]


def _rows(blocks):
    """Blocks top to bottom, and left to right within a row: boxes whose middles
    are within half a box height of the row's first one are one row."""
    out, row = [], []
    for b in sorted(blocks, key=lambda b: b["block_bbox"][1] + b["block_bbox"][3]):
        x0, y0, x1, y1 = b["block_bbox"]
        if row:
            r = row[0]["block_bbox"]
            if abs((y0 + y1) - (r[1] + r[3])) / 2 > 0.5 * min(y1 - y0, r[3] - r[1]):
                out += sorted(row, key=lambda b: b["block_bbox"][0])
                row = []
        row.append(b)
    return out + sorted(row, key=lambda b: b["block_bbox"][0])


def _slot(at, bbox):
    """Where a block outside the reading order goes among a problem's parts,
    whose boxes are `at`: after the last part above it in its column (or to its
    left on the same row), else before the first part below it in its column,
    else at the end (the problem has nothing in this column)."""
    mid = (bbox[1] + bbox[3]) / 2
    col = [i for i, o in enumerate(at) if bbox[0] < o[2] and o[0] < bbox[2]]
    row = [i for i, o in enumerate(at) if o[1] <= mid <= o[3] and o[0] < bbox[0]
           and min(o[3], bbox[3]) - max(o[1], bbox[1]) > 0.5 * (bbox[3] - bbox[1])]
    before = [i for i in col if (at[i][1] + at[i][3]) / 2 <= mid and at[i][1] <= bbox[1]] + row
    if before:
        return max(before) + 1
    return min(col) if col else len(at)


def split(res):
    """OCR result dict -> the page's problems; see _split. Marked numbers
    ("1.", "2)") first, bare ones ("34 삼차방정식") only if there are none, and
    last a number alone on its line (a textbook's exercise page)."""
    return _split(res) or _split(res, bare=True) or _split(res, bare="alone")


# a heading that opens the answer key ("정답", "정답 및 해설", "Answer key")
ANSWERS = re.compile(r"\s*(?:#+\s*)?(?:정답(?!률)|해답|모범\s*답안|answer\s*key|answers\b)", re.I)


def _add(problem, pieces):
    """Put (bbox, text) pieces at the end of a problem."""
    for bbox, text in pieces:
        problem["boxes"].append(bbox)
        if text:
            problem["parts"].append(text)
            problem["at"].append(bbox)


def _split(res, bare=False):
    """OCR result dict -> [{"label": "1", "boxes": [[x0, y0, x1, y1], ...], "text": md}].

    Boxes are fractions of the page width and height (0..1), so they still fit
    when the client shows a resized copy of the photo. Returns [] when the page
    has fewer than two numbered problems: then it is read as one piece.
    """
    w, h = res.get("width") or 0, res.get("height") or 0
    blocks = [b for b in res.get("parsing_res_list") or []
              if (b.get("block_label") or "") not in SKIP_LABELS
              and len(b.get("block_bbox") or ()) == 4
              # an empty text block is OCR noise, and its box would stretch the highlight
              and ((b.get("block_content") or "").strip()
                   or b.get("block_label") in PICTURE_LABELS)]
    if not w or not h or not blocks:
        return []
    ordered = sorted((b for b in blocks if b.get("block_order") is not None),
                     key=lambda b: b["block_order"])
    # figures and tables come without a reading order: placed by position below
    loose = [b for b in blocks if b.get("block_order") is None]
    problems, lead = [], []  # lead: text before the first number
    last = style = None
    restart, section = False, 1  # section: which run of numbers this is, from 1
    pending = []  # (bbox, text) under a section heading, before its first number
    left = 0       # the left edge of the line that opened the last problem
    boxed = False  # the heading `pending` is under sits inside that problem
    for b in ordered:
        if (problems and b.get("block_label") == "paragraph_title"
                and ANSWERS.match(b.get("block_content") or "")):
            # the answer key: not read to someone still solving the problems
            key = b["block_bbox"]
            # nor is what lies under its heading outside the reading order (a
            # table of answers): below the heading's top and not in a column left of it
            loose = [o for o in loose
                     if not (o["block_bbox"][1] >= key[1] and o["block_bbox"][2] > key[0])]
            break
        for bbox, text in _pieces(b, last, style, bare, restart):
            opened = _opens(text, last, style, bare, restart)
            if opened:
                if last is not None and opened[0] <= last:  # the numbers start again
                    section += 1
                elif boxed:
                    # The numbers go on and the heading was indented: a box inside
                    # the problem before ("조건", a note beside it), not a section.
                    # The text under it is that problem's, not this one's.
                    _add(problems[-1], pending)
                    pending = []
                last, style = opened
                restart, boxed, left = False, False, bbox[0]
                if bare:  # "34 삼차방정식" -> "34. 삼차방정식": heard as a number, then a pause
                    text = (ALONE if bare == "alone" else BARE).sub(
                        lambda m: f"{m.group(1)}. ", text, count=1)
                problems.append({"label": str(last) if section == 1 else f"{section}-{last}",
                                 "boxes": [b_ for b_, _ in pending] + [bbox],
                                 "parts": [t for _, t in pending if t] + [text],
                                 "at": [b_ for b_, t in pending if t] + [bbox]})
                pending = []
            elif b.get("block_label") == "paragraph_title" and bare != "alone":
                # a section heading ("서술형", "7-2. 일차함수"), not problem text;
                # the numbers may start again under it
                if problems and not restart:
                    # a section heading starts at the problems' left edge or left
                    # of it; one that starts further in is part of the problem
                    boxed = b["block_bbox"][0] > left + 0.02 * w
                restart = bool(problems)
                continue
            elif restart:
                # the section's own introduction ("표기 대상: …"): it goes with the
                # section's first problem, not with the last one of the section before
                pending.append((bbox, text))
            elif problems:
                problems[-1]["boxes"].append(bbox)
                if text:
                    problems[-1]["parts"].append(text)
                    problems[-1]["at"].append(bbox)
            else:
                lead.append((bbox, text))
    if len(problems) < 2:
        return []
    if bare == "alone" and not all(len(p["parts"]) > 1 or "\n" in p["parts"][0].strip()
                                   for p in problems):
        # A number with nothing under it is a number in the problem ("12", "15"
        # in the cells of a table), not a problem: the page is read as one piece.
        return []
    _add(problems[-1], pending)  # a heading with no numbered problem under it
    # top to bottom, and left to right along a row, so that several of them
    # that land in one problem ("① 4", "② 5", … under a figure) keep their order
    loose = _rows(loose)
    owners = [_owner(problems, b["block_bbox"]) for b in loose]  # before any of them is placed
    for b, p in zip(loose, owners):
        p["boxes"].append(b["block_bbox"])
        text = (b.get("block_content") or "").strip()
        # A table's cells are problem data (a frequency table, a number list): its
        # HTML goes along and normalize.py turns it into cell text, one line per
        # row, as it does for a page read whole. Other markup ("<div><img>") is
        # figure scaffolding and stays out.
        if text and (not text.startswith("<") or b.get("block_label") == "table"):
            i = _slot(p["at"], b["block_bbox"])
            p["parts"].insert(i, text)
            p["at"].insert(i, b["block_bbox"])
    # Text before the first number ("[1~3] 다음을 읽고 …") is read with problem 1.
    if lead:
        problems[0]["boxes"][:0] = [b for b, _ in lead]
        problems[0]["parts"][:0] = [t for _, t in lead if t]
    angle = (res.get("doc_preprocessor_res") or {}).get("angle") or 0
    return [{
        "label": p["label"],
        "boxes": [_unturn([round(x0 / w, 4), round(y0 / h, 4), round(x1 / w, 4), round(y1 / h, 4)], angle)
                  for x0, y0, x1, y1 in _merge(p["boxes"])],
        "text": "\n\n".join(p["parts"]),
    } for p in problems]


def _unturn(box, angle):
    """A box (fractions) on the page as the OCR turned it -> on the image as uploaded.

    For a camera photo the OCR first turns a sideways or upside-down page
    upright (ocr_vl.run_image(photo=True)), by `angle` degrees counter-clockwise
    (0, 90, 180, 270; -1 = not looked at), and its boxes are on the turned page.
    The client draws them on the photo it sent. The flattening that follows the
    turn is not undone: on a curled page a box can sit a little off.
    """
    x0, y0, x1, y1 = box
    f = lambda v: round(1 - v, 4)
    if angle == 90:
        return [f(y1), x0, f(y0), x1]
    if angle == 180:
        return [f(x1), f(y1), f(x0), f(y0)]
    if angle == 270:
        return [y0, f(x1), y1, f(x0)]
    return box


def split_dir(ocr_dir):
    """split() on the OCR result JSON in ocr_dir; [] if there is none or it is unreadable."""
    found = sorted(Path(ocr_dir).glob("*_res.json"))
    if len(found) != 1:
        return []  # none, or more than one page: read as one piece
    try:
        return split(json.loads(found[0].read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return []
