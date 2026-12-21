import ast
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import types
import weakref
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from modal._partial_function import _find_callables_for_obj, _PartialFunctionFlags

from backend import job, modal_app, ocr_proc, ocr_server
from test_backend import _an_ocr_server_stand_in
from pipeline import azure_tts, llm, meter, normalize, ocr_vl, run
from scripts import (direct_claude, dot_eval, dot_reading_probe, grade_readings, meter_modal, meter_report,
                     meter_run, modal_diagnostics, question_audio, smoke_test)

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.filterwarnings("ignore:The .* function is executing locally")
DOT = dot_eval.DOT
REFUSED, RAISED = "a call Azure refuses", "a call the SDK raises on"


def run_cli(monkeypatch, script, *arguments):
    monkeypatch.setattr(sys, "argv", [script.__name__, *map(str, arguments)])
    script.main()


def write_files(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def write_records(path, records):
    write_files(path.parent, {path.name: "".join(json.dumps(record) + "\n" for record in records)})


def read_records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def meter_record(kind, stage, route="modal", problem="job-1", **fields):
    return {"ts": 1000.0, "run": "r1", "route": route, "problem": problem, "stage": stage, "kind": kind,
            **fields}


def imported_modules(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    return names


def ways_to_import_by_name_used_in(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    used = ({node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            | {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)})
    return used & {"__import__", "import_module", "run_path", "run_module", "spec_from_file_location", "exec",
                   "include"}


def definitions_of_the_deployed_app():
    return ast.parse((ROOT / "backend" / "modal_app.py").read_text(encoding="utf-8")).body


def options_of_the_worker():
    worker = next(node for node in definitions_of_the_deployed_app()
                  if isinstance(node, ast.ClassDef) and node.name == "Worker")
    given = next(decorator for decorator in worker.decorator_list if isinstance(decorator, ast.Call))
    options = ast.Expression(ast.Call(ast.Name("dict", ast.Load()), [], given.keywords))
    return eval(compile(ast.fix_missing_locations(options), "backend/modal_app.py", "eval"), vars(modal_app))


def registered_on_the_deployed_app():
    def is_the_app(decorator):
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        return (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                and target.value.id == "app")
    return {node.name for node in definitions_of_the_deployed_app()
            if any(map(is_the_app, getattr(node, "decorator_list", [])))}


def asks_for_a_fallback(request):
    return ("fallbacks" in request or "fallbacks" in (request.get("extra_body") or {})
            or any("fallback" in beta for beta in request.get("betas") or []))


def azure_calls_sent_and_metered(azure, records_file):
    sent = [(request["kind"], request["payload"], request["format"]) for request in azure.sent]
    metered_calls = [(record["stage"], record["mode"], record["billable_chars"])
                     for record in read_records(records_file) if record["kind"] == "tts"]
    azure.sent.clear()
    return sent, metered_calls


def calls_and_waits_up_to_the_last_call(azure):
    until_now = azure.calls_and_waits[:]
    azure.calls_and_waits.clear()
    while until_now and until_now[-1] != "call":
        until_now.pop()
    return until_now


def run_py_in_this_process(monkeypatch):
    start_process, exit_codes = subprocess.run, []

    def started(command, **options):
        if command[0] == "node":
            return start_process(command, **options)
        code = 0
        if Path(command[1]).name == "run.py":
            monkeypatch.setattr(sys, "argv", command[1:])
            try:
                run.main()
            except SystemExit as stop:
                code = stop.code
            exit_codes.append(code)
        return subprocess.CompletedProcess(command, code, "", "")
    monkeypatch.setattr(subprocess, "run", started)
    return exit_codes


def job_polled_by_meter_modal(page):
    meter_modal.run_job("http://service", page, None, "modal-warm", record=False)


def job_polled_by_smoke_test(page):
    with suppress(SystemExit):
        smoke_test.run_once("http://service", page)


class ClockOfTheWorker:
    now = 0.0

    def monotonic(self):
        return self.now

    def time(self):
        return 1000.0 + self.now

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture(autouse=True)
def environment_put_back_with_metering_off():
    with patch.dict(os.environ):
        for setting in [name for name in os.environ if name.startswith("MATHTTS_METER")]:
            del os.environ[setting]
        yield


@pytest.fixture
def metering_run(monkeypatch, tmp_path):
    monkeypatch.setattr(meter_run, "ROOT", tmp_path)
    return tmp_path / "work" / "metering" / "r1"


@pytest.fixture
def azure(monkeypatch):
    class SpeechConfig:
        def __init__(self, **credentials):
            self.output_format = None

        def set_speech_synthesis_output_format(self, output_format):
            self.output_format = output_format

    class SpeechSynthesizer:
        def __init__(self, speech_config, audio_config):
            self.config, self.wav = speech_config, Path(audio_config.filename)

        def answer(self, kind, payload):
            speech.sent.append({"kind": kind, "payload": payload, "format": self.config.output_format,
                                "wav": self.wav.name})
            speech.calls_and_waits.append("call")
            if speech.failure == RAISED:
                raise RuntimeError("no connection")
            if speech.failure == REFUSED:
                refusal = SimpleNamespace(reason="Error", error_details="no connection")
                return SimpleNamespace(get=lambda: SimpleNamespace(reason="canceled",
                                                                   cancellation_details=refusal))
            self.wav.write_bytes(b"\0" * 45)
            return SimpleNamespace(get=lambda: SimpleNamespace(reason="completed",
                                                               audio_duration=timedelta(seconds=1)))

        def speak_ssml_async(self, ssml):
            return self.answer("ssml", ssml)

        def speak_text_async(self, text):
            return self.answer("text", text)

    def wait(seconds):
        speech.calls_and_waits.append(seconds)
        pause(min(seconds, 0.001))

    speech = types.ModuleType("azure.cognitiveservices.speech")
    speech.sent, speech.calls_and_waits, speech.failure = [], [], None
    speech.SpeechConfig, speech.SpeechSynthesizer = SpeechConfig, SpeechSynthesizer
    speech.audio = SimpleNamespace(AudioOutputConfig=lambda filename: SimpleNamespace(filename=filename))
    speech.SpeechSynthesisOutputFormat = SimpleNamespace(Riff24Khz16BitMonoPcm="wav",
                                                         Audio24Khz48KBitRateMonoMp3="mp3")
    speech.ResultReason = SimpleNamespace(SynthesizingAudioCompleted="completed", Canceled="canceled")
    cognitiveservices = types.ModuleType("azure.cognitiveservices")
    cognitiveservices.speech = speech
    package = types.ModuleType("azure")
    package.cognitiveservices = cognitiveservices
    for module in (package, cognitiveservices, speech):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(azure_tts, "load_dotenv", lambda: None)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "no real key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "nowhere")
    monkeypatch.delenv("AZURE_SPEECH_ENDPOINT", raising=False)
    pause = time.sleep
    monkeypatch.setattr(time, "sleep", wait)
    return speech


@pytest.fixture
def claude(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    requests_sent = []

    class Client:
        def __init__(self, **options):
            self.messages = self.beta = self

        def create(self, **request):
            requests_sent.append(request)
            return SimpleNamespace(
                model=request["model"], stop_reason="end_turn", _request_id="req_1",
                usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                      cache_creation_input_tokens=0),
                content=[SimpleNamespace(type="text", text=json.dumps({"problems": ["일 번. 엑스 더하기 일"]}))])

        @contextmanager
        def stream(self, **request):
            yield SimpleNamespace(get_final_message=lambda: self.create(**request))

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setenv("CLAUDE_API_KEY", "no real key")
    return requests_sent


@pytest.fixture
def service_whose_job_is_done_at_the_third_poll(monkeypatch):
    waits, states = [], ["running", "running", "done"]

    def answer(status_code, **body):
        return SimpleNamespace(status_code=status_code, json=lambda: body, text="")
    monkeypatch.setattr(requests, "post", lambda url, **sent: answer(202, id="job-1"))
    monkeypatch.setattr(requests, "get", lambda url, **sent: answer(
        200, status=states.pop(0), stage_status={}, stages={}))
    monkeypatch.setattr(time, "sleep", waits.append)
    return SimpleNamespace(waits=waits)


@pytest.fixture
def metered_worker(monkeypatch, tmp_path):
    clock = ClockOfTheWorker()

    class OcrProcess:
        info = "a stand-in"

        def __init__(self, device, **options):
            pass

        def start(self, timeout):
            clock.now += 20.0

        def run(self, image, out_dir, timeout, photo=False):
            clock.now += 7.0
            return "", ""

        def close(self):
            pass

    monkeypatch.setenv("MATHTTS_METER", "1")
    monkeypatch.setenv("MODAL_TASK_ID", "ta-1")
    monkeypatch.setattr(modal_app, "METER", True)
    monkeypatch.setattr(modal_app, "DATA", tmp_path)
    monkeypatch.setattr(modal_app, "time", clock)
    monkeypatch.setattr(meter, "time", clock)
    monkeypatch.setattr(modal_app, "store", SimpleNamespace(get=lambda key: {"status": "failed"}))
    monkeypatch.setattr(modal_app, "volume", SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(ocr_proc, "OcrProcess", OcrProcess)
    _an_ocr_server_stand_in(monkeypatch)
    worker = modal_app.Worker()

    def hooks(kind):
        return _find_callables_for_obj(worker._cached_user_cls_instance(), kind).values()

    def restored_as(task, wake_s):
        monkeypatch.setenv("MODAL_TASK_ID", task)
        monkeypatch.setattr(ocr_server, "wake", lambda port: setattr(clock, "now", clock.now + wake_s))
        for hook in hooks(_PartialFunctionFlags.ENTER_POST_SNAPSHOT):
            hook()
        worker._entered = True
    return SimpleNamespace(
        load=worker.warm.local, run=worker.run.local, clock=clock, restored_as=restored_as,
        load_for_the_snapshot=lambda: [hook() for hook in hooks(_PartialFunctionFlags.ENTER_PRE_SNAPSHOT)],
        records=lambda task="ta-1": read_records(tmp_path / "metering" / f"{task}.jsonl"))


@pytest.fixture
def inbox_eval(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(ROOT / "scripts")
    script = importlib.import_module("scripts.inbox_eval")
    monkeypatch.setattr(script, "INBOX", tmp_path / "inbox")
    monkeypatch.setattr(script, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(script, "SUGGESTED", tmp_path / "suggested_cases.json")
    return script


@pytest.fixture
def findings_kept(inbox_eval, monkeypatch):
    def kept(*findings):
        monkeypatch.setattr(inbox_eval, "chat_json", lambda *asked, **options: ({"findings": list(findings)}, ""))
        return inbox_eval.judge_page({"model": "a stand-in"}, "$x+1=3$", "x 더하기 1 은 3", "sheet_0")[0]
    return kept


@pytest.fixture
def cached_ocr(monkeypatch, tmp_path):
    monkeypatch.setattr(question_audio, "ROOT", tmp_path)
    monkeypatch.setattr(question_audio, "REPEATING_QUESTIONS", [])
    for folder in ("output", "runs"):
        (tmp_path / "work" / folder).mkdir(parents=True)
    return tmp_path / "work"


@pytest.mark.parametrize("flags", [
    ("--phase", "tts"),
    ("--route", "again", "--reuse-ocr", "local-default", "--phase", "text"),
], ids=["only stage 4", "the OCR of another route"])
def test_local_with_stage_1_skipped_gives_run_py_a_folder_it_accepts_and_never_opens(
        monkeypatch, tmp_path, metering_run, flags):
    write_files(tmp_path, {"inbox/sheet.pdf": "a sheet"})
    monkeypatch.setattr(meter_run, "SAMPLE_DIRS", [tmp_path / "inbox"])
    write_files(metering_run / "local-default" / "sheet" / "output",
                {"sheet_1.md": "x=1", "sheet_1.norm.md": "$x=1$"})
    exit_codes = run_py_in_this_process(monkeypatch)
    run_cli(monkeypatch, meter_run, "local", "--run", "r1", *flags)
    assert exit_codes == [0]
    assert not list(metering_run.glob("*/sheet/pages"))


@pytest.mark.parametrize("failure", [REFUSED, RAISED])
def test_direct_gives_a_failed_azure_call_the_one_retry_the_service_gives_it_after_the_same_wait(
        monkeypatch, tmp_path, metering_run, azure, failure):
    azure.failure = failure
    write_files(metering_run, {"pages/doc/doc_p1.png": "a page",
                               "direct-gpt-4o/text/doc_p1.json": json.dumps(["일 더하기 일은 이"])})
    monkeypatch.setattr(llm, "openai_cfg", lambda model=None: {"model": model})
    run_cli(monkeypatch, meter_run, "direct", "--run", "r1", "--phase", "tts", "--limit", "1")
    by_direct = calls_and_waits_up_to_the_last_call(azure)
    job._synthesize("<speak>일</speak>", tmp_path / "service.mp3")
    assert by_direct == calls_and_waits_up_to_the_last_call(azure)
    assert by_direct.count("call") == 2


def test_stage34_sends_azure_what_the_service_sends_for_the_same_problem(
        monkeypatch, tmp_path, metering_run, azure):
    problem = "$x \\ge 3$ 일 때 $\\frac{x+1}{x-1}$ 의 값"
    write_files(tmp_path, {"problems.txt": problem + "\n"})
    monkeypatch.setattr(meter_run, "PROBLEMS_30", tmp_path / "problems.txt")
    run_cli(monkeypatch, meter_run, "stage34", "--run", "r1")
    by_stage34 = azure_calls_sent_and_metered(azure, metering_run / "records.jsonl")

    def ocr(image, out_dir, device, **options):
        out_dir.mkdir(parents=True, exist_ok=True)
        return problem, None
    monkeypatch.setenv("MATHTTS_METER", "1")
    monkeypatch.setenv("MATHTTS_METER_FILE", str(tmp_path / "service.jsonl"))
    page = job.run_job(tmp_path / "page.png", tmp_path / "service", "cpu", ocr=ocr)
    job.formal_audio(page["stages"]["speech"]["formal"]["ssml"])
    assert by_stage34 == azure_calls_sent_and_metered(azure, tmp_path / "service.jsonl")
    assert [stage for stage, _, _ in by_stage34[1]] == ["tts", "tts_formal"]


@pytest.mark.parametrize("poll_a_job", [job_polled_by_meter_modal, job_polled_by_smoke_test],
                         ids=["meter_modal", "smoke_test"])
def test_a_script_waits_between_two_polls_of_a_job_as_long_as_the_api_document_tells_clients(
        tmp_path, service_whose_job_is_done_at_the_third_poll, poll_a_job):
    told = re.search(r"Poll every ([\d.]+) s", (ROOT / "docs" / "API.md").read_text(encoding="utf-8"))
    write_files(tmp_path, {"page.png": "a page"})
    poll_a_job(tmp_path / "page.png")
    assert service_whose_job_is_done_at_the_third_poll.waits == [pytest.approx(float(told.group(1)), abs=0.01)] * 2


def test_a_worker_second_is_priced_with_the_gpu_and_the_memory_the_worker_is_given():
    rates, given = meter_report.PRICES["modal"], options_of_the_worker()
    assert meter_report.modal_second(1.0) == pytest.approx(
        rates["gpu_per_second"][given["gpu"]] + given["memory"] / 1024 * rates["memory_per_gib_second"]
        + rates["cpu_per_core_second"])


def test_the_report_and_the_app_agree_on_how_long_an_idle_worker_stays_up():
    assert meter_report.SCALEDOWN_S == options_of_the_worker()["scaledown_window"]


def test_the_life_of_a_container_runs_from_the_start_of_its_model_load_to_its_stop():
    _, passes = meter_report.section_modal([
        meter_record("client_job", "job", route="modal-cold", job="job-1", ok=True, wall_s=31.0, problems=1),
        meter_record("job", "job", route="modal-cold", task="ta-1", ok=True, wall_s=30.0),
        meter_record("container", "start", problem=None, task="ta-1", ts=100.0, load_s=20.0),
        meter_record("container", "stop", problem=None, task="ta-1", ts=200.0)], None)
    cold = passes["modal-cold"]
    assert (cold["load_s"], cold["active_s"], cold["idle_s"]) == (20.0, 30.0, 70.0)


@pytest.mark.parametrize("recorded, priced_as", [
    ({"gpu": "T4"}, "T4"), ({"gpu": "L4"}, "L4"), ({}, None),
], ids=["a T4", "an L4", "no GPU recorded: the worker's"])
def test_a_pass_is_priced_at_the_gpu_its_containers_recorded(recorded, priced_as):
    priced_as = priced_as or options_of_the_worker()["gpu"]
    text, passes = meter_report.section_modal([
        meter_record("client_job", "job", route="modal-cold", job="job-1", ok=True, wall_s=31.0, problems=1),
        meter_record("job", "job", route="modal-cold", task="ta-1", ok=True, wall_s=30.0),
        meter_record("container", "start", problem=None, task="ta-1", ts=100.0, load_s=20.0, **recorded),
        meter_record("container", "stop", problem=None, task="ta-1", ts=200.0)], None)
    rates = meter_report.PRICES["modal"]
    held = rates["gpu_per_second"][priced_as] + options_of_the_worker()["memory"] / 1024 * rates[
        "memory_per_gib_second"]
    assert passes["modal-cold"]["est"] == pytest.approx(
        120 * held + (20 * 1.0 + 100 * 0.125) * rates["cpu_per_core_second"])
    assert f"list rates ({priced_as} + " in text
    assert len({rates["gpu_per_second"][gpu] for gpu in ("T4", "L4", options_of_the_worker()["gpu"])}) == 3


def test_a_pass_whose_containers_recorded_two_gpus_is_priced_at_the_workers():
    _, passes = meter_report.section_modal([
        *(record for job_id, task, gpu in (("job-1", "ta-1", "T4"), ("job-2", "ta-2", "L4")) for record in (
            meter_record("client_job", "job", route="modal-cold", problem=job_id, job=job_id, ok=True, wall_s=31.0,
                         problems=1),
            meter_record("job", "job", route="modal-cold", problem=job_id, task=task, ok=True, wall_s=30.0),
            meter_record("container", "start", problem=None, task=task, ts=100.0, load_s=20.0, gpu=gpu),
            meter_record("container", "stop", problem=None, task=task, ts=200.0)))], None)
    assert passes["modal-cold"]["est"] == pytest.approx(
        2 * (20 * meter_report.modal_second(1.0) + 100 * meter_report.modal_second(0.125)))


def test_a_pass_says_how_many_of_its_containers_started_from_a_snapshot_and_what_is_not_counted_for_them():
    def a_pass(*containers):
        return meter_report.section_modal([
            record for number, restored in enumerate(containers, 1) for record in (
                meter_record("client_job", "job", route="modal-cold", problem=f"job-{number}", job=f"job-{number}",
                             ok=True, wall_s=11.0, problems=1),
                meter_record("job", "job", route="modal-cold", problem=f"job-{number}", task=f"ta-{number}", ok=True,
                             wall_s=10.0),
                meter_record("container", "start", problem=None, task=f"ta-{number}", ts=100.0, load_s=0.5,
                             **restored),
                meter_record("container", "stop", problem=None, task=f"ta-{number}", ts=200.0))], None)
    text, passes = a_pass({"restored": False}, {"restored": True}, {"restored": True}, {})
    assert passes["modal-cold"]["restored"] == 2
    assert ("2 of these 4 container(s) started from a memory snapshot: the cold start s of each is its wake-up "
            "only, and the restore before it is in none of the figures above.") in text
    text, passes = a_pass({"restored": False}, {})
    assert passes["modal-cold"]["restored"] == 0 and "memory snapshot" not in text


def test_the_start_record_of_a_container_tells_when_its_model_load_began_and_how_long_it_took(metered_worker):
    metered_worker.load()
    assert [(record["ts"] - record["load_s"], record["load_s"]) for record in metered_worker.records()
            if record["kind"] == "container"] == [(1000.0, 27.0)]


def test_the_container_that_made_the_snapshot_counts_its_start_from_its_load_to_its_wake(metered_worker):
    metered_worker.load_for_the_snapshot()
    metered_worker.clock.now += 3.0
    metered_worker.restored_as("ta-1", wake_s=0.5)
    (start,) = [record for record in metered_worker.records() if record["kind"] == "container"]
    assert (start["restored"], start["ts"] - start["load_s"], start["load_s"], start["warmup_call_s"]) == (
        False, 1000.0, 30.5, 7.0)


def test_a_restored_container_records_its_own_start_and_jobs_and_counts_only_its_wake_as_its_load(metered_worker):
    metered_worker.load_for_the_snapshot()
    metered_worker.clock.now += 3600.0
    metered_worker.restored_as("ta-2", wake_s=0.5)
    metered_worker.run("job-1", b"", ".png")
    start, job = (next(record for record in metered_worker.records("ta-2") if record["kind"] == kind)
                  for kind in ("container", "job"))
    assert (start["task"], start["restored"], start["ts"], start["load_s"]) == ("ta-2", True, 4627.5, 0.5)
    assert "warmup_call_s" not in start and job["task"] == "ta-2"
    with pytest.raises(FileNotFoundError):
        metered_worker.records("ta-1")


def test_what_a_worker_recorded_for_a_job_is_reported_under_the_pass_the_job_ran_in(monkeypatch, tmp_path):
    passes = {"modal-warm": "job-1", "modal-cold": "job-2"}
    spoken = {job_id: meter_record("tts", "tts", problem=job_id, ok=True, mode="ssml", item="audio.mp3",
                                   wall_s=1.0, billable_chars=millions * 1_000_000, chars_spoken=400, audio_s=9.0)
              for job_id, millions in (("job-1", 2), ("job-2", 7))}
    write_records(tmp_path / "work" / "metering" / "r1" / "records.jsonl", [
        meter_record("client_job", "job", route=route, problem=job_id, job=job_id, ok=True, wall_s=12.0,
                     problems=1) for route, job_id in passes.items()])
    write_records(tmp_path / "work" / "metering" / "r1" / "modal" / "ta-1.jsonl", [
        meter_record("container", "start", problem=None, task="ta-1", ts=980.0, load_s=20.0),
        *(meter_record("job", "job", problem=job_id, task="ta-1", ok=True, wall_s=10.0) for job_id in spoken),
        *(meter_record("stage", f"stage of {job_id}", problem=job_id, ok=True, wall_s=3.0) for job_id in spoken),
        *spoken.values(),
        meter_record("container", "stop", problem=None, task="ta-1", ts=1100.0)])
    monkeypatch.setattr(meter_report, "ROOT", tmp_path)
    run_cli(monkeypatch, meter_report, "--run", "r1", "--out", tmp_path / "report.md")
    reported = {section.split("`")[1]: section
                for section in (tmp_path / "report.md").read_text(encoding="utf-8").split("\n## ")
                if section.startswith("Route ")}
    for route, job_id in passes.items():
        assert f"stage of {job_id}" in reported[route]
        assert meter_report.usd(meter_report.tts_cost(spoken[job_id]), 3) in reported[route]


def test_a_worker_records_a_job_under_the_route_modal_and_the_id_of_the_job(metered_worker):
    metered_worker.run("job-1", b"", ".png")
    assert [(record["route"], record["problem"]) for record in metered_worker.records()
            if record["kind"] == "job"] == [("modal", "job-1")]


def test_meter_modal_records_a_job_under_its_pass_and_the_id_the_service_gave_it(
        monkeypatch, tmp_path, metering_run, service_whose_job_is_done_at_the_third_poll):
    write_files(metering_run, {"pages/doc/doc_p1.png": "a page"})
    monkeypatch.setattr(meter_modal, "ROOT", tmp_path)
    monkeypatch.setattr(meter_modal, "containers", lambda: [])
    run_cli(monkeypatch, meter_modal, "run", "--run", "r1", "--pass", "cold", "--url", "http://service",
            "--limit", "1")
    assert [(record["route"], record["problem"], record["job"])
            for record in read_records(metering_run / "records.jsonl")
            if record["kind"] == "client_job"] == [("modal-cold", "job-1", "job-1")]


def test_the_smoke_test_imports_only_requests_beside_the_standard_library():
    assert imported_modules(ROOT / "scripts" / "smoke_test.py") <= {"requests", *sys.stdlib_module_names}
    assert not ways_to_import_by_name_used_in(ROOT / "scripts" / "smoke_test.py")


@pytest.mark.parametrize("stages, heard", [
    ({"problems": [{"label": "1", "speech": {"text": "일 번. 엑스 더하기 일", "strict_ok": True}},
                   {"label": "2", "speech": {"text": "이 번. 읽다 만 수식", "strict_ok": False}},
                   {"label": "3", "speech": {"text": " ", "strict_ok": True}}]},
     ["일 번. 엑스 더하기 일", "(2: nothing is read aloud for this one)",
      "(3: nothing is read aloud for this one)"]),
    ({"speech": {"text": "읽다 만 수식", "strict_ok": False}}, ["(nothing is read aloud for this one)"]),
], ids=["a page split into problems", "a page read as a whole"])
def test_a_problem_the_service_makes_no_audio_for_reaches_the_judge_as_not_read(
        monkeypatch, tmp_path, stages, heard):
    write_files(tmp_path / "work" / "metering" / "r1" / "modal-warm" / "jobs",
                {"doc_p1.json": json.dumps({"stages": stages})})
    monkeypatch.setattr(grade_readings, "ROOT", tmp_path)
    monkeypatch.setattr(grade_readings.meter_run, "ROOT", tmp_path)
    assert grade_readings.readings("r1", "doc_p1")["pipeline"] == heard


def test_a_page_read_by_claude_is_sent_with_no_fallback_model(monkeypatch, tmp_path, claude):
    write_files(tmp_path / "work" / "metering" / "r1" / "pages" / "doc", {"doc_p1.png": "a page"})
    monkeypatch.setattr(direct_claude.meter_run, "ROOT", tmp_path)
    monkeypatch.setattr(direct_claude, "load_dotenv", lambda: None)
    run_cli(monkeypatch, direct_claude, "read", "--run", "r1", "--limit", "1")
    assert len(claude) == 1 and not asks_for_a_fallback(claude[0])


def test_the_deployed_app_holds_the_worker_the_formal_reading_the_web_api_and_the_cleanup_and_nothing_else():
    assert registered_on_the_deployed_app() == {"Worker", "formal_tts", "web", "cleanup"}


def test_the_diagnostics_are_an_app_of_their_own_and_the_deployed_app_imports_no_script():
    scripts = {"scripts", *(script.stem for script in (ROOT / "scripts").glob("*.py"))}
    assert not scripts & imported_modules(ROOT / "backend" / "modal_app.py")
    assert not ways_to_import_by_name_used_in(ROOT / "backend" / "modal_app.py")
    assert modal_diagnostics.app.name != modal_app.app.name


def test_the_review_lists_page_ten_after_page_two(inbox_eval, tmp_path):
    inbox_eval.review_pages(None, {f"kma3_{page}": "일 더하기 일" for page in (10, 2, 1)}, {}, tmp_path, "kma3")
    reviewed = json.loads((tmp_path / "review.json").read_text(encoding="utf-8"))
    assert [page["page"] for page in reviewed["pages"]] == ["kma3_1", "kma3_2", "kma3_10"]


def test_question_audio_takes_page_ten_after_page_two(cached_ocr):
    write_files(cached_ocr / "runs" / "kma3", {f"kma3_{page}.md": "1. 문제" for page in (10, 2, 1)})
    assert [label for _, label, _ in question_audio.collect()] == ["p1_q1", "p2_q1", "p10_q1"]


@pytest.mark.parametrize("cfg, page", [
    (None, "순환소수 0.16"),
    ({"model": "a stand-in"}, "0.16"),
    ({"model": "a stand-in"}, "순환소수 0.16"),
], ids=["no model is configured", "the page shows no sign of repetition", "the model restores nothing"])
def test_inbox_eval_drops_the_dots_file_of_an_earlier_run_when_it_patches_nothing(
        inbox_eval, monkeypatch, tmp_path, cfg, page):
    monkeypatch.setattr(inbox_eval.dot_check, "chat_json", lambda *asked, **options: ({"numbers": []}, ""))
    write_files(tmp_path, {"sheet_0.dots.md": "an earlier patch"})
    assert inbox_eval.restore_dots(cfg, tmp_path / "sheet_0.md", page) == page
    assert not (tmp_path / "sheet_0.dots.md").exists()


def test_inbox_eval_has_read_every_input_and_let_go_of_the_ocr_model_when_it_starts_node(
        inbox_eval, monkeypatch, tmp_path):
    start_process, models, read, when_node_started = subprocess.run, [], [], []

    class PaddleOCRVL:
        def __init__(self, *arguments, **options):
            self.a_part_that_refers_back_to_the_model = self
            models.append(weakref.ref(self))

        def predict(self, document, **options):
            read.append(Path(document).name)
            return [SimpleNamespace(markdown={"markdown_texts": "문제 $x+1$"})]

    def started(command, **options):
        if command[0] != "node":
            return start_process(command, **options)
        when_node_started.append((list(read), [model() is not None for model in models]))
        raise SystemExit("stopped as node was about to start")
    write_files(tmp_path / "inbox", {"a.png": "a page", "b.png": "a page"})
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCRVL=PaddleOCRVL))
    monkeypatch.setattr(ocr_vl, "_pipeline", None)
    monkeypatch.setattr(ocr_vl, "_photo_models", False)
    monkeypatch.setattr(subprocess, "run", started)
    with pytest.raises(SystemExit, match="node was about to start"):
        inbox_eval.process_inbox(None, False)
    assert when_node_started == [(["a.png", "b.png"], [False])]


@pytest.mark.parametrize("finding, kept", [
    ({"speech_quote": "x 더하기 1", "explanation": "wrong sign"}, True),
    ({"speech_quote": "x 빼기 1", "explanation": "wrong sign"}, False),
    ({"speech_quote": "x더하기 1", "explanation": "wrong sign"}, False),
    ({"speech_quote": "X 더하기 1", "explanation": "wrong sign"}, False),
    ({"speech_quote": "", "explanation": "nothing is said"}, True),
    ({"speech_quote": "x 더하기 1"}, False),
], ids=["quoted from the speech", "a quote the speech does not have", "a quote that lacks a space of the speech",
        "a quote in another letter case", "no quote", "no explanation"])
def test_a_finding_of_the_judge_is_kept_only_with_an_explanation_and_a_quote_copied_from_the_speech(
        findings_kept, finding, kept):
    assert bool(findings_kept(finding)) is kept


@pytest.mark.parametrize("finding, counted_as", [
    ({"explanation": "wrong sign", "severity": "error"}, "error"),
    ({"explanation": "odd phrasing", "severity": "warn"}, "warn"),
    ({"explanation": "wrong sign", "severity": "fatal"}, "warn"),
    ({"explanation": "wrong sign"}, "warn"),
], ids=["an error", "a warning", "a severity the judge made up", "no severity"])
def test_a_finding_counts_as_an_error_only_when_the_judge_calls_it_one_and_as_a_warning_otherwise(
        findings_kept, finding, counted_as):
    assert [kept["severity"] for kept in findings_kept(finding)] == [counted_as]


@pytest.mark.parametrize("suggested_case, kept", [
    ({"id": "sign", "input": "$x+1$", "must": ["더하기"]}, True),
    ({"id": "sign", "input": "$x+1$", "mustnot": ["빼기"]}, True),
    ({"input": "$x+1$", "must": ["더하기"]}, False),
    ({"id": "sign", "must": ["더하기"]}, False),
    ({"id": "sign", "input": "$x+1$"}, False),
    ({"id": "sign", "input": "$x+1$", "must": [], "mustnot": []}, False),
    ("sign: $x+1$ must say 더하기", False),
], ids=["what the speech must say", "what it must not say", "no id", "no input", "nothing to check",
        "empty lists to check", "a sentence in place of the case"])
def test_a_suggested_case_is_kept_only_with_an_id_an_input_and_something_to_check(
        findings_kept, suggested_case, kept):
    finding = {"explanation": "wrong sign", "suggested_case": suggested_case}
    assert (findings_kept(finding)[0]["suggested_case"] is not None) is kept


def test_the_judge_is_given_a_page_as_patched_when_its_dots_were_restored_and_as_the_ocr_read_it_otherwise(
        inbox_eval, monkeypatch, tmp_path):
    given = {}

    def judge_page(cfg, source, speech, tag):
        given[tag] = source
        return [], ""
    write_files(tmp_path, {"inbox/sheet.png": "a sheet", "runs/sheet/ocr.done": "",
                           "runs/sheet/sheet_0.md": "순환소수 0.16 = 1/6", "runs/sheet/sheet_1.md": "0.25 = 1/4"})
    monkeypatch.setattr(inbox_eval.dot_check, "chat_json", lambda *asked, **options: (
        {"numbers": [{"number": "0.16", "period": "6", "evidence": "0.16 = 1/6"}]}, ""))
    monkeypatch.setattr(inbox_eval, "judge_page", judge_page)
    inbox_eval.process_inbox({"model": "a stand-in"}, False)
    assert given == {"sheet_0": f"순환소수 0.16{DOT} = 1/6", "sheet_1": "0.25 = 1/4"}


def test_a_known_struggle_counts_in_no_score_of_the_dot_eval(monkeypatch, tmp_path, capsys):
    write_files(tmp_path, {"cases.json": json.dumps([
        {"id": "restored", "input": "0.24", "expect": [{"number": "0.24", "period": "24"}]},
        {"id": "known, still wrong", "input": "0.16", "expect": [{"number": "0.16", "period": "6"}],
         "known": "why"},
        {"id": "known, now right", "input": "0.45", "expect": [{"number": "0.45", "period": "45"}],
         "known": "why"}])})
    restored = {"0.24": f"0.2{DOT}4{DOT}", "0.16": f"0.1{DOT}6{DOT}", "0.45": f"0.4{DOT}5{DOT}"}
    monkeypatch.setattr(dot_eval.dot_check, "needs_check", lambda text: True)
    monkeypatch.setattr(dot_eval.dot_check, "restore", lambda cfg, text, tag: (restored[text], [], ""))
    assert dot_eval.run_cases(None, tmp_path / "cases.json") == 0
    scores = re.search(r"(\d+) pass.*?(\d+) unexpected.*?precision (\d+/\d+).*?recall (\d+/\d+)",
                       capsys.readouterr().out.splitlines()[-1])
    assert scores.groups() == ("1", "0", "1/1", "1/1")


@pytest.mark.parametrize("written, number_and_period", [
    (f"0.2{DOT}4{DOT}", ("0.24", "24")),
    (r"0.\dot{2}\dot{4}", ("0.24", "24")),
    (f"0.16{DOT}", ("0.16", "6")),
    (f"0.12{DOT}3{DOT}", ("0.123", "23")),
    (f"0.1{DOT}23{DOT}", ("0.123", "123")),
    (f"0.12{DOT}3", ("0.123", "2")),
], ids=["both digits dotted", "written with dot commands", "the last digit dotted", "the last two dotted",
        "the first and the last dotted", "only the middle digit dotted"])
def test_a_dotted_number_has_one_period_however_its_dots_are_written(written, number_and_period):
    assert (dot_eval.dotted_numbers(written) == {number_and_period}
            == dot_eval.dotted_numbers(normalize.normalize_math(written)))


def test_findings_someone_has_written_are_not_replaced_by_the_empty_form(monkeypatch, tmp_path):
    write_files(tmp_path, {"findings.md": "what I heard"})
    monkeypatch.setattr(dot_reading_probe, "FINDINGS", tmp_path / "findings.md")
    dot_reading_probe.scaffold_findings()
    assert (tmp_path / "findings.md").read_text(encoding="utf-8") == "what I heard"


def test_only_a_line_that_begins_with_a_question_number_starts_a_new_question():
    page = ("머리말\n1. 첫 문제\n(1) 소문항\n1) 다른 소문항\n[2] 둘째 문제\n3.5는 소수\n  10. 들여 쓴 열째\n100. 백째\n"
            "[100] 대괄호 백째")
    assert question_audio.split_questions(page, "4") == [
        ("p4_q1", "1. 첫 문제\n(1) 소문항\n1) 다른 소문항"), ("p4_q2", "[2] 둘째 문제\n3.5는 소수"),
        ("p4_q10", "  10. 들여 쓴 열째\n100. 백째\n[100] 대괄호 백째")]


@pytest.mark.parametrize("before, chunks", [
    ("가" * 39, ["p1_q1"]),
    ("가" * 40, ["p1_intro", "p1_q1"]),
    ("a1" * 20, ["p1_intro", "p1_q1"]),
    ("=" * 500, ["p1_q1"]),
], ids=["39 letters", "40 letters", "40 Latin letters and digits", "500 rule marks"])
def test_text_before_the_first_question_is_spoken_only_from_forty_letters_on(before, chunks):
    assert [label for label, _ in question_audio.split_questions(before + "\n1. 문제", "1")] == chunks


def test_question_audio_takes_each_ocr_page_once_and_its_dots_file_in_its_place(cached_ocr):
    write_files(cached_ocr, {
        "output/q.md": "0.24", "output/q.dots.md": f"0.2{DOT}4{DOT}", "output/q.norm.md": "$0.24$",
        "output/page.md": "$y$", "runs/a/a_1.md": "1. 0.16", "runs/a/a_1.dots.md": f"1. 0.16{DOT}",
        "runs/a/a_1.norm.md": "1. 0.16"})
    assert sorted(question_audio.collect()) == [("a", "p1_q1", f"1. 0.16{DOT}"), ("q", "q1", f"0.2{DOT}4{DOT}")]


def test_a_question_number_that_comes_again_in_one_document_gets_a_wav_of_its_own(cached_ocr):
    write_files(cached_ocr, {"runs/a/a_1.md": "3. 처음\n3. 다시\n3. 또 다시", "runs/b/b_1.md": "3. 다른 문서"})
    assert [(document, label) for document, label, _ in question_audio.collect()] == [
        ("a", "p1_q3"), ("a", "p1_q3_2"), ("a", "p1_q3_3"), ("b", "p1_q3")]


def test_a_rerun_of_question_audio_pays_only_for_a_wav_that_is_missing_or_has_no_audio(
        monkeypatch, tmp_path, azure):
    (tmp_path / "wavs" / "sheet").mkdir(parents=True)
    (tmp_path / "wavs" / "sheet" / "q1.wav").write_bytes(b"\0" * 45)
    (tmp_path / "wavs" / "sheet" / "q2.wav").write_bytes(b"\0" * 44)
    monkeypatch.setattr(question_audio, "collect",
                        lambda: [("sheet", f"q{n}", f"{n}. $x+{n}$ 의 값") for n in (1, 2, 3)])
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    run_cli(monkeypatch, question_audio, "--out", tmp_path / "wavs")
    assert sorted(request["wav"] for request in azure.sent) == ["q2.wav", "q3.wav"]
