import ast
import importlib.util
import json
import os
import subprocess
import sys
import weakref
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pipeline import azure_tts, dot_check, llm, meter, normalize, run, tts_full
from test_pipeline_tools import CFG, _Reply, _model_says, _post_returning, _run

REPO = Path(__file__).resolve().parent.parent
DOT = "\N{COMBINING DOT ABOVE}"
TOKEN_COUNTS = ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens")
CLEAN_UP_FLAGS = ("use_doc_orientation_classify", "use_doc_unwarping")
COMPLETED, CANCELED = "SynthesizingAudioCompleted", "Canceled"
BYTES_OF_SOUND = 4846
A_FEW_SECONDS = 3
VOICE = SimpleNamespace(speech_synthesis_voice_name="ko-KR-SunHiNeural")


@pytest.fixture(autouse=True)
def the_environment_is_put_back_and_nothing_is_metered():
    with patch.dict(os.environ):
        for name in [name for name in os.environ if name.startswith("MATHTTS_METER")]:
            del os.environ[name]
        yield


@pytest.fixture
def records(monkeypatch, tmp_path):
    file = tmp_path / "metering" / "records.jsonl"
    monkeypatch.setenv("MATHTTS_METER", "1")
    monkeypatch.setenv("MATHTTS_METER_FILE", str(file))

    def written():
        if not file.exists():
            return []
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    return written


@pytest.fixture
def fresh_meter(records):
    return _loaded_afresh("meter")


def _loaded_afresh(name):
    file = Path(meter.__file__).with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"{name}_loaded_afresh", file)
    afresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(afresh)
    return afresh


def _child_python(code):
    return subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True)


class _Cancellation(BaseException):
    pass


RAISED_KINDS = [pytest.param(RuntimeError, id="an error"),
                pytest.param(_Cancellation, id="a cancellation that is no Exception")]


class _Answer:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.mark.parametrize("flag", [None, "", "0"])
def test_with_metering_off_nothing_is_written_tagged_or_started_and_the_metered_code_runs_as_before(
        monkeypatch, tmp_path, flag):
    file, started = tmp_path / "records.jsonl", []

    def process(*args, **options):
        started.append(args)
        return SimpleNamespace(stdout=[], terminate=lambda: None)
    monkeypatch.setenv("MATHTTS_METER_FILE", str(file))
    if flag is not None:
        monkeypatch.setenv("MATHTTS_METER", flag)
    monkeypatch.setattr("shutil.which", lambda program: f"/usr/bin/{program}")
    monkeypatch.setattr("subprocess.Popen", process)
    unmetered = _loaded_afresh("meter")

    @unmetered.staged
    def job():
        unmetered.stage("ocr", gpu=True, problem="p1")
        with unmetered.span("tts", provider="azure_tts") as fields:
            unmetered.tts_request(fields, "엑스 더하기 일", None)
            unmetered.llm_usage(fields, _Answer(200, {"usage": {"prompt_tokens": 3}}))
            unmetered.record("llm", ok=True)
        unmetered.set_tags(run="r1", route="local", problem="p1")
        return fields
    before = dict(os.environ)
    assert job() == {}
    assert dict(os.environ) == before
    assert not file.exists()
    assert started == []


def test_a_record_that_cannot_be_written_is_reported_once_and_never_stops_the_metered_code(
        monkeypatch, tmp_path, capsys):
    (tmp_path / "taken").write_text("a file where the folder should be", encoding="utf-8")
    monkeypatch.setenv("MATHTTS_METER", "1")
    monkeypatch.setenv("MATHTTS_METER_FILE", str(tmp_path / "taken" / "records.jsonl"))
    unwritable = _loaded_afresh("meter")
    unwritable.record("tts", ok=True)
    with unwritable.span("ocr") as fields:
        fields["chars_out"] = 12
    assert len(capsys.readouterr().err.splitlines()) == 1


def test_a_record_json_cannot_hold_is_reported_once_and_the_records_after_it_are_still_written(
        fresh_meter, records, capsys):
    seconds_by_page = {("sheet", 1): 0.2}
    fresh_meter.record("ocr", seconds_by_page=seconds_by_page)
    with fresh_meter.span("ocr") as fields:
        fields["seconds_by_page"] = seconds_by_page
    fresh_meter.record("tts", ok=True)
    assert len(capsys.readouterr().err.splitlines()) == 1
    assert [record["kind"] for record in records()] == ["tts"]


