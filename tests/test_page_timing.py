import json
import re
import types
from pathlib import Path

import pytest

from scripts import page_timing

ROOT = Path(__file__).resolve().parent.parent


class _Answer:
    def __init__(self, status_code=200, body=None, content=b"", kind="application/json"):
        self.status_code, self._body, self.content = status_code, body, content
        self.headers = {"Content-Type": kind}

    def json(self):
        if isinstance(self._body, ValueError):
            raise self._body
        return self._body


class _Late:
    def __init__(self, seconds, answer):
        self.seconds, self.answer = seconds, answer


class _Server:
    def __init__(self, polls, accept=202, mp3=b"mp3", accepted={"id": "job1"}, mp3_kind="audio/mpeg"):
        self.polls, self.accept, self.mp3, self.accepted, self.mp3_kind = list(polls), accept, mp3, accepted, mp3_kind
        self.now, self.downloads, self.timeouts = 0.0, [], set()

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def post(self, url, files, timeout):
        self.now += 0.1
        return _Answer(self.accept, self.accepted)

    def get(self, url, timeout):
        self.now += 0.1
        if "/audio/" in url:
            self.downloads.append((url, round(self.now, 2)))
            return _Answer(200 if self.mp3 else 404, content=self.mp3, kind=self.mp3_kind)
        self.timeouts.add(timeout)
        answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        if isinstance(answer, _Late):
            self.now += answer.seconds
            answer = answer.answer
        if isinstance(answer, Exception) and not isinstance(answer, ValueError):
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


def _time(server, tmp_path, wall=None):
    return page_timing.time_page(server, "http://x", _page(tmp_path), clock=server.clock, sleep=server.sleep,
                                 wall=wall or server.clock)


@pytest.mark.parametrize("audio, url", [
    (None, None),
    ({"status": "ready", "url": "page"}, "page"),
    ({"status": "skipped", "url": None}, None),
    ({"status": "ready", "problems": [_problem("ready", 1), _problem("ready", 2)]}, "http://x/audio/job1/1"),
    ({"status": "skipped", "problems": [_problem("skipped", 1), _problem("ready", 2)]}, "http://x/audio/job1/2"),
    ({"status": "failed", "problems": [_problem("failed", 1), _problem("quota_reached", 2)]}, None),
])
def test_first_audio_is_the_first_problem_in_page_order_that_gets_audio(audio, url):
    assert page_timing.first_audio_url({"status": "done", "audio": audio}) == url


@pytest.mark.parametrize("so_far, url", [
    (None, None),
    ([None, None], None),
    ([None, _problem("ready", 2)], None),
    ([_problem("ready", 1), None], "http://x/audio/job1/1"),
    ([_problem("skipped", 1), None], None),
    ([_problem("skipped", 1), _problem("ready", 2)], "http://x/audio/job1/2"),
])
def test_while_the_job_runs_a_later_problem_is_not_played_ahead_of_one_still_being_made(so_far, url):
    assert page_timing.first_audio_url({"status": "running", "audio_so_far": so_far}) == url


def test_audio_offered_while_the_job_runs_is_timed_before_done(tmp_path):
    running = {"status": "running", "stages": {}, "audio_so_far": [_problem("ready", 1), None]}
    server = _Server([{"status": "queued"}, {"status": "running"}, running, running,
                      _done([_problem("ready", 1), _problem("ready", 2)])])
    row = _time(server, tmp_path)
    assert row["status"] == "done" and row["problems"] == 2
    assert row["first_audio_s"] == 1.3 and row["done_s"] == 2.2
    assert server.downloads == [("http://x/audio/job1/1", 1.3)]


def test_a_page_is_timed_from_upload_to_running_to_done_to_its_first_mp3(tmp_path):
    server = _Server([{"status": "queued"}, {"status": "running"}, {"status": "running", "stages": {}},
                      _done([_problem("ready", 1), _problem("ready", 2)])])
    row = _time(server, tmp_path, wall=lambda: 1797760000.25 + server.now)
    assert row["status"] == "done" and row["problems"] == 2
    assert row["at"] == 1797760000.25 and row["asleep_s"] == 0.0 and row["poll_gap_s"] == 0.5
    assert row["posted_s"] == 0.1 and row["running_s"] == 0.7
    assert row["done_s"] == 1.7 and row["first_audio_s"] == 1.8
    assert server.downloads == [("http://x/audio/job1/1", 1.8)]
    assert row["stages_s"] == {"ocr": 1.0, "speech": 0.2, "tts": 0.3}
    assert row["problem_audio"] == ["ready", "ready"]


def test_a_job_no_poll_saw_running_has_no_start_time(tmp_path):
    row = _time(_Server([{"status": "queued"}, _done([_problem("ready", 1)])]), tmp_path)
    assert row["status"] == "done" and row["running_s"] is None


def test_a_job_timed_while_the_clock_stood_still_is_listed_and_left_out(tmp_path):
    server = _Server([{"status": "running"}, _done([_problem("ready", 1)])])
    row = _time(server, tmp_path, wall=lambda: server.now + (600 if server.now > 0.5 else 0))
    assert row["done_s"] == 0.7 and row["asleep_s"] == 600.0
    rows = [{**row, "pass": "warm"}, _row("b", 40.0)]
    assert page_timing.summarize(rows)["all pages"]["pages"] == 1
    assert list(page_timing.went_wrong(rows)) == [
        "job timed while this computer's clock stood still (asleep?), left out"]
    awake = _time(_Server([{"status": "running"}, _done([_problem("ready", 1)])]), tmp_path)
    assert awake["asleep_s"] == 0.0 and page_timing.went_wrong([awake]) == {}


