import base64
import io
import json
import socket
import sys
import threading
import time
import types
import urllib.error
import urllib.request

import pytest
from PIL import Image

from experiments.ocr_routes import hosted
from pipeline import ocr_vl

RETRIED_BY_THE_OPENAI_CLIENT = {408, 409, 429} | set(range(500, 600))


def _picture(width, height):
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="JPEG")
    return out.getvalue()


def _request(task="OCR:", picture=None, **extra):
    url = "data:image/jpeg;base64," + base64.b64encode(picture or _picture(600, 400)).decode("ascii")
    return {"model": "reader", "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": task}]}], **extra}


def _post(base, request):
    call = urllib.request.Request(f"{base}/chat/completions", json.dumps(request).encode("utf-8"),
                                  {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=30) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _reading(text, **used):
    seen = []

    def read(picture, media_type, system, task, max_tokens):
        seen.append({"picture": picture, "media_type": media_type, "system": system, "task": task,
                     "max_tokens": max_tokens})
        return text, used
    return read, seen


def test_a_table_is_handed_to_paddle_in_the_cell_marks_it_turns_into_html():
    table = ('<table><tr><td>줄기</td><td colspan="3">잎</td></tr>'
             "<tr><td>1</td><td>3</td><td>5</td><td></td></tr></table>")
    assert hosted.html_to_otsl(table) == ("<fcel>줄기<fcel>잎<lcel><lcel><nl>"
                                          "<fcel>1<fcel>3<fcel>5<ecel><nl>")


def test_a_cell_merged_downwards_and_sideways_keeps_its_place_in_every_row():
    table = ('<table><tr><td rowspan="2" colspan="2">가</td><td>나</td></tr>'
             "<tr><td>다</td></tr><tr><td>1</td><td>2</td><td>3</td></tr></table>")
    assert hosted.html_to_otsl(table) == ("<fcel>가<lcel><fcel>나<nl>"
                                          "<ucel><xcel><fcel>다<nl>"
                                          "<fcel>1<fcel>2<fcel>3<nl>")


def test_a_short_row_is_filled_with_empty_cells_and_cell_text_is_one_line():
    table = "<table><tr><th>x</th><th>y</th></tr><tr><td>1<br>2\n 3</td></tr></table>"
    assert hosted.html_to_otsl(table) == "<fcel>x<fcel>y<nl><fcel>1 2 3<ecel><nl>"


def test_a_less_than_sign_inside_a_cells_math_is_not_taken_for_a_tag():
    table = "<table><tr><td>\\(a<b\\)</td><td>\\(x&gt;0\\)</td><td>a &lt; b</td></tr></table>"
    assert hosted.html_to_otsl(table) == "<fcel>\\(a<b\\)<fcel>\\(x>0\\)<fcel>a < b<nl>"


@pytest.mark.parametrize("text", ["표가 아닌 글", "", "<p>1</p>", "<table></table>"])
def test_an_answer_without_a_table_in_it_is_left_as_it_is(text):
    assert hosted.html_to_otsl(text) == text


def test_each_kind_of_block_gets_its_own_instruction_and_the_callers_token_limit():
    read, seen = _reading("\\(x\\)")
    for task in hosted.TASKS:
        assert hosted.answer(read, _request(task, max_completion_tokens=640)) == "\\(x\\)"
    assert [s["task"] for s in seen] == list(hosted.TASKS.values())
    assert len(set(hosted.TASKS.values())) == 3
    assert {s["max_tokens"] for s in seen} == {640}
    assert {s["system"] for s in seen} == {hosted.SYSTEM}


def test_the_three_kinds_of_block_paddle_sends_are_each_told_what_that_kind_is():
    assert set(hosted.TASKS) == {"OCR:", "Formula Recognition:", "Table Recognition:"}
    assert "Keep its line breaks" in hosted.TASKS["OCR:"]
    assert "one displayed mathematical formula" in hosted.TASKS["Formula Recognition:"]
    assert "HTML table" in hosted.TASKS["Table Recognition:"]


def test_a_caller_that_names_no_token_limit_gets_the_one_the_pipeline_gives_its_own_model():
    read, seen = _reading("x")
    hosted.answer(read, _request())
    hosted.answer(read, _request(max_tokens=320))
    assert [s["max_tokens"] for s in seen] == [ocr_vl.MAX_NEW_TOKENS, 320]


def test_only_a_table_block_is_rewritten_as_cell_marks():
    read, _ = _reading("<table><tr><td>1</td></tr></table>")
    assert hosted.answer(read, _request("Table Recognition:")) == "<fcel>1<nl>"
    assert hosted.answer(read, _request("OCR:")) == "<table><tr><td>1</td></tr></table>"


def test_a_task_nobody_wrote_an_instruction_for_is_an_error_not_a_guess():
    read, seen = _reading("x")
    with pytest.raises(hosted.UnknownTask):
        hosted.answer(read, _request("Chart Recognition:"))
    with pytest.raises(hosted.UnknownTask):
        hosted.answer(read, {"messages": [{"role": "user", "content": [{"type": "text", "text": "OCR:"}]}]})
    assert seen == []


@pytest.mark.parametrize("size, expected", [((400, 100), (672, 168)), ((100, 20), (400, 80)),
                                           ((1200, 900), (1200, 900))])
def test_a_small_block_is_enlarged_to_what_the_ocr_model_would_see_and_no_more_than_four_times(size, expected):
    read, seen = _reading("x")
    hosted.answer(read, _request(picture=_picture(*size)))
    assert seen[0]["media_type"] == "image/png"
    assert Image.open(io.BytesIO(seen[0]["picture"])).format == "PNG"
    assert Image.open(io.BytesIO(seen[0]["picture"])).size == expected
    assert expected[0] * expected[1] >= min(hosted.MIN_PIXELS, size[0] * size[1] * hosted.MAX_UPSCALE ** 2)


def test_the_answer_comes_back_the_way_paddles_client_reads_it():
    read, seen = _reading("1. 문제", input_tokens=200, output_tokens=7, model_served="m-1", stop_reason="end_turn")
    base, usage = hosted.serve(read, "the vendor's model")
    status, body = _post(base, _request(max_completion_tokens=64))
    assert status == 200 and body["choices"][0]["message"]["content"] == "1. 문제"
    assert body["model"] == "the vendor's model"
    with urllib.request.urlopen(f"{base}/models", timeout=30) as reply:
        assert json.loads(reply.read())["data"][0]["id"] == "the vendor's model"
    elsewhere = urllib.request.Request(f"{base}/completions", json.dumps(_request()).encode("utf-8"),
                                       {"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(elsewhere, timeout=30)
    assert refused.value.code == 404 and len(seen) == 1
    assert usage.take() == {"calls": 1, "failed": 0, "input_tokens": 200, "output_tokens": 7,
                            "cut_short": 0, "slowest_s": pytest.approx(0, abs=5), "models": ["m-1"]}
    assert usage.take()["calls"] == 0


def test_blocks_are_read_at_the_same_time():
    together = threading.Barrier(3, timeout=20)

    def read(picture, media_type, system, task, max_tokens):
        together.wait()
        return "x", {}
    base, usage = hosted.serve(read, "reader")
    replies = []
    callers = [threading.Thread(target=lambda: replies.append(_post(base, _request())[0])) for _ in range(3)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(30)
    assert replies == [200, 200, 200] and usage.take()["calls"] == 3


@pytest.mark.parametrize("failure, why", [(hosted.Declined("no"), "declined"),
                                         (RuntimeError("rate limited after retries"), "vendor_failed")])
def test_a_block_the_vendor_did_not_read_fails_the_page_once_and_is_counted(failure, why):
    def read(picture, media_type, system, task, max_tokens):
        raise failure
    base, usage = hosted.serve(read, "reader")
    status, body = _post(base, _request())
    assert status == hosted.NOT_RETRIED_BY_THE_CLIENT[why] and body["error"]["type"] == why
    assert status not in RETRIED_BY_THE_OPENAI_CLIENT
    assert usage.take() == {"calls": 1, "failed": 1, "input_tokens": 0, "output_tokens": 0,
                            "cut_short": 0, "slowest_s": pytest.approx(0, abs=5), "models": []}


def test_a_block_cut_off_at_the_token_limit_is_counted():
    read, _ = _reading("1 2 1 2", stop_reason="max_tokens", input_tokens=10, output_tokens=1024)
    base, usage = hosted.serve(read, "reader")
    assert _post(base, _request())[0] == 200
    assert usage.take()["cut_short"] == 1


def test_the_slowest_block_of_a_page_is_kept_with_the_seconds_it_took():
    def read(picture, media_type, system, task, max_tokens):
        if task == hosted.TASKS["Table Recognition:"]:
            time.sleep(0.2)
        return "x", {}
    usage = hosted.Usage()
    for task in ("OCR:", "Table Recognition:", "OCR:"):
        hosted.answer(read, _request(task), usage)
    assert 0.2 <= usage.take()["slowest_s"] < 20


def test_a_block_still_with_the_vendor_is_waited_for_before_the_pages_blocks_are_counted():
    asked, answered = threading.Event(), threading.Event()

    def read(picture, media_type, system, task, max_tokens):
        asked.set()
        answered.wait(20)
        return "x", {"input_tokens": 50}
    base, usage = hosted.serve(read, "reader")
    caller = threading.Thread(target=lambda: _post(base, _request()), daemon=True)
    caller.start()
    assert asked.wait(20)
    threading.Timer(0.2, answered.set).start()
    assert usage.take(wait_s=20) == {"calls": 1, "failed": 0, "input_tokens": 50, "output_tokens": 0,
                                     "cut_short": 0, "slowest_s": pytest.approx(0.2, abs=5), "models": []}
    caller.join(20)


def test_a_block_that_ends_after_its_page_was_counted_is_not_counted_with_the_next_page():
    begun, finish = threading.Event(), threading.Event()

    def read(picture, media_type, system, task, max_tokens):
        begun.set()
        finish.wait(20)
        return "x", {"input_tokens": 400, "output_tokens": 30}
    usage = hosted.Usage()
    block = threading.Thread(target=hosted.answer, args=(read, _request(), usage))
    block.start()
    assert begun.wait(20)
    assert usage.take()["calls"] == 0
    finish.set()
    block.join(20)
    assert usage.take()["calls"] == 0


def test_a_block_being_made_ready_for_the_vendor_is_waited_for_like_one_already_there(monkeypatch):
    begun, finish = threading.Event(), threading.Event()

    def enlarge(image):
        begun.set()
        finish.wait(20)
        return image, "image/png"
    monkeypatch.setattr(hosted, "at_least_as_large_as_the_ocr_model_sees", enlarge)
    read, _ = _reading("x", input_tokens=70)
    usage = hosted.Usage()
    block = threading.Thread(target=hosted.answer, args=(read, _request(), usage))
    block.start()
    assert begun.wait(20)
    threading.Timer(0.2, finish.set).start()
    assert usage.take(wait_s=20)["input_tokens"] == 70
    block.join(20)


def test_every_block_of_a_page_can_connect_before_the_adapter_has_taken_the_first(monkeypatch):
    loops = []
    monkeypatch.setattr(hosted.threading, "Thread",
                        lambda target, daemon: types.SimpleNamespace(start=lambda: loops.append(target)))
    base, usage = hosted.serve(lambda *block: ("", {}), "reader")
    port = int(base.rsplit(":", 1)[1].split("/")[0])
    connected = []
    try:
        for _ in range(100):
            connected.append(socket.create_connection(("127.0.0.1", port), timeout=0.5))
    finally:
        for connection in connected:
            connection.close()
        loops[0].__self__.server_close()
    assert len(connected) == 100


def _loading(monkeypatch):
    asked = []
    fake = types.ModuleType("paddleocr")
    fake.PaddleOCRVL = lambda **options: asked.append(options) or object()
    monkeypatch.setitem(sys.modules, "paddleocr", fake)
    monkeypatch.setattr(ocr_vl, "_pipeline", None)
    monkeypatch.setattr(ocr_vl, "_photo_models", False)
    return asked


def test_without_a_server_address_the_model_is_loaded_exactly_as_before(monkeypatch):
    monkeypatch.delenv("MATHTTS_OCR_URL", raising=False)
    asked = _loading(monkeypatch)
    ocr_vl.pipeline("gpu", photo_models=True)
    assert asked == [{"vl_rec_backend": "native", "device": "gpu", "use_doc_orientation_classify": True,
                      "use_doc_unwarping": True, "use_seal_recognition": False,
                      "use_chart_recognition": False}]
    monkeypatch.setenv("MATHTTS_OCR_URL", "")
    assert ocr_vl.recognizer() == {"vl_rec_backend": "native"}


def test_with_a_server_address_every_block_goes_to_that_server_by_name(monkeypatch):
    monkeypatch.setenv("MATHTTS_OCR_URL", "http://127.0.0.1:8118/v1")
    asked = _loading(monkeypatch)
    ocr_vl.pipeline("cpu")
    assert {k: v for k, v in asked[0].items() if k.startswith("vl_rec")} == {
        "vl_rec_backend": "vllm-server", "vl_rec_server_url": "http://127.0.0.1:8118/v1",
        "vl_rec_api_model_name": "PaddleOCR-VL-1.8-0.9B"}
    monkeypatch.setenv("MATHTTS_OCR_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(ocr_vl, "_pipeline", None)
    ocr_vl.pipeline("cpu")
    assert asked[1]["vl_rec_api_model_name"] == "claude-haiku-5-5"
    assert {k: v for k, v in asked[1].items() if not k.startswith("vl_rec")} == {
        "device": "cpu", "use_doc_orientation_classify": False, "use_doc_unwarping": False,
        "use_seal_recognition": False, "use_chart_recognition": False}


def _claude(monkeypatch, *replies):
    anthropic = pytest.importorskip("anthropic")
    from experiments.ocr_routes import claude_reader
    made, sent = [], []

    class Client:
        def __init__(self, **options):
            made.append(options)
            self.messages = self

        def create(self, **request):
            sent.append(request)
            return replies[len(sent) - 1]
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return claude_reader, made, sent


def _message(*blocks, stop_reason="end_turn"):
    return types.SimpleNamespace(
        content=[types.SimpleNamespace(type=kind, text=text) for kind, text in blocks],
        stop_reason=stop_reason, model="the model that answered",
        usage=types.SimpleNamespace(input_tokens=321, output_tokens=12))


def test_a_block_is_sent_to_haiku_as_a_picture_with_thinking_off_and_no_sampling_settings(monkeypatch):
    claude_reader, made, sent = _claude(monkeypatch, _message(("text", "1. 문제")))
    text, used = claude_reader.reader()(b"png bytes", "image/png", "system words", "task words", 1024)
    assert text == "1. 문제"
    assert used == {"model_served": "the model that answered", "stop_reason": "end_turn",
                    "input_tokens": 321, "output_tokens": 12}
    request = sent[0]
    assert request["model"] == "claude-haiku-5-5" and request["max_tokens"] == 1024
    assert request["system"] == "system words"
    assert request["thinking"] == {"type": "disabled"} and request["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "top_k"} & set(request)
    picture, words = request["messages"][0]["content"]
    assert picture == {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                   "data": base64.standard_b64encode(b"png bytes").decode()}}
    assert words == {"type": "text", "text": "task words"}
    assert made[0] == {"timeout": 60, "max_retries": 4}


def test_the_key_the_judge_uses_is_the_key_the_reader_uses(monkeypatch):
    claude_reader, made, _ = _claude(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")
    claude_reader.reader()
    monkeypatch.setenv("CLAUDE_API_KEY", "from-dotenv")
    claude_reader.reader()
    assert [options["api_key"] for options in made] == ["from-the-shell", "from-dotenv"]


def test_the_words_are_taken_from_text_blocks_wherever_they_come(monkeypatch):
    claude_reader, _, _ = _claude(monkeypatch, _message(("thinking", None), ("text", "가"), ("text", "나")))
    assert claude_reader.reader()(b"x", "image/png", "s", "t", 64)[0] == "가나"


def test_a_block_haiku_declines_is_not_read_as_empty(monkeypatch):
    claude_reader, _, _ = _claude(monkeypatch, _message(stop_reason="refusal"))
    with pytest.raises(hosted.Declined):
        claude_reader.reader()(b"x", "image/png", "s", "t", 64)


def test_a_block_cut_off_at_the_limit_keeps_what_was_written(monkeypatch):
    claude_reader, _, _ = _claude(monkeypatch, _message(("text", "1 2 1 2"), stop_reason="max_tokens"))
    text, used = claude_reader.reader()(b"x", "image/png", "s", "t", 64)
    assert text == "1 2 1 2" and used["stop_reason"] == "max_tokens"


def test_no_more_blocks_are_with_the_vendor_at_once_than_asked_for():
    now, most, lock = [0], [0], threading.Lock()

    def read(picture, media_type, system, task, max_tokens):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        threading.Event().wait(0.05)
        with lock:
            now[0] -= 1
        return "x", {}
    base, usage = hosted.serve(read, "reader", at_once=2)
    callers = [threading.Thread(target=_post, args=(base, _request())) for _ in range(6)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(30)
    assert usage.take()["calls"] == 6 and most[0] == 2


def _other_vendor(monkeypatch, *replies):
    openai = pytest.importorskip("openai")
    from experiments.ocr_routes import openai_reader
    made, sent = [], []

    class Client:
        def __init__(self, **options):
            made.append(options)
            self.chat = types.SimpleNamespace(completions=self)

        def create(self, **request):
            sent.append(request)
            return replies[len(sent) - 1]
    monkeypatch.setattr(openai, "OpenAI", Client)
    monkeypatch.delenv("MATHTTS_OCR_REASONING", raising=False)
    return openai_reader, made, sent


def _completion(text, finish_reason="stop", refusal=None):
    return types.SimpleNamespace(
        model="gpt-6-luna-2026-11-01",
        choices=[types.SimpleNamespace(finish_reason=finish_reason,
                                       message=types.SimpleNamespace(content=text, refusal=refusal))],
        usage=types.SimpleNamespace(prompt_tokens=250, completion_tokens=40))


def test_a_block_is_sent_to_the_other_vendor_as_a_picture_with_room_for_its_reasoning(monkeypatch):
    openai_reader, made, sent = _other_vendor(monkeypatch, _completion("1. 문제"))
    text, used = openai_reader.reader()(b"png bytes", "image/png", "system words", "task words", 1024)
    assert text == "1. 문제"
    assert used == {"model_served": "gpt-6-luna-2026-11-01", "stop_reason": "stop",
                    "input_tokens": 250, "output_tokens": 40}
    request = sent[0]
    assert request["model"] == "gpt-6-luna" and request["reasoning_effort"] == "low"
    assert request["max_completion_tokens"] == 2048
    assert not {"temperature", "top_p", "max_tokens"} & set(request)
    system, user = request["messages"]
    assert system == {"role": "system", "content": "system words"}
    picture, words = user["content"]
    assert picture == {"type": "image_url", "image_url": {
        "url": "data:image/png;base64," + base64.standard_b64encode(b"png bytes").decode()}}
    assert words == {"type": "text", "text": "task words"}
    assert made[0] == {"timeout": 60, "max_retries": 4}


def test_an_answer_with_no_words_from_the_other_vendor_is_an_empty_block_not_a_missing_one(monkeypatch):
    openai_reader, _, _ = _other_vendor(monkeypatch, _completion(None, finish_reason="length"))
    text, used = openai_reader.reader()(b"x", "image/png", "s", "t", 64)
    assert text == "" and used["stop_reason"] == "max_tokens"


def test_the_other_vendors_reasoning_setting_can_be_changed_or_left_out(monkeypatch):
    openai_reader, _, sent = _other_vendor(monkeypatch, _completion("x"), _completion("x"))
    monkeypatch.setenv("MATHTTS_OCR_REASONING", "minimal")
    openai_reader.reader()(b"x", "image/png", "s", "t", 64)
    monkeypatch.setenv("MATHTTS_OCR_REASONING", "")
    openai_reader.reader("gemini-3.5-flash-lite")(b"x", "image/png", "s", "t", 64)
    assert sent[0]["reasoning_effort"] == "minimal"
    assert "reasoning_effort" not in sent[1] and sent[1]["model"] == "gemini-3.5-flash-lite"


@pytest.mark.parametrize("reply", [_completion("", finish_reason="content_filter"),
                                   _completion(None, refusal="I can't help with that")])
def test_a_block_the_other_vendor_declines_is_not_read_as_empty(monkeypatch, reply):
    openai_reader, _, _ = _other_vendor(monkeypatch, reply)
    with pytest.raises(hosted.Declined):
        openai_reader.reader()(b"x", "image/png", "s", "t", 64)


def test_a_block_the_other_vendor_cut_off_is_counted_the_way_haikus_is(monkeypatch):
    openai_reader, _, _ = _other_vendor(monkeypatch, _completion("1 2 1 2", finish_reason="length"))
    read = openai_reader.reader()
    base, usage = hosted.serve(read, "reader")
    assert _post(base, _request())[0] == 200
    assert usage.take()["cut_short"] == 1
