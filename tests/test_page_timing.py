import json
from pathlib import Path

import pytest

from scripts import page_timing

ROOT = Path(__file__).resolve().parent.parent


class _Answer:
    def __init__(self, status_code=200, body=None, content=b""):
        self.status_code, self._body, self.content = status_code, body, content

    def json(self):
        return self._body


class _Server:
    def __init__(self, polls, accept=202, mp3=b"mp3"):
        self.polls, self.accept, self.mp3 = list(polls), accept, mp3
        self.now, self.downloads = 0.0, []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def post(self, url, files, timeout):
        self.now += 0.1
        return _Answer(self.accept, {"id": "job1"})

    def get(self, url, timeout):
        self.now += 0.1
        if "/audio/" in url:
            self.downloads.append((url, round(self.now, 2)))
            return _Answer(200 if self.mp3 else 404, content=self.mp3)
        answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        if isinstance(answer, Exception):
            raise answer
        return _Answer(200, answer)


def _page(tmp_path):
    image = tmp_path / "page_p01.png"
    image.write_bytes(b"png")
    return image


def _problem(status, n):
    return {"status": status, "url": f"http://x/audio/job1/{n}" if status == "ready" else None}


def _done(problems, timings=None):
    return {"status": "done", "stages": {"problems": [{}] * len(problems)},
            "audio": {"status": "ready", "url": "http://x/audio/job1", "problems": problems},
            "timings_s": timings or {"ocr": 1.0, "speech": 0.2, "tts": 0.3}}


def _time(server, tmp_path):
    return page_timing.time_page(server, "http://x", _page(tmp_path), clock=server.clock, sleep=server.sleep)


@pytest.mark.parametrize("audio, url", [
    (None, None),
    ({"status": "ready", "url": "page"}, "page"),
    ({"status": "skipped", "url": None}, None),
    ({"status": "ready", "problems": [_problem("ready", 1), _problem("ready", 2)]}, "http://x/audio/job1/1"),
    ({"status": "skipped", "problems": [_problem("skipped", 1), _problem("ready", 2)]}, "http://x/audio/job1/2"),
    ({"status": "failed", "problems": [_problem("failed", 1), _problem("quota_reached", 2)]}, None),
])
def test_first_audio_is_the_first_problem_in_page_order_that_gets_audio(audio, url):
    assert page_timing.first_audio_url(audio) == url


def test_a_page_is_timed_from_upload_to_running_to_done_to_its_first_mp3(tmp_path):
    server = _Server([{"status": "queued"}, {"status": "running"}, {"status": "running", "stages": {}},
                      _done([_problem("ready", 1), _problem("ready", 2)])])
    row = _time(server, tmp_path)
    assert row["status"] == "done" and row["problems"] == 2
    assert row["running_s"] == 0.7
    assert row["done_s"] == 1.7 and row["first_audio_s"] == 1.8
    assert server.downloads == [("http://x/audio/job1/1", 1.8)]
    assert row["stages_s"] == {"ocr": 1.0, "speech": 0.2, "tts": 0.3}
    assert row["problem_audio"] == ["ready", "ready"]


def test_a_refused_upload_is_a_row_not_a_crash(tmp_path):
    row = _time(_Server([], accept=429), tmp_path)
    assert (row["status"], row["error"], row["done_s"]) == ("refused", "POST /jobs answered 429", None)


def test_one_lost_poll_does_not_end_the_page(tmp_path):
    server = _Server([{"status": "running"}, ConnectionError("dropped"), _done([_problem("ready", 1)])])
    row = _time(server, tmp_path)
    assert row["status"] == "done" and row["failed_polls"] == 1


def test_a_download_that_fails_is_counted_and_leaves_first_audio_empty(tmp_path):
    row = _time(_Server([_done([_problem("ready", 1)])], mp3=b""), tmp_path)
    assert row["first_audio_s"] is None and row["failed_downloads"] == 1
    assert page_timing.went_wrong([row]) == {"audio download that failed": 1}


def test_a_job_that_never_finishes_is_given_up_on(tmp_path, monkeypatch):
    monkeypatch.setattr(page_timing, "JOB_TIMEOUT_S", 3)
    row = _time(_Server([{"status": "running"}]), tmp_path)
    assert row["status"] == "gave_up" and row["done_s"] is None


