import base64
import contextlib
import html
import io
import json
import math
import re
import threading
import time
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MIN_PIXELS = 112896
MAX_UPSCALE = 4
DEFAULT_MAX_TOKENS = 1024
BLOCKS_OF_A_PAGE_AT_ONCE = 256
NOT_RETRIED_BY_THE_CLIENT = {"declined": 422, "unknown_task": 422, "vendor_failed": 424}
MATH = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]", re.DOTALL)

SYSTEM = (
    "You transcribe one cropped region of a scanned Korean school mathematics page for a "
    "text-to-speech pipeline. Output only what is printed in the region, in reading order, "
    "exactly as printed. Do not solve, explain, translate, correct or describe anything, and do "
    "not wrap the output in a code fence. If the region holds nothing to transcribe, output "
    "nothing at all.")
TASKS = {
    "OCR:": (
        "Transcribe the text in this image. Keep its line breaks. Write each mathematical "
        "expression (an equation, a fraction, a power, a root, anything with a variable or an "
        "operator) in LaTeX between \\( and \\). Leave ordinary words, plain numbers, problem "
        "numbers and choice marks such as ①②③④⑤ as plain text."),
    "Formula Recognition:": (
        "This image is one displayed mathematical formula. Write it in LaTeX between \\[ and \\] "
        "and output nothing else."),
    "Table Recognition:": (
        "This image is a table. Write it as an HTML table using only <table>, <tr> and <td>, with "
        "rowspan and colspan where cells are merged. Leave empty cells empty. Write mathematical "
        "expressions inside cells in LaTeX between \\( and \\). Output the table and nothing else."),
}


class Declined(Exception):
    pass


class UnknownTask(Exception):
    pass


class Usage:
    def __init__(self):
        self._settled = threading.Condition()
        self._calls, self._with_the_vendor, self._page = [], 0, 0

    @contextlib.contextmanager
    def with_the_vendor(self):
        with self._settled:
            self._with_the_vendor += 1
            page = self._page
        try:
            yield page
        finally:
            with self._settled:
                self._with_the_vendor -= 1
                self._settled.notify_all()

    def add(self, call, page=None):
        with self._settled:
            if page is None or page == self._page:
                self._calls.append(call)

    def take(self, wait_s=0):
        with self._settled:
            self._settled.wait_for(lambda: not self._with_the_vendor, timeout=wait_s)
            calls, self._calls = self._calls, []
            self._page += 1
        return {"calls": len(calls), "failed": sum(1 for c in calls if not c["ok"]),
                "input_tokens": sum(c.get("input_tokens") or 0 for c in calls),
                "output_tokens": sum(c.get("output_tokens") or 0 for c in calls),
                "cut_short": sum(1 for c in calls if c.get("stop_reason") == "max_tokens"),
                "slowest_s": max((c["seconds"] for c in calls), default=0.0),
                "models": sorted({c["model_served"] for c in calls if c.get("model_served")})}


class _Table(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.cell = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append([])
            spans = {k: int(v) for k, v in attrs if k in ("rowspan", "colspan") and (v or "").isdigit()}
            self.cell = {"text": [], "rows": max(spans.get("rowspan", 1), 1),
                         "cols": max(spans.get("colspan", 1), 1)}
            self.rows[-1].append(self.cell)
        elif tag == "br" and self.cell is not None:
            self.cell["text"].append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"].append(data)


def html_to_otsl(text):
    if "<table" not in text.lower():
        return text
    table = _Table()
    table.feed(MATH.sub(lambda m: html.escape(html.unescape(m.group(0)), quote=False), text))
    grid = {}
    for r, row in enumerate(table.rows):
        c = 0
        for cell in row:
            while (r, c) in grid:
                c += 1
            words = " ".join("".join(cell["text"]).split())
            for dr in range(cell["rows"]):
                for dc in range(cell["cols"]):
                    grid[r + dr, c + dc] = ("<xcel>" if dr and dc else "<ucel>" if dr
                                            else "<lcel>" if dc else
                                            f"<fcel>{words}" if words else "<ecel>")
            c += cell["cols"]
    if not grid:
        return text
    height = max(r for r, _ in grid) + 1
    width = max(c for _, c in grid) + 1
    return "".join("".join(grid.get((r, c), "<ecel>") for c in range(width)) + "<nl>"
                   for r in range(height))


def at_least_as_large_as_the_ocr_model_sees(image):
    from PIL import Image
    with Image.open(io.BytesIO(image)) as picture:
        picture = picture.convert("RGB")
        scale = min(math.sqrt(MIN_PIXELS / (picture.width * picture.height)), MAX_UPSCALE)
        if scale > 1:
            picture = picture.resize((math.ceil(picture.width * scale), math.ceil(picture.height * scale)),
                                     Image.BICUBIC)
        out = io.BytesIO()
        picture.save(out, format="PNG")
        return out.getvalue(), "image/png"


def answer(read, request, usage=None):
    with usage.with_the_vendor() if usage is not None else contextlib.nullcontext() as page:
        image = task = None
        for part in request["messages"][-1]["content"]:
            if part.get("type") == "image_url":
                image = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
            elif part.get("type") == "text":
                task = part["text"]
        if task not in TASKS or image is None:
            raise UnknownTask(f"no instruction for the OCR task {task!r}")
        limit = request.get("max_completion_tokens") or request.get("max_tokens") or DEFAULT_MAX_TOKENS
        picture, media_type = at_least_as_large_as_the_ocr_model_sees(image)
        call = {"ok": False, "task": task}
        started = time.monotonic()
        try:
            text, used = read(picture, media_type, SYSTEM, TASKS[task], limit)
            call.update(used, ok=True)
        finally:
            call["seconds"] = round(time.monotonic() - started, 3)
            if usage is not None:
                usage.add(call, page)
    return html_to_otsl(text) if task == "Table Recognition:" else text


def _handler(read, model, usage):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, status, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _refuse(self, why, error):
            print(f"[hosted ocr] {why}: {type(error).__name__}: {error}", flush=True)
            self._send(NOT_RETRIED_BY_THE_CLIENT[why],
                       {"error": {"type": why, "message": f"{type(error).__name__}: {error}"[:500]}})

        def do_GET(self):
            if self.path.rstrip("/").endswith("/models"):
                self._send(200, {"object": "list", "data": [{"id": model, "object": "model"}]})
            else:
                self._send(404, {"error": {"message": f"no such path: {self.path}"}})

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            if not self.path.rstrip("/").endswith("/chat/completions"):
                return self._send(404, {"error": {"message": f"no such path: {self.path}"}})
            try:
                text = answer(read, request, usage)
            except Declined as e:
                return self._refuse("declined", e)
            except UnknownTask as e:
                return self._refuse("unknown_task", e)
            except Exception as e:
                return self._refuse("vendor_failed", e)
            self._send(200, {"id": f"chatcmpl-{time.time_ns()}", "object": "chat.completion",
                             "created": int(time.time()), "model": model,
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": text}}]})

    return Handler


def one_reader_per(at_once, read):
    gate = threading.BoundedSemaphore(at_once)

    def limited(*block):
        with gate:
            return read(*block)

    return limited


class _Adapter(ThreadingHTTPServer):
    request_queue_size = BLOCKS_OF_A_PAGE_AT_ONCE
    daemon_threads = True


def serve(read, model, port=0, at_once=None):
    usage = Usage()
    if at_once:
        read = one_reader_per(at_once, read)
    server = _Adapter(("127.0.0.1", port), _handler(read, model, usage))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/v1", usage