def test_a_job_seen_done_by_a_poll_that_came_late_keeps_only_the_servers_own_seconds(tmp_path):
    late = _time(_Server([{"status": "running"}, _Late(3.0, _done([_problem("ready", 1)]))]), tmp_path)
    assert late["done_s"] == 3.7 and late["poll_gap_s"] == 3.5
    rows = [{**late, "pass": "warm"}, _row("b", 40.0)]
    stats = page_timing.summarize(rows)["all pages"]["stats"]
    assert {key: stats[key]["pages"] for key in stats} == {
        "first_audio_s": 1, "done_s": 1, "ocr": 2, "speech": 2, "tts": 2, "other": 1, "posted_s": 2, "running_s": 2}
    assert page_timing.went_wrong(rows) == {
        "job whose end or first audio a poll saw more than 2 s after the poll before, "
        "left out of first audio, done and everything else": 1}
    lost = _time(_Server([{"status": "running"}, TimeoutError(), TimeoutError(), TimeoutError(),
                          _done([_problem("ready", 1)])]), tmp_path)
    assert lost["failed_polls"] == 3 and lost["poll_gap_s"] == 2.0
    assert page_timing.measures(lost)["done_s"] == 2.2 and list(page_timing.went_wrong([lost])) == [
        "poll that got no answer"]
    assert _time(_Server([{"status": "running"}, _Late(1.4, _done([_problem("ready", 1)]))]),
                 tmp_path)["poll_gap_s"] == 1.9


def test_a_first_audio_seen_by_a_poll_that_came_late_is_left_out_too(tmp_path):
    early = {"status": "running", "audio": {"status": "ready", "problems": [_problem("ready", 1)]}}
    row = _time(_Server([_Late(3.0, early), {"status": "running"}, _done([_problem("ready", 1)])]), tmp_path)
    assert row["first_audio_s"] == 3.3 and row["done_s"] == 3.9 and row["poll_gap_s"] == 3.1
    assert page_timing.measures(row)["first_audio_s"] is None and page_timing.measures(row)["ocr"] == 1.0


def test_a_poll_is_given_up_on_long_before_an_upload_or_a_download_is(tmp_path):
    server = _Server([{"status": "running"}, _done([_problem("ready", 1)])])
    _time(server, tmp_path)
    assert server.timeouts == {page_timing.POLL_TIMEOUT_S} and page_timing.POLL_TIMEOUT_S <= 10


@pytest.mark.parametrize("answer", [None, [], "moved", ValueError("not JSON")])
def test_a_poll_answered_with_something_else_than_a_job_is_a_lost_poll(tmp_path, answer):
    row = _time(_Server([{"status": "running"}, answer, _done([_problem("ready", 1)])]), tmp_path)
    assert row["status"] == "done" and row["failed_polls"] == 1 and row["poll_gap_s"] == 1.0


@pytest.mark.parametrize("accepted", [None, [], {}, {"job": "job1"}, ValueError("not JSON")])
def test_an_upload_accepted_without_a_job_id_is_a_row_not_a_crash(tmp_path, accepted):
    row = _time(_Server([], accepted=accepted), tmp_path)
    assert (row["status"], row["error"], row["job"]) == ("refused", "POST /jobs answered 202 without a job id", None)


def test_an_audio_answer_that_is_not_audio_is_a_failed_download(tmp_path):
    row = _time(_Server([_done([_problem("ready", 1)])], mp3=b"<html>sign in</html>", mp3_kind="text/html"), tmp_path)
    assert row["first_audio_s"] is None and row["failed_downloads"] == 1


@pytest.mark.parametrize("answer", [
    {"status": "done", "audio": "ready"},
    {"status": "failed", "error": "ocr_failed"},
    {"status": "done", "stages": ["ocr"]},
    {"status": "done", "stages": {"problems": 5}},
    {"status": "done", "audio": {"status": "ready", "problems": ["ready"]}},
])
def test_a_last_answer_that_is_not_shaped_like_a_jobs_is_a_row_not_a_crash(tmp_path, answer):
    row = _time(_Server([{"status": "running"}, answer]), tmp_path)
    assert row["status"] == "unreadable" and row["error"].startswith("an answer that is not a job's: ")
    assert row["job"] == "job1" and row["asleep_s"] == 0.0
    assert page_timing.went_wrong([row]) == {f"job that ended with {row['error']}": 1}
    assert page_timing.gave_no_time(row) and page_timing.summarize([{**row, "pass": "warm"}])["all pages"]["pages"] == 0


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


class _Http:
    def close(self):
        pass


def _plan(pages, passes, cold_pages=5, like=()):
    return page_timing.plan(pages, passes, cold_pages, list(like))


