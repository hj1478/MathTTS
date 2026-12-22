"""The spending caps: the ledger, and that nothing paid for is started once a cap is reached."""
import threading
import time

import pytest

from backend import budget, job, modal_app
from pipeline import meter
from test_backend import _done_page, _FakeDict, _FakeWorker, _post_image, api  # noqa: F401
from test_modal_app_rules import _azure_returns_the_ssml_as_the_audio, container, worker  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore:The .* function is executing locally")
DEC_31 = 1798754400.0   # 2026-12-31 22:00 UTC


class _LockedDict(_FakeDict):
    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()

    def _put(self, k, v, skip_if_exists=False):
        with self.lock:
            return super()._put(k, v, skip_if_exists)


def test_a_spend_that_does_not_fit_is_refused_and_names_the_period():
    ledger = budget.Ledger(_FakeDict(), lambda: DEC_31)
    limits = {"day": 100, "month": 150}
    assert ledger.take("c", 100, limits) is None
    assert ledger.take("c", 1, limits) == "day"
    assert ledger.spent("c", "month") == 100


def test_a_new_day_opens_again_until_the_month_is_used_up():
    now = [DEC_31 - 86400]
    ledger = budget.Ledger(_FakeDict(), lambda: now[0])
    limits = {"day": 100, "month": 150}
    assert ledger.take("c", 100, limits) is None
    now[0] += 86400
    assert ledger.take("c", 60, limits) == "month"
    now[0] += 86400                                   # January
    assert ledger.take("c", 100, limits) is None


