"""backend/job.py's speak.js call: a hang is a speech-stage failure, not internal_error."""
import subprocess
import threading
import time

import pytest


from backend import job


def test_speak_timeout_is_speech_stage_failed(tmp_path, monkeypatch):
    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(job.subprocess, "run", hang)
    with pytest.raises(job.JobError) as e:
        job._speak(tmp_path / "q.norm.md", tmp_path)
    assert e.value.code == "speech_stage_failed"
    assert "timed out" in e.value.detail


def test_speak_uses_only_the_stitched_combo_and_utf8(tmp_path, monkeypatch):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(
            cmd, 0, stdout="x\nSUMMARY: 1 span(s), ok: 1\n(ssml) SUMMARY: 1 span(s), ok: 1\n", stderr="")
    monkeypatch.setattr(job.subprocess, "run", run)
    assert job._speak(tmp_path / "q.norm.md", tmp_path) == (
        0, ["SUMMARY: 1 span(s), ok: 1", "(ssml) SUMMARY: 1 span(s), ok: 1"])
    assert seen["cmd"][seen["cmd"].index("--combos") + 1] == "clearspeak/default"
    # one process for the plain and the SSML pass
    assert "--both" in seen["cmd"] and "--ssml" not in seen["cmd"] and seen["encoding"] == "utf-8"
    assert "--casual" in seen["cmd"]


def test_speak_real_node_run(tmp_path):
    """The real speak.js with job.py's arguments (needs node + pipeline/speech/node_modules)."""
    norm = tmp_path / "q.norm.md"
    norm.write_text("문제 $-2<x<3$ 일 때", encoding="utf-8")
    code, summary = job._speak(norm, tmp_path / "out")
    assert code == 0
    assert summary == ["SUMMARY: 1 span(s), ok: 1", "(ssml) SUMMARY: 1 span(s), ok: 1"]
    text = (tmp_path / "out" / "q.stitched.txt").read_text(encoding="utf-8")
    assert "마이너스 2 는 x 보다 작다" in text
    assert (tmp_path / "out" / "q.stitched.ssml").read_text(encoding="utf-8").startswith("<speak")


def test_real_strict_failure_is_told_apart_by_pass(tmp_path):
    """The real speak.js on a formula it cannot read: exit 2, and _speech drops the SSML."""
    norm = tmp_path / "q.norm.md"
    norm.write_text("값 $\\begin{tikzpicture}\\draw(0,0);\\end{tikzpicture}$ 은", encoding="utf-8")
    text, ssml, strict_ok, summary = job._speech(norm, tmp_path / "out")
    assert text and ssml is None and not strict_ok
    assert len(summary) == 1 and not summary[0].startswith("(ssml)")


def test_formal_reading_leaves_casual_out(tmp_path, monkeypatch):
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    monkeypatch.setattr(job.subprocess, "run", run)
    job._speak(tmp_path / "q.norm.md", tmp_path, casual=False)
    assert "--casual" not in seen[0] and "--strict" in seen[0]


def test_single_problem_has_both_readings(tmp_path):
    """Real speak.js: the two readings differ, and each has its SSML."""
    norm = tmp_path / "q.norm.md"
    norm.write_text("$x \\ge 3$ 일 때 $\\frac{x+1}{x-1}$ 의 값", encoding="utf-8")
    spoken, formal = job._both_readings(norm, tmp_path / "stitched", tmp_path / "stitched_formal")
    entry = job._speech_entry(spoken, formal)
    assert entry["strict_ok"] and entry["formal"]["strict_ok"]
    assert entry["text"] != entry["formal"]["text"]
    assert "3 이상" in entry["text"]
    assert entry["ssml"] and entry["formal"]["ssml"]


# --- stage 4: once the quota is reached, the page's other problems are not sent, 2026-12-13 ---