def test_the_meter_imports_nothing_but_the_standard_library():
    tree = ast.walk(ast.parse(Path(meter.__file__).read_text(encoding="utf-8")))
    imports = [node for node in tree if isinstance(node, (ast.Import, ast.ImportFrom))]
    named = {alias.name for node in imports if isinstance(node, ast.Import) for alias in node.names}
    named |= {"." * node.level + (node.module or "") for node in imports if isinstance(node, ast.ImportFrom)}
    assert {name.partition(".")[0] for name in named} - sys.stdlib_module_names == set()


def test_a_child_process_records_under_the_run_route_problem_and_stage_of_its_parent(fresh_meter, records):
    fresh_meter.set_tags(run="base1", route="local-default", problem="sheet_p01")
    fresh_meter.stage("tts")
    assert _child_python("from pipeline import meter; meter.record('tts', ok=True)").returncode == 0
    fresh_meter.stage(None)
    (child,) = [record for record in records() if record["pid"] != os.getpid()]
    assert (child["run"], child["route"], child["problem"], child["stage"]) == (
        "base1", "local-default", "sheet_p01", "tts")


def test_a_run_the_meter_named_itself_is_the_run_its_child_processes_record_under(fresh_meter, records):
    fresh_meter.record("job")
    assert _child_python("from pipeline import meter; meter.record('tts', ok=True)").returncode == 0
    mine, child = records()
    assert mine["pid"] == os.getpid() != child["pid"]
    assert mine["run"] and child["run"] == mine["run"]


def test_a_metered_block_is_ok_unless_it_was_opened_as_failed_or_says_so_itself(fresh_meter, records):
    with fresh_meter.span("ocr"):
        pass
    with fresh_meter.span("llm", ok=False):
        pass
    with fresh_meter.span("llm", ok=False) as fields:
        fields["ok"] = True
    with fresh_meter.span("tts") as fields:
        fields["ok"] = False
    assert [(record["kind"], record["ok"]) for record in records()] == [
        ("ocr", True), ("llm", False), ("llm", True), ("tts", False)]


@pytest.mark.parametrize("kind", RAISED_KINDS)
def test_a_metered_block_that_raises_is_recorded_as_failed_and_its_error_reaches_the_caller_unchanged(
        fresh_meter, records, kind):
    error = kind("no connection to the remote host")
    with pytest.raises(kind) as raised:
        with fresh_meter.span("tts"):
            raise error
    (record,) = records()
    assert raised.value is error
    assert record["ok"] is False and "no connection to the remote host" in record["error"]


def test_a_record_carries_the_stage_it_was_made_in_and_a_stage_block_gives_way_to_the_stage_before_it(
        fresh_meter, records):
    fresh_meter.stage("speech")
    fresh_meter.record("subprocess")
    with fresh_meter.span("stage", "tts_formal"):
        fresh_meter.record("tts")
    fresh_meter.record("subprocess")
    with fresh_meter.span("compute", "ocr_model_load"):
        pass
    fresh_meter.record("subprocess")
    fresh_meter.stage(None)
    fresh_meter.record("job")
    assert [(record["kind"], record["stage"]) for record in records()] == [
        ("subprocess", "speech"), ("tts", "tts_formal"), ("stage", "tts_formal"), ("subprocess", "speech"),
        ("compute", "ocr_model_load"), ("subprocess", "speech"), ("stage", "speech"), ("job", None)]


def test_every_try_of_an_llm_call_is_a_record_of_its_own_and_only_the_answered_one_is_ok(monkeypatch, records):
    _post_returning(monkeypatch, [_Reply(500), _Reply(200, "not json"), _Reply(200)])
    assert llm.chat_json(CFG, "s", "u", "page 3") == ({"ok": 1}, "")
    assert [(record["kind"], record["item"], record["ok"]) for record in records()] == [
        ("llm", "page 3", False), ("llm", "page 3", False), ("llm", "page 3", True)]