def _row(page, done, problems=10, name="warm", **more):
    return {"pass": name, "page": page, "status": "done", "error": None, "problems": problems,
            "posted_s": 0.2, "first_audio_s": done + 0.5, "done_s": done, "running_s": 1.0,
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


def test_a_cold_job_that_started_at_once_is_listed_and_so_is_a_warm_one_that_waited():
    rows = [_row("a", 40.0), {**_row("b", 70.0), "running_s": 31.0}]
    assert page_timing.went_wrong(rows, cold=True) == {"cold job that started within 10 s (a worker was still up?)": 1}
    assert page_timing.went_wrong(rows) == {"warm job that waited 10 s or more to start (a new worker?)": 1}


def test_the_wait_to_start_is_counted_from_the_answer_to_the_upload():
    slow_upload = [{**_row("a", 40.0), "posted_s": 12.0, "running_s": 13.0}]
    assert page_timing.went_wrong(slow_upload) == {}
    assert list(page_timing.went_wrong(slow_upload, cold=True).values()) == [1]


def test_a_figure_from_fewer_pages_than_its_group_says_how_many():
    rows = [_row("a", 40.0), _row("b", 50.0)]
    assert "[" not in page_timing.render(rows)
    rows[1]["first_audio_s"] = None
    out = page_timing.render(rows)
    assert "40.5 [1]" in out and "50.0 [1]" not in out
    assert out.splitlines()[-1].startswith("[n]: ")


def test_long_cells_stay_apart():
    rows = [_row("a", 365.99), {**_row("b", 365.99), "first_audio_s": None}]
    out = page_timing.render(rows, against=rows)
    assert "  366.5 [1] (366.5 [1])  366.5 [1] (366.5 [1])" in out


def test_the_other_runs_figures_say_how_many_pages_they_come_from_too():
    mine = [_row("a", 40.0), _row("b", 50.0)]
    theirs = [_row("a", 41.0), {**_row("b", 51.0), "first_audio_s": None}]
    out = page_timing.render(mine, against=theirs)
    assert "40.5 [1] (41.5 [1])" in out and "40.0 (41.0)" in out
    assert out.splitlines()[-2].startswith("[n]: ")
    never_measured = [{**r, "first_audio_s": None} for r in mine]
    out = page_timing.render(never_measured, against=theirs)
    assert "- (41.5 [1])" in out and out.splitlines()[-2].startswith("[n]: ")


def test_a_figure_the_other_run_never_measured_is_still_shown():
    theirs = _baseline()
    mine = [{**r, "first_audio_s": round(r["done_s"] + 0.3, 2), "posted_s": 0.2, "running_s": 1.0} for r in theirs]
    out = page_timing.render(mine, against=theirs).splitlines()
    first_audio = next(line for line in out if line.startswith("  first audio"))
    assert re.findall(r"[0-9.]+ \(-\)", first_audio) == ["42.9 (-)", "366.3 (-)", "39.4 (-)", "366.3 (-)"]
    assert next(line for line in out if line.startswith("  upload answered")).endswith("0.2 (-)")


def test_each_compared_figure_comes_from_the_pages_that_have_it_in_both_runs():
    theirs = _baseline()
    slowest = "kice_2025_1_high_math_p01"
    mine = [{**r, "problem_audio": ["ready"] * (r["problems"] - 1) + ["failed"]} if r["page"] == slowest else r
            for r in theirs]
    for out in (page_timing.render(mine, against=theirs), page_timing.render(theirs, against=mine)):
        done = next(line for line in out.splitlines() if line.startswith("  done"))
        assert done.split("  ")[-4:] == ["42.6 [11] (42.6 [11])", "49.5 [11] (49.5 [11])",
                                         "36.4 [20] (36.4 [20])", "49.5 [20] (49.5 [20])"]
        ocr = next(line for line in out.splitlines() if line.startswith("    ocr"))
        assert ocr.split("  ")[-1] == "137.8 (137.8)"


def test_a_cold_table_names_its_quickest_upload_beside_the_same_page_warm():
    rows = [{**_row("a", 40.0), "posted_s": 0.9}, {**_row("a", 41.0, name="again"), "posted_s": 0.8},
            {**_row("b", 40.0), "posted_s": 0.5},
            {**_row("a", 90.0, name="cold"), "posted_s": 0.9, "running_s": 40.0},
            {**_row("b", 95.0, name="cold"), "posted_s": 3.9, "running_s": 43.0},
            {**_row("c", 95.0, name="cold"), "posted_s": 0.1, "status": "failed", "error": "timeout"}]
    out = page_timing.render(rows)
    assert "  quickest upload answered: 0.9 s (a), the same page warm: 0.8 s; as quick as a warm upload" in out
    assert "quickest upload" not in page_timing.render(rows[:3])
    assert "  quickest upload answered: 0.9 s (a); as quick as a warm upload" in page_timing.render(rows[3:])


def _baseline():
    return json.loads((ROOT / "heldout" / "timing" / "baseline.json").read_text(encoding="utf-8"))["rows"]


def test_cold_pages_are_named_by_the_saved_run_and_leave_out_a_page_that_took_minutes():
    like = _baseline()
    images = [Path(f"{r['page']}.png") for r in like]
    five = ["kice_2024_2_middle_math_p01", "kice_2025_1_high_math_p02", "kice_2026_1_middle_math_p01",
            "kice_2026_2_high_math_p02", "kice_2026_2_middle_math_p02"]
    assert [p.stem for p in page_timing.cold_choice(images, like, 5)] == five
    with_a_cold_pass = like + [{**like[4], "pass": "cold"}, {**like[20], "pass": "cold"}]
    assert [p.stem for p in page_timing.cold_choice(images, with_a_cold_pass, 5)] == [
        like[4]["page"], like[20]["page"]]
    assert page_timing.cold_choice([Path("other.png")], like, 5) == []


def test_the_cold_pages_do_not_depend_on_how_this_run_went(tmp_path, monkeypatch):
    like = _baseline()
    images = [tmp_path / f"{r['page']}.png" for r in like]
    for image in images:
        image.write_bytes(b"png")
    expected = [p.stem for p in page_timing.cold_choice(images, like, 5)]

    def fake(http, base, image, **_):
        row = {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
        return {**row, "status": "failed", "error": "ocr_failed"} if image.stem == expected[0] else row
    monkeypatch.setattr(page_timing, "time_page", fake)
    for passes in (("warm", "cold"), ("cold",)):
        rows = page_timing.run_passes(_Http(), "http://x", _plan(images, passes, 5, like), 480, None,
                                      sleep=lambda s: None, say=lambda text: None)
        assert [r["page"] for r in rows if r["pass"] == "cold"] == expected


def test_pages_no_saved_run_knows_are_timed_cold_spread_over_the_list_and_no_more_than_asked():
    images = [Path(f"{name}.png") for name in "abcdefg"]
    like = [_row("a", 40.0), _row("c", 40.0, name="cold"), _row("e", 40.0, name="cold"), _row("g", 40.0, name="cold")]
    assert [p.stem for p in page_timing.plan(images, ("cold",), 3, _baseline())["cold"]] == ["a", "d", "g"]
    assert [p.stem for p in page_timing.plan(images, ("cold",), 2, like)["cold"]] == ["c", "e"]
    assert page_timing.plan(images, ("warm", "again", "cold"), 0, like) == {"warm": images, "again": [], "cold": []}
    assert list(page_timing.plan(images, ("warm",), 5, like)) == ["warm"]


def test_the_cold_pages_are_timed_a_second_time_on_the_warm_worker(tmp_path, monkeypatch):
    pages = [tmp_path / f"{name}.png" for name in ("a", "b", "c")]
    for page in pages:
        page.write_bytes(b"png")
    order = []

    def fake(http, base, image, **_):
        order.append(image.stem)
        return {k: v for k, v in _row(image.stem, 40.0, problems=2 if image.stem == "b" else 10).items()
                if k != "pass"}
    monkeypatch.setattr(page_timing, "time_page", fake)
    like = [_row("a", 40.0), _row("b", 40.0, problems=2), _row("c", 40.0)]
    rows = page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm", "again", "cold"), 5, like), 480, None,
                                  sleep=order.append, say=lambda text: None)
    assert order == [page_timing.PRIMER.stem, "a", "b", "c", "a", "c", 480, "a", 480, "c"]
    assert [r["pass"] for r in rows] == ["warm", "warm", "warm", "again", "again", "cold", "cold"]


def test_two_timings_of_the_same_pages_say_how_far_apart_they_were():
    rows = [_row("a", 40.0), _row("b", 50.0), _row("a", 41.5, name="again"),
            {**_row("b", 50.4, name="again"), "status": "failed", "error": "timeout"}]
    out = page_timing.render(rows)
    assert ("  two timings of the same 1 page(s) were up to this far apart: first audio 1.5 s, done 1.5 s, "
            "ocr 1.5 s, speech 0.0 s, tts 0.0 s, everything else 0.0 s, upload answered 0.0 s, "
            "waiting to start 0.0 s") in out
    assert "  went wrong: 1 x job failed (timeout)" in out and "warm: 2 page(s)" in out
    assert page_timing.summarize(rows)["all pages"]["pages"] == 3


def test_a_page_whose_audio_azure_refused_is_left_out_of_the_times_its_audio_is_part_of():
    rows = [_row("a", 40.0), {**_row("b", 20.0), "problem_audio": ["ready"] + ["quota_reached"] * 9},
            {**_row("c", 30.0), "problem_audio": ["ready"] * 9 + ["skipped"]}]
    stats = page_timing.summarize(rows)["all pages"]["stats"]
    assert {key: stats[key]["pages"] for key in stats} == {
        "first_audio_s": 2, "done_s": 2, "ocr": 3, "speech": 3, "tts": 2, "other": 2, "posted_s": 3, "running_s": 3}
    assert stats["done_s"]["median"] == 30.0 and "30.0 [2]" in page_timing.render(rows)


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


def test_compared_runs_are_read_on_the_pages_done_in_both_and_grouped_as_the_other_run_counted():
    theirs = _baseline()
    nines = [r["page"] for r in theirs if r["problems"] == 9]
    mine = [{**r, "problems": 8} if r["page"] in nines else r for r in theirs]
    mine[2] = {**mine[2], "status": "failed", "error": "timeout"}
    out = page_timing.render(mine, against=theirs)
    assert len(nines) == 3 and "warm: 21 page(s), 20 done in both runs" in out
    assert "9+ problems (11)" in out and "all pages (20)" in out
    assert "42.6 (42.6)" in out and "49.5 (49.5)" in out and "366.0" not in out
    assert "  not done in both runs, left out: kice_2025_1_high_math_p01" in out
    assert "9+ problems (8)" in page_timing.render(mine)


def test_a_page_only_this_run_finished_is_not_in_its_numbers_either():
    theirs = [_row("a", 40.0), {**_row("b", 300.0), "status": "failed", "error": "timeout"}]
    out = page_timing.render([_row("a", 39.0), _row("b", 500.0)], against=theirs)
    assert "all pages (1)" in out and "500.0" not in out and "left out: b" in out


def test_a_fault_in_the_second_timing_fails_the_command_too(tmp_path, capsys):
    saved = tmp_path / "run.json"
    saved.write_text(json.dumps({"rows": [_row("a", 40.0), _row("a", 40.5, name="again")]}))
    assert page_timing.main(["--show", str(saved)]) == 0
    saved.write_text(json.dumps({"rows": [
        _row("a", 40.0), {**_row("a", 40.5, name="again"), "status": "failed", "error": "timeout"}]}))
    assert page_timing.main(["--show", str(saved)]) == 1
    assert "went wrong: 1 x job failed (timeout)" in capsys.readouterr().out


def test_a_comparison_says_how_each_page_changed():
    theirs = [_row("a", 40.0), _row("b", 50.0), _row("c", 30.0, problems=2)]
    mine = [{**_row("a", 36.0), "running_s": 1.5}, _row("b", 51.0), _row("c", 28.0, problems=2)]
    out = page_timing.render(mine, against=theirs)
    assert "  page by page, this run minus the other:" in out
    done = next(line for line in out.splitlines() if line.startswith("  done") and "lower" in line)
    assert done.split("  ")[-2:] == ["-4.0 (-4.0 to +1.0), 1 of 2 lower", "-2.0 (-4.0 to +1.0), 2 of 3 lower"]
    waiting = next(line for line in out.splitlines() if line.startswith("  waiting to start") and "lower" in line)
    assert waiting.endswith("+0.0 (+0.0 to +0.5), 0 of 3 lower")


def test_a_comparison_carries_what_went_wrong_in_the_other_run_and_how_its_pages_were_spaced(tmp_path, capsys):
    theirs = tmp_path / "theirs.json"
    theirs.write_text(json.dumps({"note": "before", "gap_s": 20.0, "rows": [
        _row("a", 40.0), {**_row("b", 50.0), "problem_audio": ["ready"] * 9 + ["failed"]}]}))
    mine = tmp_path / "mine.json"
    mine.write_text(json.dumps({"note": "after", "gap_s": 0, "rows": [_row("a", 39.0), _row("b", 49.0)]}))
    assert page_timing.main(["--show", str(mine), "--against", str(theirs)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "after" and out[-1] == "(in brackets: the run it is compared against: before [warm pages 20 s apart])"
    assert "  went wrong in the other run: 1 x problem without audio (failed)" in out
    assert "  went wrong: nothing" in out


def test_several_saved_files_are_read_as_one_run_and_the_later_file_wins(tmp_path, capsys):
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text(json.dumps({"note": "cut short", "rows": [
        _row("a", 40.0), {**_row("b", 1.0), "status": "failed", "error": "timeout"}]}))
    second.write_text(json.dumps({"note": "the rest", "rows": [
        _row("b", 50.0), {**_row("a", 90.0, name="cold"), "running_s": 31.0}]}))
    assert page_timing.main(["--show", str(first), str(second)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("cut short\nwarm: 2 page(s)") and "cold: 1 page(s)" in out and "went wrong: nothing" in out


def test_a_comparison_prints_the_other_run_in_brackets_and_says_which_run_it_is(capsys):
    baseline = str(ROOT / "heldout" / "timing" / "baseline.json")
    assert page_timing.main(["--show", baseline, "--against", baseline]) == 0
    out = capsys.readouterr().out
    assert "42.6 (42.6)" in out and "366.0 (366.0)" in out and "cold: not measured" in out
    assert out.splitlines()[-1].startswith("(in brackets: the run it is compared against: code 6e8045b, ")


def test_both_passes_save_answers_and_time_cold_the_long_pages_of_the_saved_run(tmp_path, monkeypatch):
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
    like = [_row(name, 40.0, problems=n) for name, n in counts.items()]
    rows = page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm", "cold"), 5, like), 400,
                                  tmp_path / "answers", sleep=lambda s: None, say=lambda text: None)
    assert [(r["pass"], r["page"]) for r in rows] == [("warm", "a"), ("warm", "b"), ("warm", "c"),
                                                     ("cold", "a"), ("cold", "c")]
    assert all("answer" not in r for r in rows)
    assert json.loads((tmp_path / "answers" / "cold" / "jobs" / "c.json").read_text())["id"] == "c"


def test_a_cold_page_is_uploaded_on_a_new_connection_after_the_wait(tmp_path, monkeypatch):
    pages = [tmp_path / "a.png", tmp_path / "b.png"]
    for page in pages:
        page.write_bytes(b"png")
    order = []

    def fake(http, base, image, **_):
        order.append(image.stem)
        return {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
    monkeypatch.setattr(page_timing, "time_page", fake)
    page_timing.run_passes(types.SimpleNamespace(close=lambda: order.append("closed")), "http://x",
                           _plan(pages, ("warm", "cold")), 480, None, sleep=order.append, say=lambda text: None)
    assert order == [page_timing.PRIMER.stem, "a", "b", 480, "closed", "a", 480, "closed", "b"]


def test_the_app_the_run_says_to_stop_is_the_one_a_metering_deploy_makes():
    source = (ROOT / "backend" / "modal_app.py").read_text(encoding="utf-8")
    assert f'APP_NAME = "mathtts" if not METER else "{page_timing.METER_APP}"' in source


def test_the_run_stops_at_the_first_upload_answered_429_and_keeps_what_it_measured(tmp_path, monkeypatch):
    pages = [tmp_path / f"{name}.png" for name in ("a", "b", "c")]
    for page in pages:
        page.write_bytes(b"png")

    def fake(http, base, image, **_):
        row = {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
        return {**row, "status": "refused", "error": "POST /jobs answered 429"} if image.stem == "b" else row
    monkeypatch.setattr(page_timing, "time_page", fake)
    kept = []
    with pytest.raises(page_timing.Stopped) as stop:
        page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm",)), 480, None, sleep=lambda s: None,
                               say=lambda text: None, keep=lambda rows: kept.append([r["page"] for r in rows]))
    assert "429" in str(stop.value) and kept == [["a"], ["a", "b"]]


def _stopped_after(tmp_path, monkeypatch, faults, names="abcdefg"):
    pages = [tmp_path / f"{name}.png" for name in names]
    for page in pages:
        page.write_bytes(b"png")

    def fake(http, base, image, **_):
        row = {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
        return {**row, "failed_downloads": 0, **faults.get(image.stem, {})}
    monkeypatch.setattr(page_timing, "time_page", fake)
    kept = []
    try:
        page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm",)), 480, None, sleep=lambda s: None,
                               say=lambda text: None, keep=lambda rows: kept.append(rows[-1]["page"]))
    except page_timing.Stopped as stop:
        return kept, str(stop)
    return kept, None


@pytest.mark.parametrize("fault", [
    {"problem_audio": ["quota_reached"] * 10},
    {"problem_audio": ["ready"] * 9 + ["failed"]},
    {"status": "failed", "error": "ocr_failed"},
    {"status": "gave_up", "error": "not finished after 900 s"},
    {"status": "refused", "error": "POST /jobs answered 500"},
    {"first_audio_s": None, "failed_downloads": 1},
    {"asleep_s": 30.0},
    {"poll_gap_s": 9.0},
])
def test_three_jobs_in_a_row_that_gave_no_time_stop_the_run(tmp_path, monkeypatch, fault):
    assert page_timing.GIVE_UP_AFTER == 3
    kept, said = _stopped_after(tmp_path, monkeypatch, dict.fromkeys("cde", fault))
    assert kept == list("abcde") and said.startswith("the last 3 jobs gave no time to done or to first audio (the "
                                                     "last one, e: ") and said.endswith(", so no more were sent")
    assert _stopped_after(tmp_path, monkeypatch, dict.fromkeys("bcef", fault)) == (list("abcdefg"), None)
    assert _stopped_after(tmp_path, monkeypatch, dict.fromkeys("ab", fault)) == (list("abcdefg"), None)


def test_pages_that_have_no_audio_to_offer_do_not_stop_the_run(tmp_path, monkeypatch):
    silent = {"first_audio_s": None, "audio": "skipped", "problem_audio": ["skipped"] * 10}
    assert _stopped_after(tmp_path, monkeypatch, dict.fromkeys("bcdef", silent)) == (list("abcdefg"), None)


def test_a_run_that_stops_itself_prints_what_it_measured_and_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        **{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"},
        "audio": "quota_reached", "problem_audio": ["quota_reached"] * 10})
    saved = tmp_path / "run.json"
    assert page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, *"abcde"), "--pass", "warm",
                             "--no-again", "--save", str(saved), "--note", "main"]) == 1
    shown = capsys.readouterr()
    assert ("stopped: the last 3 jobs gave no time to done or to first audio (the last one, c: done, audio "
            f"quota_reached), so no more were sent: 3 page(s) were timed and are in {saved}") in shown.err
    assert shown.err.rstrip().endswith("modal app stop mathtts-meter")
    assert "cut short: not timed, of the pages the run set out to time: 2 of 5 warm" in shown.out
    assert "went wrong: 30 x problem without audio (quota_reached)" in shown.out


def test_an_upload_refused_for_another_reason_does_not_stop_the_run(tmp_path, monkeypatch):
    pages = [tmp_path / f"{name}.png" for name in ("a", "b")]
    for page in pages:
        page.write_bytes(b"png")

    def fake(http, base, image, **_):
        row = {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
        return {**row, "status": "refused", "error": "POST /jobs answered 413"} if image.stem == "a" else row
    monkeypatch.setattr(page_timing, "time_page", fake)
    rows = page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm",)), 480, None, sleep=lambda s: None,
                                  say=lambda text: None)
    assert [r["status"] for r in rows] == ["refused", "done"]


@pytest.mark.parametrize("primer, said", [
    ({"status": "failed", "error": "ocr_failed"}, "did not finish"),
    ({"first_audio_s": None, "audio": "quota_reached"}, "without audio (quota_reached)"),
])
def test_a_first_job_that_fails_or_has_no_audio_stops_the_run_before_any_page(tmp_path, monkeypatch, primer, said):
    page = tmp_path / "a.png"
    page.write_bytes(b"png")
    uploaded = []

    def fake(http, base, image, **_):
        uploaded.append(image.stem)
        return {**{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, **primer}
    monkeypatch.setattr(page_timing, "time_page", fake)
    with pytest.raises(SystemExit) as stop:
        page_timing.run_passes(_Http(), "http://x", _plan([page], ("warm",)), 480, None, sleep=lambda s: None,
                               say=lambda text: None)
    assert said in str(stop.value) and uploaded == [page_timing.PRIMER.stem]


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
    page_timing.run_passes(_Http(), "http://x", _plan([page], ("warm",)), 480, meter_run.run_dir("heldout3") / "main",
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
    page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm",)), 480, None, sleep=order.append,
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
    page_timing.run_passes(_Http(), "http://x", _plan([page], ("warm",)), 480, None, sleep=slept.append,
                           say=lambda text: None)
    assert slept == []


def test_a_gap_close_to_the_time_the_worker_stays_up_is_refused(tmp_path, capsys):
    from backend import modal_app
    assert page_timing.MAX_GAP_S < page_timing.WORKER_STAYS_UP_S == modal_app.SCALEDOWN_S
    run = ["--url", "http://x", "--save", str(tmp_path / "run.json"), "--note", "main"]
    for gap in (page_timing.MAX_GAP_S + 1, -1):
        with pytest.raises(SystemExit):
            page_timing.main(run + ["--gap", str(gap)])
        assert "starts cold" in capsys.readouterr().err


def test_a_cold_wait_shorter_than_the_app_took_to_stop_is_refused(tmp_path, capsys):
    assert page_timing.COLD_GAP_S > page_timing.COLD_GAP_MIN_S > 367
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--save", str(tmp_path / "run.json"), "--note", "main",
                          "--cold-gap", str(page_timing.COLD_GAP_MIN_S - 1)])
    assert f"at least {page_timing.COLD_GAP_MIN_S} s" in capsys.readouterr().err


@pytest.mark.parametrize("more, said", [
    (["--cold-like", "heldout/timing/basline.json"], "--cold-like heldout/timing/basline.json is not there"),
    (["--limit", "0"], "--limit is 1 or more"),
    (["--limit", "-1"], "--limit is 1 or more"),
    (["--cold-gap", "nan"], "--cold-gap is at least"),
    (["--cold-gap", "inf"], "--cold-gap is at least"),
])
def test_an_argument_that_would_change_what_is_timed_without_saying_so_is_refused(tmp_path, monkeypatch, capsys,
                                                                                 more, said):
    sent = []
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: sent.append(image.stem))
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--save", str(tmp_path / "r.json"),
                          "--note", "main"] + more)
    assert said in capsys.readouterr().err and sent == []