def test_containers_spending_at_once_never_pass_the_limit_or_lose_a_spend():
    store = _LockedDict()
    taken = []

    def spend():
        for _ in range(20):
            if budget.Ledger(store, lambda: DEC_31).take("c", 1, {"day": 100}) is None:
                taken.append(1)
    threads = [threading.Thread(target=spend) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(taken) == 100 == budget.Ledger(store, lambda: DEC_31).spent("c", "day")


def test_a_hint_that_lags_behind_does_not_hide_spends():
    store = _FakeDict()
    ledger = budget.Ledger(store, lambda: DEC_31)
    for _ in range(5):
        ledger.record("c", 10, ["day"])
    store.d["c|2026-12-31|last"] = (2, 20)
    assert ledger.spent("c", "day") == 50


def test_old_periods_are_forgotten_and_current_ones_kept():
    now = [DEC_31 - 86400]
    ledger = budget.Ledger(_FakeDict(), lambda: now[0])
    ledger.record("c", 10, ["day", "month"])
    now[0] += 86400
    assert ledger.forget_old() == 2
    assert (ledger.spent("c", "day"), ledger.spent("c", "month")) == (0, 10)


def test_seconds_left_ends_with_the_utc_day_and_month():
    assert budget.seconds_left("day", DEC_31) == budget.seconds_left("month", DEC_31) == 7201


def _gpu_used(usd):
    budget.Ledger(modal_app.usage).record("gpu_s", usd / modal_app.GPU_USD_PER_S + 1, ["day", "month"])


@pytest.mark.parametrize("path", ["/jobs", "/warmup"])
def test_no_gpu_work_starts_once_the_gpu_budget_is_used_up(api, path):
    client, _, _ = api
    _gpu_used(modal_app.GPU_USD["day"])
    r = _post_image(client) if path == "/jobs" else client.post(path)
    assert r.status_code == 503 and r.json()["error"]["code"] == "budget_reached"
    assert 0 < int(r.headers["Retry-After"]) <= 86401
    assert _FakeWorker.spawned == []


def test_results_can_still_be_read_when_the_gpu_budget_is_used_up(api):
    client, store, _ = api
    _done_page(store)
    _gpu_used(modal_app.GPU_USD["month"])
    assert client.get("/jobs/abc123").status_code == 200
    assert client.get("/audio/abc123/1").content == b"one"


def test_a_full_queue_takes_no_more_jobs(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setattr(_FakeWorker, "backlog", modal_app.MAX_QUEUED_JOBS)
    r = _post_image(client)
    assert r.status_code == 503 and r.json()["error"]["code"] == "busy" and _FakeWorker.spawned == []


def test_bad_uploads_run_out_too(api):
    client, _, _ = api
    codes = [client.post("/jobs", files={"image": ("q.png", b"junk", "image/png")}).status_code
             for _ in range(modal_app.UPLOAD_LIMIT_PER_HOUR + 1)]
    assert set(codes[:-1]) == {415} and codes[-1] == 429


def test_warmups_close_together_start_one_worker(api):
    client, store, _ = api
    assert [client.post("/warmup").status_code for _ in range(5)] == [202] * 5
    assert len(_FakeWorker.spawned) == 1
    store.d["warm:last"] = time.time() - modal_app.WARM_AGAIN_AFTER_S - 1
    client.post("/warmup")
    assert len(_FakeWorker.spawned) == 2


def test_one_client_cannot_flood_the_web_containers(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setattr(modal_app, "REQUEST_LIMIT_PER_MINUTE", 3)
    monkeypatch.setattr(modal_app, "time", type("T", (), {"time": staticmethod(lambda: 7200.5)}))
    codes = [client.get("/jobs/none").status_code for _ in range(4)]
    assert codes == [404, 404, 404, 429]


def _speech(ssml):
    return {"speech": {"text": "t", "ssml": ssml, "strict_ok": True, "summary": []}}


def _speak_js_stand_in(cmd, first_path, casual, files=1):
    from pathlib import Path
    from types import SimpleNamespace
    out = Path(cmd[cmd.index("--write") + 1])
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    for path in cmd[-files:]:
        base = Path(path).name.removesuffix(".norm.md")
        (out / f"{base}.stitched.txt").write_text("하나", encoding="utf-8")
        (out / f"{base}.stitched.ssml").write_text("<speak>하나</speak>", encoding="utf-8")
        lines += [path, "SUMMARY: 0 span(s), ok: 0", path, "(ssml) SUMMARY: 0 span(s), ok: 0"]
    return SimpleNamespace(returncode=0, stdout="\n".join(lines))


def _no_azure(monkeypatch):
    sent = []
    monkeypatch.setattr(job, "_synthesize", lambda ssml, path: sent.append(ssml) or ("ready", ""))
    return sent


def test_nothing_is_sent_to_azure_once_the_characters_are_used_up(monkeypatch, tmp_path):
    sent = _no_azure(monkeypatch)
    monkeypatch.setattr(modal_app, "AZURE_CHARS", {"day": 10, "month": 100})
    assert job._voice("<speak>12345678</speak>", tmp_path / "a", modal_app._spend_chars)[0] == "ready"
    status, detail = job._voice("<speak>123</speak>", tmp_path / "a", modal_app._spend_chars)
    assert status == "quota_reached" and job._message(status, detail) == job.TODAY_MESSAGE
    assert len(sent) == 1


def test_a_page_is_paid_for_once_and_sends_nothing_if_refused(monkeypatch, tmp_path):
    sent, asked = _no_azure(monkeypatch), []
    items = [_speech("<speak>가나</speak>") for _ in range(3)]
    job._synthesize_problems(items, tmp_path, spend=lambda chars: asked.append(chars))
    assert asked == [6] and len(sent) == 3
    got = job._synthesize_problems(items, tmp_path, spend=lambda chars: "month")
    assert {status for status, _ in got} == {"quota_reached"} and len(sent) == 3


def test_a_budget_that_cannot_be_read_sends_nothing(monkeypatch, tmp_path):
    sent = _no_azure(monkeypatch)

    def down(chars):
        raise ConnectionError("x")
    assert job._voice("<speak>1</speak>", tmp_path / "a", down)[0] == "failed" and sent == []


def test_a_page_is_read_aloud_only_up_to_its_character_limit(monkeypatch, tmp_path):
    sent = _no_azure(monkeypatch)
    items = [_speech("<speak>" + "가" * 9_000 + "</speak>") for _ in range(4)]
    got = job._synthesize_problems(items, tmp_path)
    assert [status for status, _ in got] == ["ready", "ready", "skipped", "skipped"] and len(sent) == 2
    assert job._message(*got[-1]) == job.TOO_LONG_MESSAGE
    assert job._voice("<speak>" + "가" * 20_001 + "</speak>", tmp_path / "a")[0] == "skipped"


def test_a_job_s_page_is_counted_before_azure_hears_it(worker, monkeypatch):
    _azure_returns_the_ssml_as_the_audio(monkeypatch)
    monkeypatch.setattr(job, "_node", _speak_js_stand_in)
    worker.ocr.page = ["1. 하나", "2. 둘"]
    worker.store.d["job:j1"] = {"status": "queued", "stage": None, "created": time.time()}
    worker.run("j1", b"png", ".png")
    ready = worker.store.d["job:j1"]["result"]
    said = sum(meter.azure_billable_chars(p["speech"]["ssml"], True) for p in ready["stages"]["problems"])
    assert ready["audio"]["status"] == "ready" and said > 0
    assert budget.Ledger(modal_app.usage).spent("azure_chars", "day") == said


def test_a_formal_reading_is_counted(worker, monkeypatch):
    _azure_returns_the_ssml_as_the_audio(monkeypatch)
    monkeypatch.setattr(modal_app, "AZURE_CHARS", {"day": 0, "month": 0})
    status, _, data = modal_app.formal_tts.local("<speak>x</speak>")
    assert (status, data) == ("quota_reached", None)
    monkeypatch.setattr(modal_app, "AZURE_CHARS", {"day": 9, "month": 9})
    assert modal_app.formal_tts.local("<speak>가나다</speak>")[0] == "ready"
    assert budget.Ledger(modal_app.usage).spent("azure_chars", "month") == meter.azure_billable_chars("가나다", False)


def test_a_worker_records_its_start_and_its_time(container):
    container.start()
    spent = budget.Ledger(modal_app.usage).spent("gpu_s", "month")
    assert spent >= modal_app.COLD_START_S + modal_app.SCALEDOWN_S