def test_llm_waits_a_few_seconds_before_every_new_try_and_not_before_the_first(monkeypatch):
    waits = []
    _post_returning(monkeypatch, [_Reply(500), _Reply(503), _Reply(200)])
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    assert llm.chat_json(CFG, "s", "u", "page 3") == ({"ok": 1}, "")
    assert len(waits) == 2 and min(waits) >= A_FEW_SECONDS


def test_opening_a_stage_closes_the_one_before_it_as_one_record(fresh_meter, records):
    for name in ("ocr", "normalize", None):
        fresh_meter.stage(name)
    assert [(record["kind"], record["stage"], record["ok"]) for record in records()] == [
        ("stage", "ocr", True), ("stage", "normalize", True)]


def test_a_staged_function_closes_its_last_stage_when_it_returns_and_later_records_carry_no_stage(
        fresh_meter, records):
    @fresh_meter.staged
    def job():
        fresh_meter.stage("tts")
        return "done"
    assert job() == "done"
    fresh_meter.record("job")
    assert [(record["kind"], record["stage"], record.get("ok")) for record in records()] == [
        ("stage", "tts", True), ("job", None, None)]


@pytest.mark.parametrize("kind", RAISED_KINDS)
def test_a_staged_function_that_raises_leaves_its_open_stage_recorded_as_failed(fresh_meter, records, kind):
    error = kind("speak.js timed out")

    @fresh_meter.staged
    def job():
        fresh_meter.stage("speech")
        raise error
    with pytest.raises(kind) as raised:
        job()
    (record,) = records()
    assert raised.value is error
    assert (record["kind"], record["stage"], record["ok"]) == ("stage", "speech", False)
    assert "speak.js timed out" in record["error"]


def test_a_process_that_exits_with_a_stage_open_records_it_as_failed(records):
    exited = _child_python("from pipeline import meter; meter.stage('speech'); raise SystemExit(3)")
    assert exited.returncode == 3
    assert [(record["kind"], record["stage"], record["ok"]) for record in records()] == [("stage", "speech", False)]


def test_token_counts_are_the_ones_the_response_reports(records):
    fields = {}
    meter.llm_usage(fields, _Answer(200, {"model": "gpt-4o-2024-08-06", "usage": {
        "prompt_tokens": 1200, "completion_tokens": 85, "total_tokens": 1285,
        "prompt_tokens_details": {"cached_tokens": 1024},
        "completion_tokens_details": {"reasoning_tokens": 16}}}))
    assert [fields[count] for count in TOKEN_COUNTS] == [1200, 85, 1024, 16]


@pytest.mark.parametrize("body", [
    pytest.param({"error": {"message": "The server had an error"}}, id="an error body"),
    pytest.param({"model": "gpt-4o", "usage": None}, id="an empty usage"),
    pytest.param(["not", "an", "object"], id="a list"),
    pytest.param(ValueError("not JSON"), id="not JSON"),
])
def test_a_response_that_reports_no_usage_leaves_the_token_counts_absent(records, body):
    fields = {}
    meter.llm_usage(fields, _Answer(500, body))
    assert set(fields) & set(TOKEN_COUNTS) == set()