def test_a_warm_pass_alone_needs_no_file_naming_the_cold_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"})
    assert page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--pass", "warm", "--no-again",
                             "--cold-like", "nowhere.json", "--save", str(tmp_path / "r.json"), "--note", "main"]) == 0


def test_two_images_with_one_name_are_refused(tmp_path):
    for folder in ("exams", "textbook"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "p01.png").write_bytes(b"png")
    (tmp_path / "exams" / "p02.png").write_bytes(b"png")
    with pytest.raises(SystemExit, match="the same name, and a page is known by its name: p01$"):
        page_timing.page_images(tmp_path, None)
    assert [p.stem for p in page_timing.page_images(tmp_path / "exams", None)] == ["p01", "p02"]


@pytest.mark.parametrize("unwritable", ["--save", "--answers", "--meter-run"])
def test_a_file_the_run_cannot_write_is_found_before_the_first_job(tmp_path, monkeypatch, capsys, unwritable):
    monkeypatch.setattr(page_timing, "ROOT", tmp_path)
    sent = []
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: sent.append(image.stem))
    (tmp_path / "a_file").write_text("x")
    (tmp_path / "work").write_text("x") if unwritable == "--meter-run" else None
    paths = {"--save": str(tmp_path / "r.json"), "--answers": str(tmp_path / "answers"), "--meter-run": "t3",
             unwritable: str(tmp_path / "a_file" / "below")}
    if unwritable == "--meter-run":
        paths["--meter-run"] = "t3"
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--note", "main"]
                         + [part for pair in paths.items() for part in pair])
    assert "nothing was sent, because a file the run writes cannot be written" in capsys.readouterr().err
    assert sent == []


