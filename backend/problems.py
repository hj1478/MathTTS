import json
import re
from pathlib import Path

SKIP_LABELS = {"header", "footer", "number", "footnote", "header_image", "footer_image",
               "aside_text", "seal", "doc_title"}
PICTURE_LABELS = {"image", "chart", "figure"}
NUMBER = re.compile(r"^\s*(?:\[\s*(\d{1,3})\s*\]|(\d{1,3})\s*([.)．]|번)(?!\d)|문제\s*(\d{1,3}))")
MAX_JUMP = 10
BARE = re.compile(r"^\s*(\d{1,3})[ \t]+(?=[가-힣A-Za-z$(\[\\])"
                  r"(?!(?:개|명|분|초|시간|일|월|년|원|배|번째|회|점|도|쪽|살|권|장|대|"
                  r"km|cm|mm|m|kg|g|L|mL)(?![가-힣A-Za-z]))")
ALONE = re.compile(r"^\s*(\d{1,2})[ \t]*[^\w\s$\\(\[]{0,6}[ \t]*(?=\n|$)")


def _label(text, bare=False):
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
    n, st = _label(text, bare)
    if n is None or (style is not None and st != style):
        return None
    if last is not None and not last < n <= last + MAX_JUMP and not (restart and n == 1):
        return None
    return n, st


def _merge(boxes):
    out = []
    for b in boxes:
        b = list(b)
        merged = True
        while merged:
            merged = False
            for o in out:
                if b[0] < o[2] and o[0] < b[2]:
                    out.remove(o)
                    b = [min(b[0], o[0]), min(b[1], o[1]), max(b[2], o[2]), max(b[3], o[3])]
                    merged = True
                    break
        out.append(b)
    return out


def _pieces(b, after, style, bare=False, restart=False):
    text = (b.get("block_content") or "").strip()
    bbox = b["block_bbox"]
    if bare == "alone":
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
    above = [(o[1], i) for i, p in enumerate(problems) for o in p["boxes"]
             if bbox[0] < o[2] and o[0] < bbox[2] and o[1] <= bbox[1]]
    if above:
        return problems[max(above)[1]]
    start = [p["boxes"][0] for p in problems]
    below = [(o[1], i) for i, o in enumerate(start)
             if bbox[0] < o[2] and o[0] < bbox[2] and o[1] > bbox[1]]
    if below and min(below)[1] > 0:
        return problems[min(below)[1] - 1]
    return problems[min(range(len(problems)),
                        key=lambda i: abs(start[i][1] - bbox[1]) + abs(start[i][0] - bbox[0]))]


def _rows(blocks):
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
    mid = (bbox[1] + bbox[3]) / 2
    col = [i for i, o in enumerate(at) if bbox[0] < o[2] and o[0] < bbox[2]]
    row = [i for i, o in enumerate(at) if o[1] <= mid <= o[3] and o[0] < bbox[0]
           and min(o[3], bbox[3]) - max(o[1], bbox[1]) > 0.5 * (bbox[3] - bbox[1])]
    before = [i for i in col if (at[i][1] + at[i][3]) / 2 <= mid and at[i][1] <= bbox[1]] + row
    if before:
        return max(before) + 1
    return min(col) if col else len(at)


def split(res):
    return _split(res) or _split(res, bare=True) or _split(res, bare="alone")


ANSWERS = re.compile(r"\s*(?:#+\s*)?(?:정답(?!률)|해답|모범\s*답안|answer\s*key|answers\b)", re.I)


def _add(problem, pieces):
    for bbox, text in pieces:
        problem["boxes"].append(bbox)
        if text:
            problem["parts"].append(text)
            problem["at"].append(bbox)


def _split(res, bare=False):
    w, h = res.get("width") or 0, res.get("height") or 0
    blocks = [b for b in res.get("parsing_res_list") or []
              if (b.get("block_label") or "") not in SKIP_LABELS
              and len(b.get("block_bbox") or ()) == 4
              and ((b.get("block_content") or "").strip()
                   or b.get("block_label") in PICTURE_LABELS)]
    if not w or not h or not blocks:
        return []
    ordered = sorted((b for b in blocks if b.get("block_order") is not None),
                     key=lambda b: b["block_order"])
    loose = [b for b in blocks if b.get("block_order") is None]
    problems, lead = [], []
    last = style = None
    restart, section = False, 1
    pending = []
    left = 0
    boxed = False
    for b in ordered:
        if (problems and b.get("block_label") == "paragraph_title"
                and ANSWERS.match(b.get("block_content") or "")):
            key = b["block_bbox"]
            loose = [o for o in loose
                     if not (o["block_bbox"][1] >= key[1] and o["block_bbox"][2] > key[0])]
            break
        for bbox, text in _pieces(b, last, style, bare, restart):
            opened = _opens(text, last, style, bare, restart)
            if opened:
                if last is not None and opened[0] <= last:
                    section += 1
                elif boxed:
                    _add(problems[-1], pending)
                    pending = []
                last, style = opened
                restart, boxed, left = False, False, bbox[0]
                if bare:
                    text = (ALONE if bare == "alone" else BARE).sub(
                        lambda m: f"{m.group(1)}. ", text, count=1)
                problems.append({"label": str(last) if section == 1 else f"{section}-{last}",
                                 "boxes": [b_ for b_, _ in pending] + [bbox],
                                 "parts": [t for _, t in pending if t] + [text],
                                 "at": [b_ for b_, t in pending if t] + [bbox]})
                pending = []
            elif b.get("block_label") == "paragraph_title" and bare != "alone":
                if problems and not restart:
                    boxed = b["block_bbox"][0] > left + 0.02 * w
                restart = bool(problems)
                continue
            elif restart:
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
        return []
    _add(problems[-1], pending)
    loose = _rows(loose)
    owners = [_owner(problems, b["block_bbox"]) for b in loose]
    for b, p in zip(loose, owners):
        p["boxes"].append(b["block_bbox"])
        text = (b.get("block_content") or "").strip()
        if text and (not text.startswith("<") or b.get("block_label") == "table"):
            i = _slot(p["at"], b["block_bbox"])
            p["parts"].insert(i, text)
            p["at"].insert(i, b["block_bbox"])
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
    found = sorted(Path(ocr_dir).glob("*_res.json"))
    if len(found) != 1:
        return []
    try:
        return split(json.loads(found[0].read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return []