def _env_file(monkeypatch, tmp_path, *lines):
    monkeypatch.setattr(azure_tts, "__file__", str(tmp_path / "pipeline" / "azure_tts.py"))
    if lines:
        (tmp_path / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_the_env_file_fills_in_what_the_environment_lacks_and_never_replaces_what_it_has(monkeypatch, tmp_path):
    _env_file(monkeypatch, tmp_path,
              'AZURE_SPEECH_KEY="the key in the file"',
              "",
              'AZURE_SPEECH_ENDPOINT="https://mathtts.cognitiveservices.azure.com/"',
              "AZURE_SPEECH_REGION=koreacentral",
              "OPENAI_API_KEY = 'the other key in the file'",
              '# OPENAI_MODEL="gpt-4o"',
              "a line that sets nothing")
    for name in ("AZURE_SPEECH_ENDPOINT", "OPENAI_API_KEY", "OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "the key in the environment")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "")
    before = dict(os.environ)
    azure_tts.load_dotenv()
    assert dict(os.environ) == {**before,
                                "AZURE_SPEECH_ENDPOINT": "https://mathtts.cognitiveservices.azure.com/",
                                "OPENAI_API_KEY": "the other key in the file"}


def _azure_sdk_stand_in(monkeypatch, speak=None):
    configured = []

    class SpeechConfig:
        def __init__(self, subscription=None, region=None, endpoint=None):
            configured.append({"subscription": subscription, "region": region, "endpoint": endpoint})

        def set_speech_synthesis_output_format(self, output_format):
            self.output_format = output_format

    class SpeechSynthesizer:
        def __init__(self, speech_config, audio_config):
            self.path = Path(audio_config.filename)

        def speak_text_async(self, text):
            return SimpleNamespace(get=lambda: speak(self.path, text))

        speak_ssml_async = speak_text_async

    sdk = SimpleNamespace(
        SpeechConfig=SpeechConfig, SpeechSynthesizer=SpeechSynthesizer,
        SpeechSynthesisOutputFormat=SimpleNamespace(Riff24Khz16BitMonoPcm="riff-24khz-16bit-mono-pcm"),
        ResultReason=SimpleNamespace(SynthesizingAudioCompleted=COMPLETED, Canceled=CANCELED),
        audio=SimpleNamespace(AudioOutputConfig=lambda filename: SimpleNamespace(filename=filename)))
    azure = SimpleNamespace(cognitiveservices=SimpleNamespace(speech=sdk))
    for name, module in (("azure", azure), ("azure.cognitiveservices", azure.cognitiveservices),
                         ("azure.cognitiveservices.speech", sdk)):
        monkeypatch.setitem(sys.modules, name, module)
    return configured


def _azure_completes(path, size):
    if size is not None:
        path.write_bytes(b"\0" * size)
    return SimpleNamespace(reason=COMPLETED, audio_duration=timedelta(seconds=1.5))


def _azure_cancels():
    return SimpleNamespace(reason=CANCELED, cancellation_details=SimpleNamespace(
        reason="CancellationReason.Error", error_details="Codec decoding is not started within 2s"))


def _the_sdk_raises():
    raise RuntimeError("Codec decoding is not started within 2s")


@pytest.mark.parametrize("pasted", [
    "https://mathtts.cognitiveservices.azure.com",
    "https://mathtts.cognitiveservices.azure.com/",
    "https://mathtts.cognitiveservices.azure.com/sts/v1.0/issuetoken",
    "https://mathtts.cognitiveservices.azure.com/tts/cognitiveservices/v1?language=ko-KR",
])
def test_an_endpoint_pasted_with_a_slash_or_a_path_reaches_azure_as_scheme_and_host_only(
        monkeypatch, tmp_path, pasted):
    configured = _azure_sdk_stand_in(monkeypatch)
    _env_file(monkeypatch, tmp_path)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_ENDPOINT", pasted)
    azure_tts.make_config("ko-KR-SunHiNeural")
    assert [given["endpoint"] for given in configured] == ["https://mathtts.cognitiveservices.azure.com"]


@pytest.mark.parametrize("size, ok", [
    pytest.param(None, False, id="no file"),
    pytest.param(0, False, id="an empty file"),
    pytest.param(44, False, id="a bare 44-byte wav header"),
    pytest.param(45, True, id="one byte after the wav header"),
    pytest.param(BYTES_OF_SOUND, True, id="a file with sound"),
])
def test_audio_azure_calls_completed_is_a_success_only_when_the_file_holds_sound(monkeypatch, tmp_path, size, ok):
    _azure_sdk_stand_in(monkeypatch, lambda path, text: _azure_completes(path, size))
    assert azure_tts.synth(VOICE, tmp_path / "q.wav", text="엑스 더하기 일")[0] is ok


@pytest.mark.parametrize("azure", [
    pytest.param(lambda path, text: _azure_cancels(), id="canceled"),
    pytest.param(lambda path, text: _azure_completes(path, 0), id="completed without sound"),
])
def test_a_call_azure_fails_is_still_a_record_and_is_not_ok(monkeypatch, tmp_path, records, azure):
    _azure_sdk_stand_in(monkeypatch, azure)
    assert azure_tts.synth(VOICE, tmp_path / "q.wav", text="엑스 더하기 일")[0] is False
    assert [(record["kind"], record["item"], record["ok"]) for record in records()] == [("tts", "q.wav", False)]


@pytest.mark.parametrize("sent, billable", [
    pytest.param({"text": "엑스 더하기 일"}, 8, id="hangul and spaces count once each"),
    pytest.param({"text": "3 더하기\t4\n"}, 8, id="tabs and line ends count"),
    pytest.param({"text": "方程式 x"}, 8, id="a han ideograph counts twice"),
    pytest.param({"ssml": '<speak version="1.0" xml:lang="ko-KR"><voice name="ko-KR-SunHiNeural">'
                          '엑스<break time="200ms"/> 일</voice></speak>'}, 25,
                 id="every tag counts but speak and voice"),
])
def test_the_characters_azure_bills_for_a_call_are_counted_by_its_published_rule(
        monkeypatch, tmp_path, records, sent, billable):
    _azure_sdk_stand_in(monkeypatch, lambda path, text: _azure_completes(path, BYTES_OF_SOUND))
    azure_tts.synth(VOICE, tmp_path / "q.wav", **sent)
    assert [record["billable_chars"] for record in records()] == [billable]


def _ocr_with_a_stand_in_model(monkeypatch):
    built, asked, models = [], [], []

    class PageRead:
        markdown = {"markdown_texts": "문제 $x+1$"}

        def save_to_markdown(self, save_path):
            self.save_path = str(Path(save_path) / "q.md")
            Path(self.save_path).write_text(self.markdown["markdown_texts"], encoding="utf-8")

        def save_to_json(self, save_path):
            pass

    class PaddleOCRVL:
        def __init__(self, *args, **options):
            self.a_part_that_refers_back_to_the_model = self
            built.append(options)
            models.append(weakref.ref(self))

        def predict(self, *args, **options):
            asked.append(options)
            return [PageRead()]
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCRVL=PaddleOCRVL))
    return SimpleNamespace(ocr=_loaded_afresh("ocr_vl"), built=built, asked=asked, models=models)