def test_a_folder_is_not_a_file_to_save_to(tmp_path, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: sent.append(image.stem))
    (tmp_path / "runs").mkdir()
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--note", "main",
                          "--save", str(tmp_path / "runs"), "--overwrite"])
    assert "runs is a folder" in capsys.readouterr().err and sent == []
    assert [p.name for p in tmp_path.iterdir() if p.name != "pages"] == ["runs"]


def test_a_page_is_kept_before_its_answer_is_written(tmp_path, monkeypatch):
    page = tmp_path / "a.png"
    page.write_bytes(b"png")
    answers = tmp_path / "answers"

    def timed(http, base, image, **_):
        if image.stem == "a":
            (answers / "warm").mkdir(parents=True)
            (answers / "warm" / "jobs").write_text("in the way")
        return {**{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, "answer": {"status": "done"}}
    monkeypatch.setattr(page_timing, "time_page", timed)
    kept = []
    with pytest.raises(OSError):
        page_timing.run_passes(_Http(), "http://x", _plan([page], ("warm",)), 480, answers, sleep=lambda s: None,
                               say=lambda text: None, keep=lambda rows: kept.append(rows[-1]["page"]))
    assert kept == ["a"]


def test_a_run_needs_a_file_to_save_to_and_does_not_replace_one(tmp_path, capsys):
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--note", "main"])
    assert "--save" in capsys.readouterr().err
    saved = tmp_path / "run.json"
    saved.write_text("paid for")
    with pytest.raises(SystemExit):
        page_timing.main(["--url", "http://x", "--save", str(saved), "--note", "main"])
    assert "--overwrite" in capsys.readouterr().err and saved.read_text() == "paid for"


def test_a_run_needs_to_be_told_what_was_deployed(tmp_path, capsys):
    for note in ([], ["--note", " "]):
        with pytest.raises(SystemExit):
            page_timing.main(["--url", "http://x", "--save", str(tmp_path / "run.json")] + note)
        assert "--note" in capsys.readouterr().err


def test_a_run_saves_what_it_was_told_and_what_it_measured(tmp_path, monkeypatch, capsys):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "a.png").write_bytes(b"png")
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"})
    saved = tmp_path / "run.json"
    saved.write_text("an earlier run")
    assert page_timing.main(["--url", "http://x/", "--pages", str(pages), "--pass", "warm", "--save", str(saved),
                             "--overwrite", "--note", "main", "--gap", "0.01", "--cold-gap", "500"]) == 0
    run = json.loads(saved.read_text())
    assert {k: v for k, v in run.items() if k not in ("made", "rows")} == {
        "url": "http://x", "note": "main", "poll_s": 0.5, "gap_s": 0.01, "cold_gap_s": 500.0,
        "planned": {"warm": ["a"], "again": ["a"]}}
    assert [(r["pass"], r["page"], r["done_s"]) for r in run["rows"]] == [("warm", "a", 40.0), ("again", "a", 40.0)]
    shown = capsys.readouterr()
    assert shown.out.startswith("main [warm pages 0.01 s apart]\nwarm: 1 page(s)")
    assert shown.err.startswith("warm: 1 page(s)\nagain: 1 page(s): a\nwarm: one job first")
    assert shown.err.rstrip().endswith("modal app stop mathtts-meter")
    assert not (tmp_path / "work").exists()