def _fake_azure(monkeypatch, details):
    """azure_tts.synth failing with each of `details` in turn -> the calls made."""
    pytest.importorskip("azure.cognitiveservices.speech")
    from pipeline import azure_tts
    calls = []

    def synth(cfg, path, ssml=None):
        calls.append(ssml)
        return False, details[len(calls) - 1]
    cfg = type("Cfg", (), {"set_speech_synthesis_output_format": lambda self, fmt: None})()
    monkeypatch.setattr(azure_tts, "make_config", lambda voice: cfg)
    monkeypatch.setattr(azure_tts, "synth", synth)
    monkeypatch.setattr(job.time, "sleep", lambda s: None)
    return calls


def test_a_429_keeps_its_one_retry(tmp_path, monkeypatch):
    # Azure reports a passing request-rate limit with the same 429 as a used-up
    # quota, and a second try two seconds later gets past the first kind.
    calls = _fake_azure(monkeypatch, ["canceled: Error; Too many requests (429)"] * 2)
    assert job._synthesize("<speak/>", tmp_path / "a.mp3")[0] == "quota_reached"
    assert len(calls) == 2


def test_another_failure_still_gets_its_one_retry(tmp_path, monkeypatch):
    calls = _fake_azure(monkeypatch, ["canceled: Error; Connection failed", "canceled: Error; timeout"])
    assert job._synthesize("<speak/>", tmp_path / "a.mp3")[0] == "failed"
    assert len(calls) == 2


def test_problems_after_the_quota_is_reached_are_not_sent(tmp_path, monkeypatch):
    sent = []

    def synth(ssml, path):
        sent.append(path.name)
        return "quota_reached", "429"
    monkeypatch.setattr(job, "_synthesize", synth)
    monkeypatch.setattr(job, "PARALLEL_TTS", 1)   # one at a time, so the order is known
    items = [{"speech": {"strict_ok": True, "ssml": "<speak/>"}} for _ in range(4)]
    got = job._synthesize_problems(items, tmp_path)
    assert [st for st, _ in got] == ["quota_reached"] * 4
    assert sent == ["audio_1.mp3"]


def _problems(tmp_path, *texts):
    paths = []
    for i, text in enumerate(texts, 1):
        paths.append(tmp_path / f"problem{i}.norm.md")
        paths[-1].write_text(text, encoding="utf-8")
    return paths


def _count_node_runs(monkeypatch):
    runs, real = [], subprocess.run

    def run(cmd, **kw):
        runs.append(cmd)
        return real(cmd, **kw)
    monkeypatch.setattr(job.subprocess, "run", run)
    return runs


UNREADABLE = "값 $\\begin{tikzpicture}\\draw(0,0);\\end{tikzpicture}$ 은"
PAGE = ("1. $-2<x<3$ 일 때 $x^2$ 의 값", UNREADABLE, "3. $\\sqrt{a+b}+1$ 과 $-2<x<3$", "4. 답은 ③ 이다")


@pytest.mark.parametrize("casual", [True, False])
def test_one_process_reads_every_problem_as_its_own_process_would(tmp_path, monkeypatch, casual):
    alone = [job._speech(p, tmp_path / "alone", casual=casual) for p in _problems(tmp_path, *PAGE)]
    runs = _count_node_runs(monkeypatch)
    together = job._speech_many(_problems(tmp_path, *PAGE), tmp_path / "together", casual)
    assert together == alone
    assert len(runs) == 1
    assert [strict_ok for _, _, strict_ok, _ in together] == [True, False, True, True]


def test_a_problem_that_crashes_the_shared_process_fails_alone(tmp_path, monkeypatch):
    paths = _problems(tmp_path, PAGE[0], PAGE[2])
    paths.insert(1, tmp_path / "missing.norm.md")
    runs = _count_node_runs(monkeypatch)
    first, missing, last = job._speech_many(paths, tmp_path / "out")
    assert isinstance(missing, job.JobError) and missing.code == "speech_stage_failed"
    assert first == job._speech(paths[0], tmp_path / "alone")
    assert last == job._speech(paths[2], tmp_path / "alone")
    assert len(runs) == 1 + 3 + 2