def _clean_up(calls):
    return [tuple(options[flag] for flag in CLEAN_UP_FLAGS) for options in calls]


def test_the_ocr_model_is_loaded_when_the_first_page_is_read_and_again_only_for_the_first_photo(
        monkeypatch, tmp_path):
    stand_in = _ocr_with_a_stand_in_model(monkeypatch)
    assert stand_in.built == []
    for photo in (False, False, True, True, False):
        stand_in.ocr.run_image(tmp_path / "q.png", tmp_path / "out", "cpu", photo=photo)
    assert _clean_up(stand_in.built) == [(False, False), (True, True)]


def test_every_page_tells_the_ocr_model_whether_to_run_the_photo_clean_up(monkeypatch, tmp_path):
    stand_in = _ocr_with_a_stand_in_model(monkeypatch)
    for photo in (False, True, False):
        stand_in.ocr.run_image(tmp_path / "q.png", tmp_path / "out", "cpu", photo=photo)
    assert _clean_up(stand_in.asked) == [(False, False), (True, True), (False, False)]


def _ocr_output(tmp_path, pages):
    out = tmp_path / "output"
    out.mkdir()
    for name, text in pages.items():
        (out / name).write_text(text, encoding="utf-8")
    return out


def _node_commands(started):
    return [command for command in started if command[0] == "node"]


def test_run_reuses_each_page_once_however_many_patched_or_normalized_copies_lie_beside_it(monkeypatch, tmp_path):
    out = _ocr_output(tmp_path, {"q.md": "x=1", "q.dots.md": "x=1", "q.norm.md": "$x=1$"})
    started = _run(monkeypatch, tmp_path, "--skip-ocr", "--dir", str(tmp_path))
    (azure,) = [command for command in started if "--only" in command]
    assert sorted(file.name for file in out.iterdir()) == ["q.dots.md", "q.md", "q.norm.md"]
    assert {Path(argument).name for command in _node_commands(started) for argument in command
            if argument.endswith(".norm.md")} == {"q.norm.md"}
    assert azure[azure.index("--only") + 1:] == ["q"]