def _row(page, done, problems=10, name="warm", **more):
    return {"pass": name, "page": page, "status": "done", "error": None, "problems": problems,
            "first_audio_s": done + 0.5, "done_s": done, "running_s": 1.0,
            "stages_s": {"ocr": done - 5, "speech": 1.0, "tts": 2.0}, "audio": "ready",
            "problem_audio": ["ready"] * problems, **more}


def test_the_median_is_the_lower_middle_page_and_the_worst_is_named():
    rows = [_row("a", 40.0), _row("b", 50.0), _row("c", 30.0), _row("d", 20.0), _row("short", 10.0, problems=3)]
    many = page_timing.summarize(rows)["9+ problems"]
    assert many["pages"] == 4
    assert many["stats"]["done_s"] == {"median": 30.0, "worst": 50.0, "worst_page": "b", "pages": 4}
    assert many["stats"]["other"]["median"] == 2.0
    assert page_timing.summarize(rows)["all pages"]["stats"]["done_s"]["median"] == 30.0


def test_failed_jobs_are_counted_and_stay_out_of_the_times():
    rows = [_row("a", 40.0), {**_row("b", 300.0), "status": "failed", "error": "timeout"},
            {**_row("c", 41.0), "problem_audio": ["ready", "skipped", "skipped"]}]
    assert page_timing.summarize(rows)["all pages"]["stats"]["done_s"]["worst"] == 41.0
    assert page_timing.went_wrong(rows) == {"job failed (timeout)": 1, "problem without audio (skipped)": 2}


def test_a_cold_job_that_started_at_once_is_listed():
    rows = [_row("a", 40.0, name="cold"), {**_row("b", 70.0, name="cold"), "running_s": 31.0}]
    assert list(page_timing.went_wrong(rows, cold=True).values()) == [1]
    assert page_timing.went_wrong(rows) == {}


def test_cold_pages_are_spread_over_the_list():
    assert page_timing.spread(list(range(12)), 5) == [0, 3, 6, 8, 11]
    assert page_timing.spread([1, 2, 3], 5) == [1, 2, 3]
    assert page_timing.spread([1, 2, 3], 1) == [2]


def test_the_saved_baseline_gives_the_numbers_the_work_started_from():
    rows = json.loads((ROOT / "heldout" / "timing" / "baseline.json").read_text(encoding="utf-8"))["rows"]
    many = page_timing.summarize(rows)["9+ problems"]
    assert many["pages"] == 12
    assert {k: (v["median"], v["worst"]) for k, v in many["stats"].items()} == {
        "done_s": (42.62, 365.99), "ocr": (30.58, 137.78), "speech": (1.63, 1.91),
        "tts": (3.74, 216.4), "other": (5.39, 9.9)}
    assert many["stats"]["done_s"]["worst_page"] == "kice_2025_1_high_math_p01"
    assert page_timing.went_wrong(rows) == {}


def test_a_comparison_prints_the_other_run_in_brackets(capsys):
    baseline = str(ROOT / "heldout" / "timing" / "baseline.json")
    assert page_timing.main(["--show", baseline, "--against", baseline]) == 0
    out = capsys.readouterr().out
    assert "42.6 (42.6)" in out and "366.0 (366.0)" in out and "cold: not measured" in out


def test_both_passes_save_answers_and_pick_cold_pages_from_the_long_ones(tmp_path, monkeypatch):
    pages = []
    for name in ("a", "b", "c"):
        pages.append(tmp_path / f"{name}.png")
        pages[-1].write_bytes(b"png")
    counts = {"a": 10, "b": 2, "c": 9}

    def fake(http, base, image, **_):
        n = counts.get(image.stem, 1)
        row = {**_row(image.stem, 40.0, problems=n), "answer": {"status": "done", "id": image.stem}}
        del row["pass"]
        return row
    monkeypatch.setattr(page_timing, "time_page", fake)
    slept = []
    rows = page_timing.run_passes(None, "http://x", pages, ("warm", "cold"), 5, 400, tmp_path / "answers",
                                  sleep=slept.append, say=lambda text: None)
    assert [(r["pass"], r["page"]) for r in rows] == [("warm", "a"), ("warm", "b"), ("warm", "c"),
                                                     ("cold", "a"), ("cold", "c")]
    assert slept == [400, 400] and all("answer" not in r for r in rows)
    assert json.loads((tmp_path / "answers" / "cold" / "jobs" / "c.json").read_text())["id"] == "c"