def test_the_cost_report_can_price_a_pass_from_the_records_a_run_leaves(tmp_path, monkeypatch, capsys):
    from scripts import meter_report
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "a.png").write_bytes(b"png")
    monkeypatch.setattr(page_timing, "ROOT", tmp_path)
    sent = []

    def timed(http, base, image, **_):
        sent.append(image.stem)
        return {**{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, "job": f"job-{len(sent)}",
                "at": 1000.0 + len(sent)}
    monkeypatch.setattr(page_timing, "time_page", timed)
    waited = []
    monkeypatch.setattr(page_timing.time, "sleep", waited.append)
    run = ["--url", "http://x", "--pages", str(pages), "--pass", "warm", "--save", str(tmp_path / "run.json"),
           "--note", "main", "--meter-run", "t1"]
    assert page_timing.main(run) == 0
    assert waited == [120]
    assert capsys.readouterr().err.rstrip().endswith("modal app stop mathtts-meter")
    records = [json.loads(line) for line in (tmp_path / "work/metering/t1/records.jsonl").read_text().splitlines()]
    assert sent == ["question_1", "a", "a"]
    assert [(r["kind"], r["route"], r["problem"], r["wall_s"], r["ok"], r["ts"])
            for r in records] == [("client_job", "modal-warm", "job-2", 40.0, True, 1002.0),
                                  ("client_job", "modal-again", "job-3", 40.0, True, 1003.0)]
    worker = {"route": "modal", "problem": None, "task": "ta"}
    text, priced = meter_report.section_modal(records + [
        {**worker, "ts": 10.0, "kind": "container", "stage": "start", "load_s": 5.0},
        {**worker, "ts": 50.0, "kind": "job", "stage": "job", "problem": "job-2", "wall_s": 38.0, "ok": True},
        {**worker, "ts": 90.0, "kind": "job", "stage": "job", "problem": "job-3", "wall_s": 37.0, "ok": True},
        {**worker, "ts": 180.0, "kind": "container", "stage": "stop"},
        {**records[1], "problem": "job-9", "job": "job-9"},
        {**worker, "task": "tb", "ts": 400.0, "kind": "job", "stage": "job", "problem": "job-9", "wall_s": 30.0,
         "ok": True}], None)
    assert list(priced) == ["modal-warm"]
    warm = priced["modal-warm"]
    assert (warm["jobs"], warm["problems"], warm["active_s"], warm["idle_s"]) == (1, 10, 38.0, 95.0)
    assert ("1 job(s) on these containers timed a page a second time (route modal-again): "
            "their 37.0 s are in none of the figures above.") in text
    with pytest.raises(SystemExit):
        page_timing.main(run + ["--overwrite"])
    assert "--meter-run a new name" in capsys.readouterr().err


def test_a_saved_run_can_leave_the_cost_records_later_and_a_job_never_accepted_has_none(tmp_path, monkeypatch):
    monkeypatch.setattr(page_timing, "ROOT", tmp_path)
    rows = [{**_row("a", 40.0), "job": "j1"}, {**_row("b", 300.0, name="cold"), "job": "j2"},
            {**_row("c", 1.0), "job": None, "status": "refused"}, {**_row("a", 41.0, name="again"), "job": "j3"}]
    saved = tmp_path / "run.json"
    saved.write_text(json.dumps({"rows": rows}))
    page_timing.main(["--show", str(saved), "--meter-run", "later"])
    records = [json.loads(line) for line in (tmp_path / "work/metering/later/records.jsonl").read_text().splitlines()]
    assert [(r["route"], r["job"], r["item"]) for r in records] == [
        ("modal-warm", "j1", "a"), ("modal-cold", "j2", "b"), ("modal-again", "j3", "a")]
    assert all(isinstance(r["ts"], float) for r in records)


def _pages(tmp_path, *names):
    folder = tmp_path / "pages"
    folder.mkdir()
    for name in names:
        (folder / f"{name}.png").write_bytes(b"png")
    return str(folder)


def test_a_run_stopped_by_hand_prints_what_it_measured_names_the_app_to_stop_and_fails(tmp_path, monkeypatch, capsys):
    def timed(http, base, image, **_):
        if image.stem == "b":
            raise KeyboardInterrupt
        return {k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}
    monkeypatch.setattr(page_timing, "time_page", timed)
    saved = tmp_path / "run.json"
    assert page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a", "b"), "--pass", "warm",
                             "--save", str(saved), "--note", "main"]) == 1
    shown = capsys.readouterr()
    assert f"stopped by hand: 1 page(s) were timed and are in {saved}" in shown.err
    assert shown.err.rstrip().endswith("modal app stop mathtts-meter")
    assert shown.out.startswith("main\ncut short: not timed, of the pages the run set out to time: "
                                "1 of 2 warm, 2 of 2 again\nwarm: 1 page(s)")
    assert "went wrong: nothing" in shown.out
    assert [r["page"] for r in json.loads(saved.read_text())["rows"]] == ["a"]
    assert page_timing.main(["--show", str(saved)]) == 1
    assert "cut short: not timed" in capsys.readouterr().out