def _run_with_dots(monkeypatch, tmp_path, replies):
    _env_file(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    asked = _post_returning(monkeypatch, replies)
    started = _run(monkeypatch, tmp_path, "--skip-ocr", "--dots", "--skip-tts", "--dir", str(tmp_path))
    return asked, started


def test_run_with_dots_asks_no_model_about_a_page_without_a_sign_of_repetition_and_drops_its_earlier_patch(
        monkeypatch, tmp_path):
    page = "0.24 를 분수로 나타내시오."
    out = _ocr_output(tmp_path, {"q.md": page, "q.dots.md": f"0.2{DOT}4{DOT} 를 분수로 나타내시오."})
    asked, _ = _run_with_dots(monkeypatch, tmp_path, [_Reply(200)])
    assert asked == []
    assert not (out / "q.dots.md").exists()
    assert (out / "q.norm.md").read_text(encoding="utf-8") == normalize.normalize_math(page)


def test_run_with_dots_goes_on_with_the_ocr_text_of_a_page_whose_restore_failed(monkeypatch, tmp_path):
    page = "0.2424... 를 0.24 로 나타낸다."
    out = _ocr_output(tmp_path, {"q.md": page, "q.dots.md": f"0.2424... 를 0.2{DOT}4{DOT} 로 나타낸다."})
    asked, started = _run_with_dots(monkeypatch, tmp_path, [_Reply(401)])
    assert len(asked) == 1
    assert not (out / "q.dots.md").exists()
    assert (out / "q.norm.md").read_text(encoding="utf-8") == normalize.normalize_math(page)
    assert _node_commands(started) != []


@pytest.mark.parametrize("left_by_node, flags", [
    pytest.param([], [], id="nothing"),
    pytest.param(["q.stitched.txt"], [], id="only the text"),
    pytest.param(["q.stitched.txt"], ["--lenient"], id="only the text, lenient"),
])
def test_run_stops_before_azure_when_node_wrote_no_new_speech_for_a_page_and_an_earlier_runs_files_are_gone(
        monkeypatch, tmp_path, left_by_node, flags):
    _ocr_output(tmp_path, {"q.md": "x=1"})
    stitched, started = tmp_path / "stitched", []
    stitched.mkdir()
    for ext in ("txt", "ssml"):
        (stitched / f"q.stitched.{ext}").write_text("an earlier run", encoding="utf-8")

    def run_stage(tag, cmd, cwd=None):
        started.append([str(c) for c in cmd])
        for name in left_by_node:
            (stitched / name).write_text("this run", encoding="utf-8")
    monkeypatch.setattr(run, "run_stage", run_stage)
    monkeypatch.setattr(sys, "argv", ["run.py", "--output", str(tmp_path / "output"), "--stitched", str(stitched),
                                      "--audio", str(tmp_path / "audio"), "--skip-ocr", "--dir", str(tmp_path),
                                      *flags])
    with pytest.raises(SystemExit) as stopped:
        run.main()
    assert "q.stitched.ssml" in str(stopped.value)
    assert {command[0] for command in started} == {"node"}
    assert {file.name: file.read_text(encoding="utf-8") for file in stitched.iterdir()} == dict.fromkeys(
        left_by_node, "this run")


@pytest.mark.parametrize("flags, strict", [([], True), (["--lenient"], False)])
def test_run_starts_speak_js_strict_unless_lenient_is_asked_for(monkeypatch, tmp_path, flags, strict):
    _ocr_output(tmp_path, {"q.md": "x=1"})
    started = _run(monkeypatch, tmp_path, "--skip-ocr", "--skip-tts", "--dir", str(tmp_path), *flags)
    assert {"--strict" in command for command in _node_commands(started)} == {strict}


def test_run_finds_speak_js_beside_itself_whatever_the_working_directory(monkeypatch, tmp_path):
    _ocr_output(tmp_path, {"q.md": "x=1"})
    monkeypatch.chdir(tmp_path)
    started = _run(monkeypatch, tmp_path, "--skip-ocr", "--skip-tts", "--dir", str(tmp_path))
    scripts = {Path(command[1]) for command in _node_commands(started)}
    assert scripts == {Path(run.__file__).resolve().parent / "speech" / "speak.js"}
    assert all(script.is_absolute() and script.is_file() for script in scripts)


def test_run_no_longer_holds_the_ocr_model_when_it_starts_node(monkeypatch, tmp_path):
    stand_in = _ocr_with_a_stand_in_model(monkeypatch)
    monkeypatch.setitem(sys.modules, "pipeline.ocr_vl", stand_in.ocr)
    monkeypatch.setattr("pipeline.ocr_vl", stand_in.ocr, raising=False)
    (tmp_path / "q.png").write_bytes(b"")
    held_when_node_started = []

    def run_stage(tag, cmd, cwd=None):
        held_when_node_started.append([model() is not None for model in stand_in.models])
        raise SystemExit(f"stopped as {cmd[0]} was about to start")
    monkeypatch.setattr(run, "run_stage", run_stage)
    monkeypatch.setattr(sys, "argv", ["run.py", "--dir", str(tmp_path), "--device", "cpu",
                                      "--output", str(tmp_path / "output"), "--stitched", str(tmp_path / "stitched"),
                                      "--audio", str(tmp_path / "audio")])
    with pytest.raises(SystemExit, match="stopped as node was about to start"):
        run.main()
    assert stand_in.models != []
    assert held_when_node_started == [[False] * len(stand_in.models)]


def _speak_stitched_pages(monkeypatch, tmp_path, pages, azure):
    stitched, tries = tmp_path / "stitched", []
    stitched.mkdir()
    for name, text in pages.items():
        (stitched / f"{name}.stitched.txt").write_text(text, encoding="utf-8")

    def speak(path, text):
        tries.append(text)
        return azure(path, text, tries.count(text))
    _azure_sdk_stand_in(monkeypatch, speak)
    _env_file(monkeypatch, tmp_path)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "koreacentral")
    monkeypatch.setattr(sys, "argv", ["tts_full.py", "--stitched", str(stitched), "--out", str(tmp_path / "audio")])
    return tries