def test_saved_answers_are_where_the_judge_reads_a_route(tmp_path, monkeypatch):
    from scripts import grade_readings
    meter_run = grade_readings.meter_run
    page = tmp_path / "p1.png"
    page.write_bytes(b"png")
    answer = {"status": "done", "stages": {"speech": {"text": "x 더하기 1", "strict_ok": True}}}
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        **{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, "answer": answer})
    monkeypatch.setattr(meter_run, "ROOT", tmp_path)
    monkeypatch.setattr(grade_readings, "ROOT", tmp_path)
    page_timing.run_passes(None, "http://x", [page], ("warm",), 5, 400, meter_run.run_dir("heldout3") / "main",
                           sleep=lambda s: None, say=lambda text: None)
    assert grade_readings.readings("heldout3", "p1", "main/warm")["pipeline"] == ["x 더하기 1"]


def test_a_gap_is_waited_before_each_warm_page_and_not_before_the_unrecorded_job(tmp_path, monkeypatch):
    pages = []
    for name in ("a", "b"):
        pages.append(tmp_path / f"{name}.png")
        pages[-1].write_bytes(b"png")
    order = []

    def fake(http, base, image, **_):
        order.append(image.stem)
        row = _row(image.stem, 12.0, problems=10)
        del row["pass"]
        return row
    monkeypatch.setattr(page_timing, "time_page", fake)
    page_timing.run_passes(None, "http://x", pages, ("warm",), 0, 400, None, sleep=order.append,
                           say=lambda text: None, gap=45)
    assert order == [page_timing.PRIMER.stem, 45, "a", 45, "b"]


def test_no_gap_means_no_waiting(tmp_path, monkeypatch):
    page = tmp_path / "a.png"
    page.write_bytes(b"png")

    def fake(http, base, image, **_):
        row = _row(image.stem, 12.0, problems=10)
        del row["pass"]
        return row
    monkeypatch.setattr(page_timing, "time_page", fake)
    slept = []
    page_timing.run_passes(None, "http://x", [page], ("warm",), 0, 400, None, sleep=slept.append,
                           say=lambda text: None)
    assert slept == []


def test_a_gap_as_long_as_the_worker_stays_up_is_refused(capsys):
    from backend import modal_app
    assert page_timing.WORKER_STAYS_UP_S == modal_app.SCALEDOWN_S
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--gap", str(page_timing.WORKER_STAYS_UP_S)])
    assert "the next page starts cold" in capsys.readouterr().err


def test_an_upload_that_gets_no_answer_is_a_row_not_a_crash(tmp_path):
    class Down(_Server):
        def post(self, url, files, timeout):
            raise ConnectionError("reset")
    page = tmp_path / "a.png"
    page.write_bytes(b"png")
    server = Down([])
    row = page_timing.time_page(server, "http://x", page, clock=server.clock, sleep=server.sleep)
    assert row["status"] == "refused" and "ConnectionError" in row["error"]
    assert page_timing.went_wrong([{**row, "pass": "warm"}]) == {
        "upload refused (POST /jobs got no answer: ConnectionError)": 1}


def test_every_page_is_kept_as_soon_as_it_is_timed(tmp_path, monkeypatch):
    pages = []
    for name in ("a", "b", "c"):
        pages.append(tmp_path / f"{name}.png")
        pages[-1].write_bytes(b"png")

    def fake(http, base, image, **_):
        row = _row(image.stem, 12.0, problems=10)
        del row["pass"]
        return row
    monkeypatch.setattr(page_timing, "time_page", fake)
    kept = []
    page_timing.run_passes(None, "http://x", pages, ("warm", "cold"), 1, 400, None, sleep=lambda s: None,
                           say=lambda text: None, keep=lambda rows: kept.append([r["page"] for r in rows]))
    assert kept == [["a"], ["a", "b"], ["a", "b", "c"], ["a", "b", "c", "b"]]


def test_a_saved_file_is_whole_or_absent(tmp_path):
    target = tmp_path / "timing" / "run.json"
    page_timing.save(target, {"rows": [1]})
    page_timing.save(target, {"rows": [1, 2]})
    assert json.loads(target.read_text())["rows"] == [1, 2]
    assert [p.name for p in target.parent.iterdir()] == ["run.json"]