def test_a_run_cut_short_and_the_run_that_times_the_rest_are_shown_as_one_whole_run(tmp_path, capsys):
    first, some, rest = tmp_path / "first.json", tmp_path / "some.json", tmp_path / "rest.json"
    first.write_text(json.dumps({"note": "main", "planned": {"warm": ["a", "b", "c"], "again": ["b"], "cold": ["b"]},
                                 "rows": [_row("a", 40.0)]}))
    some.write_text(json.dumps({"note": "main", "planned": {"warm": ["b"]}, "rows": [_row("b", 41.0)]}))
    rest.write_text(json.dumps({"note": "main", "planned": {"warm": ["c"], "again": ["b"], "cold": ["b"]}, "rows": [
        _row("c", 41.0), _row("b", 41.5, name="again"), {**_row("b", 90.0, name="cold"), "running_s": 30.0}]}))
    said = "cut short: not timed, of the pages the run set out to time: "
    assert page_timing.main(["--show", str(first)]) == 1
    assert capsys.readouterr().out.splitlines()[1] == said + "2 of 3 warm, 1 of 1 again, 1 of 1 cold"
    assert page_timing.main(["--show", str(first), str(some)]) == 1
    assert capsys.readouterr().out.splitlines()[1] == said + "1 of 3 warm, 1 of 1 again, 1 of 1 cold"
    assert page_timing.main(["--show", str(first), str(some), str(rest)]) == 0
    assert "cut short" not in capsys.readouterr().out
    assert page_timing.main(["--show", str(ROOT / "heldout" / "timing" / "baseline.json")]) == 0