def _audio_files(tmp_path):
    return sorted((file.name, file.stat().st_size) for file in (tmp_path / "audio").iterdir())


@pytest.mark.parametrize("fails", [_azure_cancels, _the_sdk_raises])
def test_a_page_azure_fails_once_is_spoken_at_the_second_try(monkeypatch, tmp_path, fails):
    tries = _speak_stitched_pages(
        monkeypatch, tmp_path, {"a": "가"},
        lambda path, text, nth: fails() if nth == 1 else _azure_completes(path, BYTES_OF_SOUND))
    tts_full.main()
    assert tries == ["가", "가"]
    assert _audio_files(tmp_path) == [("a-full-plain.wav", BYTES_OF_SOUND)]


@pytest.mark.parametrize("fails", [_azure_cancels, _the_sdk_raises])
def test_a_page_that_fails_twice_does_not_stop_the_pages_after_it_and_the_run_exits_1(monkeypatch, tmp_path, fails):
    tries = _speak_stitched_pages(
        monkeypatch, tmp_path, {"a": "가", "b": "나"},
        lambda path, text, nth: fails() if text == "가" else _azure_completes(path, BYTES_OF_SOUND))
    with pytest.raises(SystemExit) as stopped:
        tts_full.main()
    assert stopped.value.code == 1
    assert tries == ["가", "가", "나"]
    assert _audio_files(tmp_path) == [("b-full-plain.wav", BYTES_OF_SOUND)]


@pytest.mark.parametrize("page, sent", [
    pytest.param("0.24 를 계산하시오.", False, id="a decimal and no sign of repetition"),
    pytest.param("순환소수 12개 중 3개를 고르시오.", False, id="the word and whole numbers only"),
    pytest.param("1, 2, 3... 의 평균은 2.5 이다.", False, id="an ellipsis after a whole number"),
    pytest.param(f"x{DOT} 의 값은 0.5 이다.", False, id="a dot above a letter"),
    pytest.param("0.2424... = 0.24", True, id="three full stops after a decimal"),
    pytest.param("0.2424… 를 간단히", True, id="an ellipsis character after a decimal"),
    pytest.param("0.2424⋯ 를 간단히", True, id="a midline ellipsis after a decimal"),
    pytest.param(r"$0.2424\cdots$ 를 간단히", True, id="cdots after a decimal"),
    pytest.param(r"$0.2424 \cdots$ 를 간단히", True, id="cdots one space after a decimal"),
    pytest.param(f"0.2{DOT}4 를 분수로", True, id="a digit that kept its dot"),
    pytest.param("순환소수 0.24 를 분수로", True, id="the word and a decimal"),
])
def test_a_page_goes_to_the_model_only_with_a_decimal_and_a_sign_of_repetition(page, sent):
    assert dot_check.needs_check(page) is sent


