"""Tests for the pipeline's drivers and helpers around normalize.py: run.py,
tts_full.py, llm.py, dot_check.py. Nothing here leaves the machine: the OCR,
node, the LLM and Azure are all replaced."""
import sys

import pytest

from pipeline import dot_check, llm, run, tts_full


# --- llm.chat_json: which failures are worth a second try

class _Reply:
    def __init__(self, status, content='{"ok": 1}'):
        self.status_code, self.text, self._content = status, f"status {status}", content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _post_returning(monkeypatch, replies):
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        return replies[min(len(calls), len(replies)) - 1]
    monkeypatch.setattr(llm.requests, "post", post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return calls


CFG = {"model": "m", "key": "k", "base": "http://llm.invalid"}


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_llm_does_not_retry_what_will_fail_again(monkeypatch, status):
    calls = _post_returning(monkeypatch, [_Reply(status)])
    data, err = llm.chat_json(CFG, "s", "u", "page")
    assert data is None and f"HTTP {status}" in err and len(calls) == 1


@pytest.mark.parametrize("status", [429, 500, 503])
def test_llm_retries_a_busy_server(monkeypatch, status):
    calls = _post_returning(monkeypatch, [_Reply(status), _Reply(200)])
    assert llm.chat_json(CFG, "s", "u", "page") == ({"ok": 1}, "")
    assert len(calls) == 2


def test_llm_retries_a_malformed_reply_three_times(monkeypatch):
    calls = _post_returning(monkeypatch, [_Reply(200, "not json")])
    data, err = llm.chat_json(CFG, "s", "u", "page")
    assert data is None and "after 3 attempts" in err and len(calls) == 3


# --- dot_check.restore: the dots go where the evidence is

def _model_says(monkeypatch, numbers):
    monkeypatch.setattr(dot_check, "chat_json", lambda *a, **k: ({"numbers": numbers}, ""))


def test_dots_stay_in_the_problem_that_proves_them(monkeypatch):
    page = ("1. $0.333\\cdots$ 을 0.3 으로 나타낸다. 0.3 의 순환마디는?\n\n"
            "2. 유한소수 0.3 과 0.3+0.3 을 계산하시오.\n")
    _model_says(monkeypatch, [{"number": "0.3", "period": "3",
                              "evidence": "$0.333\\cdots$ 을 0.3 으로"}])
    patched, notes, err = dot_check.restore({}, page, "page")
    first, second = patched.split("2. ")
    assert err == "" and first.count("0.3̇") == 2
    assert "̇" not in second                  # problem 2's 0.3 is the finite one
    assert "(2x;" in notes[0]


def test_dots_on_a_page_without_problem_numbers(monkeypatch):
    page = "x=0.242424... 이므로 0.24 는 순환소수이다.\n\n따라서 0.24 = 8/33"
    _model_says(monkeypatch, [{"number": "0.24", "period": "24", "evidence": "x=0.242424..."}])
    patched, _, _ = dot_check.restore({}, page, "page")
    assert patched.count("0.2̇4̇") == 2 and "0.242424..." in patched


def test_evidence_across_two_problems_is_rejected(monkeypatch):
    page = "1. 0.16 을 구하시오.\n2. 1/6 을 소수로"
    _model_says(monkeypatch, [{"number": "0.16", "period": "6",
                              "evidence": "0.16 을 구하시오.\n2. 1/6"}])
    patched, notes, _ = dot_check.restore({}, page, "page")
    assert patched == page and "runs across two problems" in notes[0]


def test_problem_cut_keeps_the_page_whole():
    page = "# 제목\n\n**5.** 0.24 는\n3.14 는 수이다\n[6] 다음\n문제 7 끝"
    parts = dot_check._problems(page)
    assert "".join(parts) == page
    assert [p.split()[0] for p in parts] == ["#", "**5.**", "[6]", "문제"]


# --- tts_full: only the pages asked for

def test_tts_full_only_speaks_the_named_pages(tmp_path):
    for name in ("a.stitched.txt", "a.stitched.ssml", "old page.stitched.txt", "old page.stitched.ssml"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert len(tts_full.stitched_files(tmp_path)) == 4
    assert [f.name for f in tts_full.stitched_files(tmp_path, ["a"])] == ["a.stitched.ssml", "a.stitched.txt"]
    assert tts_full.stitched_files(tmp_path, ["missing"]) == []


# --- run.py: what it starts, and which text it normalizes

def _run(monkeypatch, tmp_path, *flags):
    """run.main() with node and stage 4 replaced -> the commands it started."""
    started = []

    def run_stage(tag, cmd, cwd=None):
        started.append([str(c) for c in cmd])
        if "--write" in started[-1]:        # what speak.js would have written
            out = tmp_path / "stitched"
            out.mkdir(exist_ok=True)
            for f in started[-1]:
                if f.endswith(".norm.md"):
                    stem = f.rsplit("/", 1)[-1].removesuffix(".norm.md")
                    for ext in ("txt", "ssml"):
                        (out / f"{stem}.stitched.{ext}").write_text("x", encoding="utf-8")
    monkeypatch.setattr(run, "run_stage", run_stage)
    monkeypatch.setattr(sys, "argv", ["run.py", "--output", str(tmp_path / "output"),
                                      "--stitched", str(tmp_path / "stitched"),
                                      "--audio", str(tmp_path / "audio"), *flags])
    run.main()
    return started


def test_run_speaks_once_and_only_this_runs_pages(monkeypatch, tmp_path):
    out, stitched = tmp_path / "output", tmp_path / "stitched"
    out.mkdir()
    stitched.mkdir()
    (out / "page 1.md").write_text("x=1", encoding="utf-8")
    (stitched / "earlier.stitched.ssml").write_text("x", encoding="utf-8")   # another run's
    speak, tts = _run(monkeypatch, tmp_path, "--skip-ocr", "--dir", str(tmp_path))
    assert speak[0] == "node" and "--both" in speak and "--ssml" not in speak
    assert speak[speak.index("--combos") + 1] == "clearspeak/default"
    assert tts[tts.index("--only") + 1:] == ["page 1"]


def test_run_drops_a_dots_file_older_than_the_ocr(monkeypatch, tmp_path):
    from pipeline import ocr_vl
    out = tmp_path / "output"
    out.mkdir()
    (out / "q.dots.md").write_text("old text 0.2̇4̇", encoding="utf-8")   # from an earlier --dots run

    def run_image(image, out_dir, device, photo=False):
        md = out / "q.md"
        md.write_text("새 문제 x=1", encoding="utf-8")
        return "새 문제 x=1", str(md)
    monkeypatch.setattr(ocr_vl, "run_image", run_image)
    monkeypatch.setattr(ocr_vl, "auto_device", lambda: "cpu")
    _run(monkeypatch, tmp_path, str(tmp_path / "q.png"), "--skip-tts")
    assert not (out / "q.dots.md").exists()
    assert (out / "q.norm.md").read_text(encoding="utf-8") == "새 문제 $x=1$"


def test_run_still_prefers_the_dots_file_of_the_same_ocr(monkeypatch, tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    (out / "q.md").write_text("0.24", encoding="utf-8")
    (out / "q.dots.md").write_text("x=0.2̇4̇", encoding="utf-8")
    _run(monkeypatch, tmp_path, "--skip-ocr", "--skip-tts", "--dir", str(tmp_path))
    assert "dot" in (out / "q.norm.md").read_text(encoding="utf-8")


LARGEST_REAL_PROBLEM_IN_TOKENS = 490


class _Page:
    markdown = {"markdown_texts": "1. 문제"}
    save_path = ""

    def save_to_markdown(self, save_path):
        pass

    def save_to_json(self, save_path):
        pass


def test_every_ocr_call_caps_what_one_block_may_write(monkeypatch, tmp_path):
    from pipeline import ocr_vl
    asked = []

    class Loaded:
        def predict(self, image, **options):
            asked.append(options)
            return [_Page()]
    monkeypatch.setattr(ocr_vl, "pipeline", lambda device, photo_models=False: Loaded())
    assert ocr_vl.run_image(tmp_path / "page.png", tmp_path / "out", "cpu")[0] == "1. 문제"
    ocr_vl.run_image(tmp_path / "page.png", tmp_path / "out", "cpu", photo=True)
    assert [o["max_new_tokens"] for o in asked] == [ocr_vl.MAX_NEW_TOKENS] * 2
    assert [o["use_doc_unwarping"] for o in asked] == [False, True]


def test_the_cap_is_at_least_twice_the_largest_real_problem():
    from pipeline import ocr_vl
    assert ocr_vl.MAX_NEW_TOKENS >= 2 * LARGEST_REAL_PROBLEM_IN_TOKENS