def test_a_wait_for_the_last_worker_that_is_cut_short_says_what_the_cost_records_may_lack(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(page_timing, "ROOT", tmp_path)
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        **{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, "job": f"job-{image.stem}"})

    def interrupted(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(page_timing.time, "sleep", interrupted)
    assert page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--pass", "warm", "--no-again",
                             "--save", str(tmp_path / "run.json"), "--note", "main", "--meter-run", "t2"]) == 1
    shown = capsys.readouterr()
    assert "idle time may be missing from the cost records" in shown.err
    assert shown.out.startswith("main\nwarm: 1 page(s)")
    assert len((tmp_path / "work/metering/t2/records.jsonl").read_text().splitlines()) == 1


def test_a_run_that_ends_before_its_first_page_still_names_the_app_to_stop(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: {
        **{k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"}, "first_audio_s": None})
    saved = tmp_path / "run.json"
    with pytest.raises(SystemExit, match="without audio"):
        page_timing.main(["--url", "http://x", "--pages", _pages(tmp_path, "a"), "--pass", "warm",
                          "--save", str(saved), "--note", "main"])
    assert capsys.readouterr().err.rstrip().endswith("modal app stop mathtts-meter")
    assert [p.name for p in tmp_path.iterdir()] == ["pages"]


def test_more_jobs_than_the_production_app_takes_in_an_hour_go_only_to_the_metering_app(tmp_path, monkeypatch, capsys):
    from backend import modal_app
    assert page_timing.JOBS_AN_HOUR == modal_app.RATE_LIMIT_PER_HOUR
    sent = []
    monkeypatch.setattr(page_timing, "time_page", lambda http, base, image, **_: sent.append(image.stem) or {
        k: v for k, v in _row(image.stem, 40.0).items() if k != "pass"})
    run = ["--pages", _pages(tmp_path, *"abcdefghij"), "--pass", "warm", "--no-again", "--note", "main"]
    production, metering = "https://w--mathtts.us-east.modal.run", "https://w--mathtts-meter.us-east.modal.run"
    with pytest.raises(SystemExit):
        page_timing.main(run + ["--url", production, "--save", str(tmp_path / "a.json")])
    assert "sends 11 jobs" in capsys.readouterr().err and sent == []
    assert page_timing.main(run + ["--limit", "9", "--url", production, "--save", str(tmp_path / "b.json")]) == 0
    assert len(sent) == 10
    assert page_timing.main(run + ["--url", metering, "--save", str(tmp_path / "c.json")]) == 0
    assert len(sent) == 21


def test_the_jobs_a_run_would_send_count_the_pages_timed_twice_and_cold(tmp_path, monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(page_timing, "run_passes", lambda http, base, plan, *rest, **more: ran.append(tuple(plan)))
    run = ["--url", "http://x", "--pages", _pages(tmp_path, *"abcdef"), "--note", "main", "--cold-pages", "2"]
    with pytest.raises(SystemExit):
        page_timing.main(run + ["--save", str(tmp_path / "a.json")])
    assert "sends 11 jobs" in capsys.readouterr().err and ran == []
    page_timing.main(run + ["--no-again", "--save", str(tmp_path / "b.json")])
    page_timing.main(run + ["--pass", "warm", "--save", str(tmp_path / "c.json")])
    page_timing.main(run + ["--pass", "cold", "--cold-pages", "9", "--save", str(tmp_path / "d.json")])
    assert ran == [("warm", "cold"), ("warm", "again"), ("cold",)]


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
    page_timing.run_passes(_Http(), "http://x", _plan(pages, ("warm", "cold"), 1), 480, None, sleep=lambda s: None,
                           say=lambda text: None, keep=lambda rows: kept.append([r["page"] for r in rows]))
    assert kept == [["a"], ["a", "b"], ["a", "b", "c"], ["a", "b", "c", "b"]]


def test_a_saved_file_is_whole_or_absent(tmp_path):
    target = tmp_path / "timing" / "run.json"
    page_timing.save(target, {"rows": [1]})
    page_timing.save(target, {"rows": [1, 2]})
    assert json.loads(target.read_text())["rows"] == [1, 2]
    assert [p.name for p in target.parent.iterdir()] == ["run.json"]