@pytest.mark.parametrize("page, correction", [
    pytest.param("0.245 의 순환마디를 구하시오. 0.2454545...",
                 {"number": "0.245", "period": "24", "evidence": "0.2454545..."},
                 id="the block is not the last digits of the number"),
    pytest.param("순환소수 0.24 를 분수로 나타내시오.",
                 {"number": "0.24", "period": "24", "evidence": "0.242424..."},
                 id="the quote is not on the page"),
    pytest.param("순환소수 0.24 를 분수로 나타내시오.",
                 {"number": "0.24", "period": "24", "evidence": "순환소수 0.242424..."},
                 id="only the start of the quote is on the page"),
    pytest.param("순환소수 0.24 를 분수로 나타내시오.",
                 {"number": "0.24", "period": "24", "evidence": ""},
                 id="the quote is empty"),
    pytest.param("순환소수 0.24 를 분수로 나타내시오.",
                 {"number": "0.24", "period": "24"},
                 id="there is no quote"),
])
def test_a_correction_the_page_does_not_bear_out_is_noted_and_changes_nothing(monkeypatch, page, correction):
    _model_says(monkeypatch, [correction])
    patched, notes, err = dot_check.restore({}, page, "page")
    assert (patched, err) == (page, "")
    assert len(notes) == 1 and correction["number"] in notes[0]


@pytest.mark.parametrize("quoted", [
    pytest.param(r"$x$ 는 $0.242424\\cdots$", id="backslashes doubled"),
    pytest.param(r"x 는 0.242424 \cdots", id="spaces added and dollars dropped"),
    pytest.param(r"\(x\) 는 \(0.242424\cdots\)", id="other formula delimiters"),
])
def test_a_quote_that_differs_from_the_page_only_in_spaces_dollars_and_backslashes_still_proves_its_number(
        monkeypatch, quoted):
    page = r"$x$ 는 $0.242424\cdots$ 이므로 0.24 는 순환소수이다."
    _model_says(monkeypatch, [{"number": "0.24", "period": "24", "evidence": quoted}])
    assert dot_check.restore({}, page, "page")[0] == page.replace("0.24 는", f"0.2{DOT}4{DOT} 는")


def test_only_the_number_standing_alone_gets_its_dots(monkeypatch):
    page = (f"x=0.242424... 이므로 0.24 는 순환소수이다. "
            f"10.24, 3.0.24, (0,24), 0.245, 0.24{DOT}, 0.2{DOT}4{DOT} 는 그대로 둔다.")
    _model_says(monkeypatch, [{"number": "0.24", "period": "24", "evidence": "x=0.242424..."}])
    assert dot_check.restore({}, page, "page")[0] == page.replace("0.24 는", f"0.2{DOT}4{DOT} 는")


@pytest.mark.parametrize("number, block, dotted", [
    ("0.245", "45", f"0.24{DOT}5{DOT}"),
    ("0.123", "123", f"0.1{DOT}23{DOT}"),
    ("3.14159", "4159", f"3.14{DOT}159{DOT}"),
    ("0.16", "6", f"0.16{DOT}"),
])
def test_dots_go_on_the_first_and_the_last_digit_of_the_repeating_block_and_nowhere_else(
        monkeypatch, number, block, dotted):
    page = f"{number} 의 순환마디는 {block} 이다."
    _model_says(monkeypatch, [{"number": number, "period": block, "evidence": page}])
    assert dot_check.restore({}, page, "page")[0] == f"{dotted} 의 순환마디는 {block} 이다."


def test_a_correction_whose_quote_holds_a_number_dotted_just_before_it_is_still_applied(monkeypatch):
    page = "0.3 과 0.16 은 각각 0.333... 과 0.1666... 이다."
    _model_says(monkeypatch, [
        {"number": "0.3", "period": "3", "evidence": "0.333..."},
        {"number": "0.16", "period": "6", "evidence": "0.3 과 0.16 은 각각 0.333... 과 0.1666..."}])
    assert dot_check.restore({}, page, "page")[0] == f"0.3{DOT} 과 0.16{DOT} 은 각각 0.333... 과 0.1666... 이다."