def test_a_shared_process_that_hangs_falls_back_to_one_each(tmp_path, monkeypatch):
    paths = _problems(tmp_path, PAGE[0], PAGE[3])
    real = subprocess.run

    def run(cmd, **kw):
        if len([a for a in cmd if a.endswith(".norm.md")]) > 1:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return real(cmd, **kw)
    monkeypatch.setattr(job.subprocess, "run", run)
    assert [r[2] for r in job._speech_many(paths, tmp_path / "out")] == [True, True]


def test_each_problem_gets_its_own_summary_lines_and_strict_status(tmp_path, monkeypatch):
    a, b = tmp_path / "problem1.norm.md", tmp_path / "problem2.norm.md"
    bad = "SUMMARY: 1 span(s), ok: 0   UNSUPPORTED (placeholder in output): 1"
    stdout = "\n".join([
        "=" * 8, str(a), "=" * 8, "SUMMARY: of the lesson", "SUMMARY: 2 span(s), ok: 2",
        "=" * 8, str(b), "=" * 8, bad,
        "=" * 8, str(a), "=" * 8, "(ssml) SUMMARY: 2 span(s), ok: 2",
        "=" * 8, str(b), "=" * 8, "(ssml) SUMMARY: 1 span(s), ok: 1"])
    monkeypatch.setattr(job.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 2, stdout=stdout, stderr=""))
    assert job._speak_many([a, b], tmp_path) == {
        a: (0, ["SUMMARY: of the lesson", "SUMMARY: 2 span(s), ok: 2", "(ssml) SUMMARY: 2 span(s), ok: 2"]),
        b: (2, [bad, "(ssml) SUMMARY: 1 span(s), ok: 1"])}


def test_a_page_of_problems_runs_two_node_processes_in_all(tmp_path, monkeypatch):
    import json

    from backend import problems

    def ocr(img, out_dir, device, photo=False):
        out_dir.mkdir(parents=True, exist_ok=True)
        return "\n\n".join(PAGE), None
    monkeypatch.setattr(problems, "split_dir", lambda ocr_dir: [
        {"label": str(i), "boxes": [], "text": text} for i, text in enumerate(PAGE, 1)])
    runs = _count_node_runs(monkeypatch)
    image = tmp_path / "q.png"
    image.write_bytes(b"")
    r = job.run_job(image, tmp_path / "work", "cpu", tts=False, ocr=ocr)
    assert len(runs) == 2 and sorted("--casual" in cmd for cmd in runs) == [False, True]
    spoken = [p["speech"] for p in r["stages"]["problems"]]
    assert [sp["strict_ok"] for sp in spoken] == [True, False, True, True]
    assert all("formal" in sp for sp in spoken)
    assert json.dumps(spoken[0]["summary"]) == json.dumps(
        ["SUMMARY: 2 span(s), ok: 2", "(ssml) SUMMARY: 2 span(s), ok: 2"])


def _ready_items(n):
    return [{"speech": {"strict_ok": True, "ssml": "<speak/>"}} for _ in range(n)]


def test_an_exam_page_sends_all_its_problems_to_azure_at_once(tmp_path, monkeypatch):
    together = threading.Barrier(11, timeout=10)

    def synth(ssml, path):
        together.wait()
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", synth)
    assert job._synthesize_problems(_ready_items(11), tmp_path) == [("ready", "")] * 11


def test_a_longer_page_never_has_more_than_twelve_azure_calls_open(tmp_path, monkeypatch):
    lock, open_now, most = threading.Lock(), [0], [0]

    def synth(ssml, path):
        with lock:
            open_now[0] += 1
            most[0] = max(most[0], open_now[0])
        time.sleep(0.02)
        with lock:
            open_now[0] -= 1
        return "ready", ""
    monkeypatch.setattr(job, "_synthesize", synth)
    job._synthesize_problems(_ready_items(40), tmp_path)
    assert most[0] == 12

