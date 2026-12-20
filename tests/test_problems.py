"""backend/problems.py: splitting a page into numbered problems with their boxes.
backend/job.py: per-problem audio and the page audio built from it.
backend/progress.py: the tts stage on a page of problems.
"""
import json
from pathlib import Path

import pytest

from backend import job, problems, progress


def block(label, bbox, text, order):
    return {"block_label": label, "block_bbox": bbox, "block_content": text, "block_order": order}


def page(*blocks, w=1000, h=2000):
    return {"width": w, "height": h, "parsing_res_list": list(blocks)}


@pytest.mark.parametrize("text, n", [
    ("1. 다음 수", 1), ("12) 계산", 12), ("[3] 다음", 3), ("문제 4 다음", 4), ("5번 다음", 5),
    ("1.23은 유한소수", None), ("1.5배", None), ("① 정수", None), ("(1) 소문항", None), ("다음", None),
])
def test_the_number_a_block_starts_with(text, n):
    assert problems._label(text)[0] == n


def test_split_basic_and_skips_page_furniture():
    res = page(
        block("doc_title", [0, 0, 1000, 100], "수학 평가", 1),
        block("text", [100, 200, 500, 300], "1. 첫 문제", 2),
        block("display_formula", [100, 300, 500, 400], "$$x+1$$", 3),
        block("text", [100, 500, 500, 600], "2. 둘째 문제", 4),
        block("text", [100, 600, 500, 700], "", 5),  # empty: no box
        block("footer", [0, 1900, 1000, 2000], "주최", None),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["1", "2"]
    assert got[0]["boxes"] == [[0.1, 0.1, 0.5, 0.2]]
    assert got[0]["text"] == "1. 첫 문제\n\n$$x+1$$"
    assert got[1]["boxes"] == [[0.1, 0.25, 0.5, 0.3]]


@pytest.mark.parametrize("angle, first", [
    (-1, [0.1, 0.1, 0.5, 0.2]), (0, [0.1, 0.1, 0.5, 0.2]),
    (90, [0.8, 0.1, 0.9, 0.5]),     # turned 90 counter-clockwise: its top edge was the photo's right edge
    (180, [0.5, 0.8, 0.9, 0.9]),
    (270, [0.1, 0.5, 0.2, 0.9]),
])
def test_boxes_are_turned_back_onto_the_photo_as_uploaded(angle, first):
    res = page(block("text", [100, 200, 500, 400], "1. 첫 문제", 1),
               block("text", [100, 1000, 500, 1200], "2. 둘째 문제", 2))
    res["doc_preprocessor_res"] = {"angle": angle}
    assert problems.split(res)[0]["boxes"] == [first]


def test_one_problem_is_not_split():
    assert problems.split(page(block("text", [0, 0, 10, 10], "24. 문제", 1))) == []
    assert problems.split(page(block("text", [0, 0, 10, 10], "다음을 계산하시오", 1))) == []


def test_bare_numbers_split_a_page_with_no_marked_ones():
    # a book that prints "34 삼차방정식" with no mark; the answer key is not a problem
    res = page(
        block("paragraph_title", [0, 0, 400, 50], "주제 10", 1),
        block("text", [0, 100, 400, 200], "34 삼차방정식 $x^3=0$의 근은?\n① 0 ② 2", 2),
        block("text", [0, 300, 400, 500], "35 다음 중 옳은 것은?\n① 1\n36 (13+5i)-2i를 계산하면?", 3),
        block("text", [0, 600, 400, 700], "30 ① 31 ④\n37 ③", 4),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["34", "35", "36"]
    assert got[2]["text"].startswith("36. (13+5i)")   # the number gets its mark


@pytest.mark.parametrize("text", ["30 분 동안 걸었다", "3 + 4 = 7", "2 cm 만큼", "30 ① 31 ④", "2021 수능"])
def test_bare_number_is_not_a_quantity(text):
    assert problems._label(text, bare=True) == (None, None)


def test_marked_numbers_win_over_bare_ones():
    res = page(
        block("text", [0, 0, 400, 100], "3 학년 수학", 1),
        block("text", [0, 100, 400, 200], "1. 가\n4 다음 수", 2),
        block("text", [0, 200, 400, 300], "2. 나", 3),
    )
    assert [p["label"] for p in problems.split(res)] == ["1", "2"]


def test_numbers_must_go_up():
    # "1." and "2." inside problem 28 are its sub-items, not new problems
    res = page(
        block("text", [0, 0, 400, 100], "27. 가", 1),
        block("text", [0, 100, 400, 200], "28. 나", 2),
        block("text", [0, 200, 400, 300], "1. 설비별 시간", 3),
        block("text", [0, 300, 400, 400], "2. 작업 간격", 4),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["27", "28"]
    assert "2. 작업 간격" in got[1]["text"]


def test_block_holding_two_problems_is_cut():
    res = page(
        block("text", [0, 0, 400, 100], "8. 가", 1),
        block("text", [0, 100, 400, 300], "끝 부분\n9. 나", 2),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["8", "9"]
    assert got[0]["boxes"] == [[0.0, 0.0, 0.4, 0.1]]  # merged with the first half
    assert got[1]["boxes"] == [[0.0, 0.1, 0.4, 0.15]]
    assert got[1]["text"] == "9. 나"


def test_figure_goes_to_the_problem_above_it_in_its_column():
    res = page(
        block("text", [0, 0, 400, 100], "1. 왼쪽", 1),
        block("text", [500, 0, 900, 100], "2. 오른쪽", 2),
        block("text", [500, 800, 900, 900], "3. 오른쪽 아래", 3),
        {"block_label": "image", "block_bbox": [100, 150, 300, 400], "block_content": ""},
    )
    got = problems.split(res)
    assert got[0]["boxes"] == [[0.0, 0.0, 0.4, 0.2]]
    assert len(got[1]["boxes"]) == 1 and len(got[2]["boxes"]) == 1


def test_problem_continuing_in_next_column_keeps_two_boxes():
    res = page(
        block("text", [0, 1500, 400, 1900], "1. 길다", 1),
        block("text", [500, 0, 900, 300], "이어지는 글", 2),
        block("text", [500, 400, 900, 500], "2. 다음", 3),
    )
    assert problems.split(res)[0]["boxes"] == [[0.0, 0.75, 0.4, 0.95], [0.5, 0.0, 0.9, 0.15]]


def test_split_dir(tmp_path):
    assert problems.split_dir(tmp_path) == []
    (tmp_path / "x_res.json").write_text("not json", encoding="utf-8")
    assert problems.split_dir(tmp_path) == []


def _items(*oks):
    return [{"speech": {"strict_ok": ok, "ssml": "<speak/>" if ok else None}} for ok in oks]


def test_problem_audio_and_page_audio(tmp_path, monkeypatch):
    def fake(ssml, path):
        path.write_bytes(b"MP3" + path.name.encode())
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", fake)
    pa = job._synthesize_problems(_items(True, True), tmp_path)
    assert pa == [("ready", ""), ("ready", "")]
    status, _ = job._whole_page(pa, tmp_path, tmp_path / "audio.mp3")
    assert status == "ready"
    assert (tmp_path / "audio.mp3").read_bytes() == b"MP3audio_1.mp3MP3audio_2.mp3"


def test_each_problem_is_announced_once_with_its_audio_status_and_its_file(tmp_path, monkeypatch):
    def fake(ssml, path):
        path.write_bytes(b"MP3" + path.name.encode())
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", fake)
    said = []

    def on_audio(number, status):
        mp3 = tmp_path / job.problem_audio_name(number)
        said.append((number, status, mp3.read_bytes() if status == "ready" else None))
    pa = job._synthesize_problems(_items(True, False, True), tmp_path, [False, True, False], on_audio)
    assert [s for s, _ in pa] == ["ready", "failed", "ready"]
    assert sorted(said) == [(1, "ready", b"MP3audio_1.mp3"), (2, "failed", None), (3, "ready", b"MP3audio_3.mp3")]


def test_a_problem_is_announced_while_the_next_one_is_still_being_made(tmp_path, monkeypatch):
    import threading
    first_was_announced = threading.Event()

    def fake(ssml, path):
        if path.name == job.problem_audio_name(2):
            assert first_was_announced.wait(5)
        path.write_bytes(b"MP3")
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", fake)
    said = []

    def on_audio(number, status):
        said.append(number)
        first_was_announced.set()
    assert job._synthesize_problems(_items(True, True), tmp_path, on_audio=on_audio) == [("ready", "")] * 2
    assert said == [1, 2]


def test_page_audio_status_when_a_problem_has_none(tmp_path, monkeypatch):
    monkeypatch.setattr(job, "_synthesize", lambda ssml, path: ("quota_reached", "429"))
    pa = job._synthesize_problems(_items(True, False), tmp_path)
    assert [s for s, _ in pa] == ["quota_reached", "skipped"]
    assert job._whole_page(pa, tmp_path, tmp_path / "audio.mp3")[0] == "quota_reached"
    assert not (tmp_path / "audio.mp3").exists()
    assert job._whole_page([("ready", ""), ("skipped", "")], tmp_path, tmp_path / "a.mp3")[0] == "skipped"


def test_tts_stage_on_a_page_of_problems():
    page_speech = {"text": "…", "ssml": None, "strict_ok": False}
    done = {"ocr": {}, "normalized": {}, "speech": page_speech}
    one_ok = {**done, "problems": _items(False, True)}
    none_ok = {**done, "problems": _items(False, False)}
    assert progress.stage_status("running", one_ok)["tts"] == "running"
    assert progress.stage_status("running", none_ok)["tts"] == "skipped"


# --- found in review, 2026-11-09 ---------------------------------------------

def test_intro_and_problem_1_in_one_block_are_cut():
    res = page(
        block("text", [0, 0, 400, 300], "[1~2] 다음을 읽고 물음에 답하시오.\n1. 첫 문제\n2. 둘째 문제", 1),
        block("text", [0, 400, 400, 500], "3. 셋째", 2),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["1", "2", "3"]
    assert got[0]["text"] == "[1~2] 다음을 읽고 물음에 답하시오.\n\n1. 첫 문제"


def test_sub_items_written_differently_are_not_problems():
    # the page numbers its problems "1." "2.": "3)" and "3번" are inside problem 1
    res = page(
        block("text", [0, 0, 400, 100], "1. 첫 문제", 1),
        block("text", [0, 100, 400, 200], "1) 가 2) 나", 2),
        block("text", [0, 200, 400, 300], "3) 다", 3),
        block("text", [0, 300, 400, 400], "3번 학생의 점수는?", 4),
        block("text", [0, 500, 400, 600], "2. 둘째 문제", 5),
    )
    got = problems.split(res)
    assert [p["label"] for p in got] == ["1", "2"]
    assert "3) 다" in got[0]["text"] and "3번 학생" in got[0]["text"]


def _fake_page(monkeypatch, tmp_path, speech, synth=None, **options):
    """run_job on a two-problem page with OCR and _speech faked."""
    def fake_ocr(img, out_dir, device, photo=False):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        res = page(block("text", [0, 0, 400, 100], "1. 가 $x$", 1),
                   block("text", [0, 200, 400, 300], "2. 나 $y$", 2))
        (out_dir / "upload_res.json").write_text(json.dumps(res), encoding="utf-8")
        md = out_dir / "upload.md"
        md.write_text("1. 가 $x$\n\n2. 나 $y$", encoding="utf-8")
        return md.read_text(encoding="utf-8"), str(md)
    def shared_process_crashes(norm_paths, out_dir, casual=True):
        raise job.JobError("speech_stage_failed", "speak.js exited 1")
    monkeypatch.setattr(job, "_speak_many", shared_process_crashes)
    monkeypatch.setattr(job, "_speech", speech)
    monkeypatch.setattr(job, "_synthesize",
                        synth or (lambda ssml, path: (path.write_bytes(b"MP3"), ("ready", ""))[1]))
    stages = []
    r = job.run_job(Path("upload.jpg"), tmp_path, "cpu", tts=True, ocr=fake_ocr,
                    on_stage=stages.append, **options)
    return r, stages


def test_every_problem_crashing_fails_the_job(tmp_path, monkeypatch):
    def crash(norm_path, stitch_dir):
        raise job.JobError("speech_stage_failed", "speak.js exited 1")
    with pytest.raises(job.JobError) as e:
        _fake_page(monkeypatch, tmp_path, crash)
    assert e.value.code == "speech_stage_failed"


def test_one_crashed_problem_says_failed_not_unreadable_formula(tmp_path, monkeypatch):
    def speech(norm_path, stitch_dir):
        if norm_path.name == "problem1.norm.md":
            raise job.JobError("speech_stage_failed", "speak.js exited 1")
        return "y", "<speak/>", True, []
    r, _ = _fake_page(monkeypatch, tmp_path, speech)
    assert [p["status"] for p in r["audio"]["problems"]] == ["failed", "ready"]
    assert r["audio"]["status"] == "failed"
    assert "_crashed" not in r["stages"]["problems"][0]


def test_no_readable_problem_does_not_start_tts(tmp_path, monkeypatch):
    said = []
    r, stages = _fake_page(monkeypatch, tmp_path, lambda n, s: ("x", None, False, []),
                           on_audio=lambda *problem: said.append(problem))
    assert "tts" not in stages and "tts" not in r["timings_s"]
    assert [p["status"] for p in r["audio"]["problems"]] == ["skipped", "skipped"]
    assert r["audio"]["status"] == "skipped"
    assert said == []


def test_a_job_announces_every_problem_it_gives_audio_or_a_reason(tmp_path, monkeypatch):
    def speech(norm_path, stitch_dir):
        if norm_path.name == "problem1.norm.md":
            raise job.JobError("speech_stage_failed", "speak.js exited 1")
        return "y", "<speak/>", True, []
    said = []
    r, _ = _fake_page(monkeypatch, tmp_path, speech, on_audio=lambda *problem: said.append(problem))
    assert sorted(said) == [(1, "failed"), (2, "ready")]
    assert [p["status"] for p in r["audio"]["problems"]] == ["failed", "ready"]


# --- the formal reading (speak.js without --casual), 2026-11-10 ----------------

def _two_readings(norm_path, stitch_dir, casual=True):
    name = "쉽게" if casual else "정확하게"
    return f"{name} {norm_path.name}", f"<speak>{name}</speak>", True, []


def test_each_problem_gets_a_formal_reading_but_no_formal_mp3(tmp_path, monkeypatch):
    asked = []

    def synth(ssml, path):
        asked.append(ssml)
        path.write_bytes(b"MP3")
        return "ready", ""
    r, _ = _fake_page(monkeypatch, tmp_path, _two_readings, synth)
    for i, (p, a) in enumerate(zip(r["stages"]["problems"], r["audio"]["problems"]), 1):
        assert p["speech"]["text"].startswith("쉽게")
        assert p["speech"]["formal"]["text"] == f"정확하게 problem{i}.norm.md"
        assert a["status"] == "ready" and "formal" not in a
    assert r["stages"]["speech"]["formal"]["text"].count("정확하게") == 2
    # Azure is asked for the casual reading only; the formal one waits for its button
    assert asked == ["<speak>쉽게</speak>"] * 2


def test_a_formal_reading_that_fails_is_left_out(tmp_path, monkeypatch):
    def speech(norm_path, stitch_dir, casual=True):
        if not casual:
            raise job.JobError("speech_stage_failed", "speak.js exited 1")
        return "y", "<speak/>", True, []
    r, _ = _fake_page(monkeypatch, tmp_path, speech)
    assert [p["status"] for p in r["audio"]["problems"]] == ["ready", "ready"]
    assert all("formal" not in p["speech"] for p in r["stages"]["problems"])
    assert "formal" not in r["stages"]["speech"]


def test_formal_audio_on_request(monkeypatch):
    def synth(ssml, path):
        path.write_bytes(b"MP3 " + ssml.encode())
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", synth)
    assert job.formal_audio("<speak/>") == ("ready", "", b"MP3 <speak/>")
    assert job.formal_audio(None)[0] == "skipped"
    monkeypatch.setattr(job, "_synthesize", lambda ssml, path: ("quota_reached", "429"))
    assert job.formal_audio("<speak/>") == ("quota_reached", "429", None)


def test_split_keeps_a_table_with_its_problem():
    """A table has no reading order and used to be dropped as "HTML": the
    problems about a frequency table were read without the table (2026-12-10)."""
    table = "<table><tr><td>계급</td><td>도수</td></tr><tr><td>50 이상 ~ 60 미만</td><td>2</td></tr></table>"
    res = page(
        block("text", [100, 200, 900, 300], "1. 다음 표를 보고 답하시오.", 1),
        block("table", [100, 320, 900, 500], table, None),
        block("text", [100, 600, 900, 700], "2. 둘째 문제", 2),
        block("image", [100, 720, 900, 900], "<div><img src='x.png'/></div>", None),
    )
    got = problems.split(res)
    assert got[0]["text"] == "1. 다음 표를 보고 답하시오.\n\n" + table
    assert "<" not in got[1]["text"]          # figure scaffolding still stays out
    # a table printed above the first number is read before that problem, not after it
    above = page(
        block("table", [100, 50, 900, 180], table, None),
        block("text", [100, 200, 900, 300], "1. 첫 문제", 1),
        block("text", [100, 600, 900, 700], "2. 둘째 문제", 2),
    )
    assert problems.split(above)[0]["text"] == table + "\n\n1. 첫 문제"


def test_numbers_start_again_under_a_section_heading():
    res = page(
        block("text", [0, 0, 400, 50], "1. 가", 1),
        block("text", [0, 50, 400, 100], "2. 나", 2),
        block("paragraph_title", [0, 100, 400, 150], "7-2. 일차함수", 3),
        block("text", [0, 150, 400, 200], "표기 대상: 함수", 4),
        block("text", [0, 200, 400, 250], "1. 다", 5),
        block("text", [0, 250, 400, 300], "2. 라", 6))
    got = problems.split(res)
    assert [p["label"] for p in got] == ["1", "2", "2-1", "2-2"]
    # the section's introduction is read with its first problem, not with "2. 나"
    assert got[1]["text"] == "2. 나" and got[2]["text"] == "표기 대상: 함수\n\n1. 다"


def test_a_one_without_a_heading_before_it_is_not_a_new_problem():
    res = page(block("text", [0, 0, 400, 50], "3. 가", 1),
               block("text", [0, 50, 400, 100], "4. 나", 2),
               block("text", [0, 100, 400, 150], "1. 보기 하나", 3))
    assert [p["label"] for p in problems.split(res)] == ["3", "4"]


def test_the_answer_key_is_not_read():
    res = page(block("text", [0, 0, 400, 50], "24. 가", 1),
               block("text", [0, 50, 400, 100], "25. 나", 2),
               block("paragraph_title", [0, 100, 400, 150], "정답 (Answer key)", 3),
               block("text", [0, 150, 400, 200], "1. 85; 37", 4),
               block("text", [0, 200, 400, 250], "25. 다", 5))
    got = problems.split(res)
    assert [p["label"] for p in got] == ["24", "25"]
    assert got[1]["text"] == "25. 나"


def test_choices_outside_the_reading_order_go_to_their_own_problem_in_order():
    # two columns; problem 2 starts at the foot of the left one and its choices,
    # which the OCR returned as unordered captions, sit at the top of the right one
    res = page(block("text", [0, 0, 400, 50], "1. 가", 1),
               block("text", [0, 900, 400, 950], "2. 그림과 같을 때 값은?", 2),
               block("text", [500, 300, 900, 350], "3. 다", 3),
               block("text", [500, 500, 900, 550], "① 18 ② 20 ③ 22", 4),
               block("figure_title", [620, 101, 700, 140], "②5", None),
               block("figure_title", [520, 100, 600, 142], "①4", None),
               block("figure_title", [820, 500, 900, 548], "④ 24", None),
               w=1000, h=1000)
    got = problems.split(res)
    assert got[1]["text"] == "2. 그림과 같을 때 값은?\n\n①4\n\n②5"
    assert got[2]["text"] == "3. 다\n\n① 18 ② 20 ③ 22\n\n④ 24"


def test_an_unordered_block_between_two_lines_is_read_between_them():
    res = page(block("text", [0, 0, 400, 50], "1. 옳은 것은?", 1),
               block("text", [0, 200, 400, 250], "③ 축으로 한다.", 2),
               block("text", [0, 400, 400, 450], "2. 나", 3),
               block("vision_footnote", [0, 100, 400, 150], "① 원점을 지난다.", None))
    assert problems.split(res)[0]["text"] == "1. 옳은 것은?\n\n① 원점을 지난다.\n\n③ 축으로 한다."


def test_a_number_alone_on_its_line_opens_a_problem_when_nothing_else_does():
    res = page(block("paragraph_title", [0, 0, 100, 40], "1", 1),
               block("paragraph_title", [0, 50, 400, 90], "다음 수의 제곱근을 구하시오.", 2),
               block("text", [0, 100, 100, 140], "(1) 25", 3),
               block("text", [0, 300, 100, 340], "2 ☀☀☀\n다음을 계산하시오.", 4),
               block("text", [0, 350, 100, 390], "(1) 3", 5))
    got = problems.split(res)
    assert [p["label"] for p in got] == ["1", "2"]
    assert got[0]["text"].startswith("1. ") and "제곱근" in got[0]["text"]


# --- found in review, 2026-12-13 ---------------------------------------------

def test_a_box_heading_inside_a_problem_does_not_move_its_text_to_the_next_one():
    # "조건" over a box of conditions is labelled a heading by the layout model
    # (kma_21_p04: problem 14's conditions were read as the start of problem 15)
    res = page(block("text", [100, 0, 900, 50], "14. 다음 조건을 만족시키는 값은?", 1),
               block("paragraph_title", [300, 60, 380, 90], "조건", 2),
               block("text", [300, 100, 800, 200], "(가) $a+b=8$", 3),
               block("text", [100, 400, 900, 450], "15. 둘째 문제", 4))
    got = problems.split(res)
    assert got[0]["text"] == "14. 다음 조건을 만족시키는 값은?\n\n(가) $a+b=8$"
    assert got[1]["text"] == "15. 둘째 문제"
    assert got[1]["boxes"] == [[0.1, 0.2, 0.9, 0.225]]


def test_a_section_heading_whose_numbers_go_on_still_keeps_its_introduction():
    # at the problems' left edge: a section, so the line under it is read with problem 3
    res = page(block("text", [100, 0, 900, 50], "1. 가", 1),
               block("text", [100, 100, 900, 150], "2. 나", 2),
               block("paragraph_title", [100, 200, 500, 250], "서술형", 3),
               block("text", [100, 260, 900, 300], "풀이 과정을 쓰시오.", 4),
               block("text", [100, 320, 900, 370], "3. 다", 5))
    got = problems.split(res)
    assert got[1]["text"] == "2. 나" and got[2]["text"] == "풀이 과정을 쓰시오.\n\n3. 다"


@pytest.mark.parametrize("blocks", [
    # a list of numbers inside the one problem
    [block("text", [0, 0, 400, 50], "다음 수 중 가장 큰 수를 고르시오.", 1),
     block("text", [0, 50, 400, 200], "3\n5\n8", 2)],
    # two cells of a table, each a block of its own
    [block("text", [0, 0, 400, 50], "다음 표의 빈칸에 알맞은 수를 구하시오.", 1),
     block("text", [0, 50, 100, 100], "12", 2), block("text", [100, 50, 200, 100], "15", 3),
     block("text", [0, 100, 400, 150], "두 수의 합은?", 4)],
])
def test_numbers_alone_inside_one_problem_do_not_split_it(blocks):
    assert problems.split(page(*blocks)) == []


def test_a_table_under_the_answer_key_heading_is_not_read():
    answers = "<table><tr><td>24</td><td>③</td></tr></table>"
    figure = "<table><tr><td>x</td><td>1</td></tr></table>"
    res = page(block("text", [0, 0, 400, 50], "24. 가", 1),
               block("text", [0, 300, 400, 350], "25. 나", 2),
               block("text", [500, 0, 900, 50], "26. 다", 3),
               block("paragraph_title", [500, 200, 900, 250], "정답", 4),
               block("table", [500, 260, 900, 400], answers, None),
               block("table", [0, 360, 400, 500], figure, None))   # problem 25's own, left column
    got = problems.split(res)
    assert got[1]["text"] == "25. 나\n\n" + figure
    assert got[2]["text"] == "26. 다"
    assert got[2]["boxes"] == [[0.5, 0.0, 0.9, 0.025]]
