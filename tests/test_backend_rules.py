import argparse
import io
import itertools
import json
import os
import subprocess
import sys
import time
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend import job, limits, ocr_proc, problems, progress
from backend.ocr_proc import OcrProcess, OcrTimeout
from pipeline import azure_tts, ocr_vl
from pipeline import run as command_line_pipeline
from test_backend import _FakeDict, _an_ocr_server_stand_in, _fake_speak, _job, _png, api
from test_ocr_proc import _group_gone
from test_problems import _fake_page, _two_readings, block, page

REPO = Path(__file__).resolve().parent.parent
FIVE_MEGABYTES = 5 * 1024 * 1024
CHILD_GIVES_UP_AFTER_S = 10


@pytest.fixture(autouse=True)
def nothing_is_metered_and_no_azure_account_is_set(monkeypatch):
    for name in [name for name in os.environ if name.startswith(("MATHTTS_METER", "AZURE_SPEECH_"))]:
        monkeypatch.delenv(name)


def _default_voice_of_the_command_line_pipeline(monkeypatch):
    defaults = {}

    def parse_args(parser, *args, **options):
        defaults["voice"] = parser.get_default("voice")
        raise SystemExit

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_args)
    with pytest.raises(SystemExit):
        command_line_pipeline.main()
    return defaults["voice"]


def test_a_job_is_read_in_the_default_voice_of_the_command_line_pipeline(monkeypatch):
    assert job.VOICE == _default_voice_of_the_command_line_pipeline(monkeypatch)


def test_the_ssml_made_for_azure_names_the_voice_of_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(job, "VOICE", "ko-KR-InJoonNeural")
    normalized = tmp_path / "q.norm.md"
    normalized.write_text("$x+1$ 의 값", encoding="utf-8")
    _, ssml, _, _ = job._speech(normalized, tmp_path / "stitched")
    assert '<voice name="ko-KR-InJoonNeural">' in ssml


def _codes_the_api_document_lists_under(heading):
    lines = (REPO / "docs" / "API.md").read_text(encoding="utf-8").splitlines()
    table = itertools.dropwhile(lambda line: not line.startswith(f"| `{heading}` |"), lines)
    rows = itertools.takewhile(lambda line: line.startswith("|"), table)
    return {row.split("`")[1] for row in itertools.islice(rows, 2, None)}


def test_every_error_code_a_failed_job_can_carry_is_explained_in_the_api_document():
    assert set(job.JOB_ERROR_MESSAGES) <= _codes_the_api_document_lists_under("error.code")


def test_every_audio_status_the_web_api_can_answer_is_explained_in_the_api_document():
    only_of_a_run_told_to_make_no_audio = {"not_requested"}
    documented = _codes_the_api_document_lists_under("audio.status")
    assert set(job.AUDIO_MESSAGES) - only_of_a_run_told_to_make_no_audio <= documented


@pytest.fixture
def azure_sdk_stand_in(monkeypatch):
    sdk = MagicMock()
    for name, module in (("azure", sdk), ("azure.cognitiveservices", sdk.cognitiveservices),
                         ("azure.cognitiveservices.speech", sdk.cognitiveservices.speech)):
        monkeypatch.setitem(sys.modules, name, module)
    return sdk.cognitiveservices.speech


def test_missing_azure_credentials_fail_the_audio_and_do_not_end_the_worker(tmp_path, monkeypatch, azure_sdk_stand_in):
    for name in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION", "AZURE_SPEECH_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(azure_tts, "load_dotenv", lambda: None)
    status, _ = job._synthesize("<speak/>", tmp_path / "audio.mp3")
    assert status == "failed"


@pytest.fixture
def azure(monkeypatch, azure_sdk_stand_in):
    calls_and_seconds_waited, config = [], MagicMock()

    def answers(*attempts):
        answers_left = iter(attempts)

        def synth(cfg, path, text=None, ssml=None):
            calls_and_seconds_waited.append("call")
            path.write_bytes(b"what azure sent before the call ended")
            answer = next(answers_left)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(azure_tts, "synth", synth)
    monkeypatch.setattr(azure_tts, "make_config", lambda voice: config)
    monkeypatch.setattr(job.time, "sleep", calls_and_seconds_waited.append)
    return SimpleNamespace(answers=answers, calls_and_seconds_waited=calls_and_seconds_waited, config=config,
                           sdk=azure_sdk_stand_in)


CONNECTION_FAILED = (False, "canceled: Error; Connection failed")
WAYS_AN_AZURE_CALL_FAILS = [
    pytest.param(CONNECTION_FAILED, "failed", id="azure reports an error"),
    pytest.param((False, "canceled: Error; WebSocket upgrade failed with status code (429)"), "quota_reached",
                 id="azure answers 429"),
    pytest.param(RuntimeError("Codec decoding is not started within 2s"), "failed", id="the call raises"),
]


@pytest.mark.parametrize("failure, status", WAYS_AN_AZURE_CALL_FAILS)
def test_a_failed_azure_call_is_made_once_more_two_seconds_later(tmp_path, azure, failure, status):
    azure.answers(failure, failure)
    assert job._synthesize("<speak/>", tmp_path / "audio.mp3")[0] == status
    assert azure.calls_and_seconds_waited == ["call", 2, "call"]


@pytest.mark.parametrize("failures_before_it", [0, 1])
def test_an_azure_call_that_succeeds_is_not_made_again_and_its_audio_is_kept(tmp_path, azure, failures_before_it):
    azure.answers(*[CONNECTION_FAILED] * failures_before_it, (True, "37 B"))
    audio = tmp_path / "audio.mp3"
    assert job._synthesize("<speak/>", audio)[0] == "ready"
    assert azure.calls_and_seconds_waited == ["call", 2] * failures_before_it + ["call"]
    assert audio.exists()


@pytest.mark.parametrize("failure, status", WAYS_AN_AZURE_CALL_FAILS)
def test_a_failed_synthesis_leaves_no_audio_file_in_the_job_folder(tmp_path, azure, failure, status):
    azure.answers(failure, failure)
    audio = tmp_path / "audio.mp3"
    assert job._synthesize("<speak/>", audio)[0] == status
    assert not audio.exists()


def test_azure_is_asked_for_mono_mp3_at_24_khz_and_48_kbit_a_second(tmp_path, azure):
    azure.answers((True, "37 B"))
    job._synthesize("<speak/>", tmp_path / "audio.mp3")
    azure.config.set_speech_synthesis_output_format.assert_called_once_with(
        azure.sdk.SpeechSynthesisOutputFormat.Audio24Khz48KBitRateMonoMp3)


@pytest.mark.parametrize("of_the_problems, of_the_page", [
    ("ready failed skipped", "failed"),
    ("failed quota_reached", "quota_reached"),
    ("skipped failed", "failed"),
    ("skipped ready quota_reached", "quota_reached"),
])
def test_a_page_missing_some_audio_reports_the_quota_before_a_failure_and_a_failure_before_a_skipped_problem(
        tmp_path, of_the_problems, of_the_page):
    audio_of_the_problems = [(status, "") for status in of_the_problems.split()]
    assert job._whole_page(audio_of_the_problems, tmp_path, tmp_path / job.AUDIO_NAME)[0] == of_the_page


def test_a_failed_ocr_call_is_reported_together_with_the_error_that_caused_it(tmp_path):
    cut_off = OcrTimeout("OCR call still running after 300s; OCR process killed")

    def ocr(image, out_dir, device, photo=False):
        raise cut_off
    with pytest.raises(job.JobError) as failure:
        job.run_job(tmp_path / "q.png", tmp_path / "work", "gpu", ocr=ocr)
    assert failure.value.code == "ocr_failed" and failure.value.__cause__ is cut_off


def _job_on_what_the_ocr_gives(tmp_path, monkeypatch, returned, saved=None):
    def ocr(image, out_dir, device, photo=False):
        out_dir.mkdir(parents=True, exist_ok=True)
        if saved is None:
            return returned, None
        markdown = out_dir / "saved.md"
        markdown.write_text(saved, encoding="utf-8")
        return returned, str(markdown)
    monkeypatch.setattr(job, "_speak", _fake_speak())
    return job.run_job(tmp_path / "q.png", tmp_path / "work", "gpu", tts=False, ocr=ocr)


def test_a_job_reads_the_markdown_the_ocr_saved_and_not_the_text_it_returned(tmp_path, monkeypatch):
    result = _job_on_what_the_ocr_gives(tmp_path, monkeypatch, returned="돌려준 글 $x+2$", saved="저장한 글 $x+1$")
    assert result["stages"]["ocr"]["text"] == "저장한 글 $x+1$"


def test_without_a_saved_markdown_a_job_reads_the_returned_text_and_saves_it_under_the_name_of_the_image(
        tmp_path, monkeypatch):
    result = _job_on_what_the_ocr_gives(tmp_path, monkeypatch, returned="돌려준 글 $x+2$")
    assert result["stages"]["ocr"]["text"] == "돌려준 글 $x+2$"
    assert (tmp_path / "work" / "ocr" / "q.md").read_text(encoding="utf-8") == "돌려준 글 $x+2$"


def test_a_page_of_problems_has_an_ssml_for_each_problem_and_none_for_the_page(tmp_path, monkeypatch):
    result, _ = _fake_page(monkeypatch, tmp_path, _two_readings)
    assert result["stages"]["speech"]["ssml"] is None
    assert [problem["speech"]["ssml"] for problem in result["stages"]["problems"]] == ["<speak>쉽게</speak>"] * 2


def _ocr_that_reads(*problem_texts):
    def ocr(image, out_dir, device, photo=False):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        blocks = [block("text", [100, 100 * n, 900, 100 * n + 50], text, n)
                  for n, text in enumerate(problem_texts, 1)]
        result_file = out_dir / f"{Path(image).stem}_res.json"
        result_file.write_text(json.dumps(page(*blocks, w=1000, h=1000)), encoding="utf-8")
        return "\n\n".join(problem_texts), None
    return ocr


class _OcrProcessStandIn:
    info = None
    reads = None

    def start(self, timeout):
        pass

    def run(self, image, out_dir, timeout, photo=False):
        return self.reads(image, out_dir, "gpu", photo=photo) if self.reads else ("", None)

    def alive(self):
        return True

    def kill(self):
        return True

    def close(self):
        pass


@pytest.fixture
def service(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend import modal_app
    for name in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION", "AZURE_SPEECH_ENDPOINT"):
        monkeypatch.setenv(name, "")
    monkeypatch.delenv("MATHTTS_METER", raising=False)
    monkeypatch.setattr(modal_app, "METER", False)
    ocr, store = _OcrProcessStandIn(), _FakeDict()
    monkeypatch.setattr(ocr_proc, "OcrProcess", lambda *args, **options: ocr)
    _an_ocr_server_stand_in(monkeypatch)
    monkeypatch.setattr(modal_app, "store", store)
    monkeypatch.setattr(modal_app, "volume", SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(modal_app, "JOBS_DIR", tmp_path / "jobs")
    worker = modal_app.Worker()
    worker.warm.local()
    return SimpleNamespace(run_in_the_worker=worker.run.local, web=TestClient(modal_app.web.local()),
                           ocr=ocr, store=store)


def _azure_that_makes(status_of_the_file):
    def synthesize(ssml, path):
        status = status_of_the_file[path.name]
        if status == "ready":
            path.write_bytes(b"MP3")
        return status, f"azure said this of {path.name}"
    return synthesize


@pytest.mark.filterwarnings("ignore:The .* function is executing locally")
@pytest.mark.parametrize("problem_texts, status_of_the_file, statuses", [
    (["1. $x+1=3$ 일 때 $x$ 의 값은?", "2. $2x=4$ 일 때 $x$ 의 값은?"],
     {job.problem_audio_name(1): "ready", job.problem_audio_name(2): "failed"}, ["failed", "ready", "failed"]),
    (["$x+1=3$ 일 때 $x$ 의 값은?"], {job.AUDIO_NAME: "ready"}, ["ready"]),
], ids=["a page whose second problem has no audio", "one problem with its audio"])
def test_what_azure_said_of_the_audio_is_neither_stored_with_the_job_nor_sent_to_the_client(
        service, monkeypatch, problem_texts, status_of_the_file, statuses):
    monkeypatch.setattr(job, "_synthesize", _azure_that_makes(status_of_the_file))
    service.ocr.reads = _ocr_that_reads(*problem_texts)
    _job(service.store, "j1", "queued", 0)
    service.run_in_the_worker("j1", _png(), ".png")
    stored, answered = service.store.d["job:j1"], service.web.get("/jobs/j1").json()
    assert [entry["status"] for entry in (answered["audio"], *answered["audio"].get("problems", []))] == statuses
    assert "azure said" not in json.dumps([stored, answered], ensure_ascii=False)


def _modules_loaded_by(statements):
    script = "\n".join([
        "import json, sys",
        "before = set(sys.modules)",
        statements,
        "this_script = sys.modules['__main__']",
        "print(json.dumps([name for name, module in sys.modules.items()"
        " if name not in before and module is not this_script]))"])
    finished = subprocess.run([sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert finished.returncode == 0, finished.stderr
    return set(json.loads(finished.stdout.splitlines()[-1]))


def _outside_the_standard_library(modules):
    return {name for name in modules if name.partition(".")[0] not in sys.stdlib_module_names}


@pytest.mark.parametrize("module", ["backend.limits", "backend.progress", "backend.problems", "backend.job"])
def test_importing_a_module_of_the_service_loads_no_installed_package_and_no_ocr_code(module):
    loaded = _modules_loaded_by(f"import {module}")
    assert {name.partition(".")[0] for name in _outside_the_standard_library(loaded)} <= {"backend", "pipeline"}
    assert "pipeline.ocr_vl" not in loaded


def _stacked(*labels_and_texts):
    return page(*(block(label, [0, 100 * n, 400, 100 * n + 50], text, n + 1)
                  for n, (label, text) in enumerate(labels_and_texts)))


def _labels(found):
    return [problem["label"] for problem in found]


@pytest.mark.parametrize("third_number, opens_a_problem", [(12, True), (13, False), (120, False)])
def test_a_number_more_than_ten_above_the_last_problem_opens_no_problem(third_number, opens_a_problem):
    found = problems.split(_stacked(("text", "1. 가"), ("text", "2. 나"), ("text", f"{third_number}. 다")))
    assert _labels(found) == ["1", "2"] + [str(third_number)] * opens_a_problem
    assert f"{third_number}. 다" in found[-1]["text"]


def test_after_a_section_heading_a_number_that_did_not_go_up_opens_a_problem_only_if_it_is_a_one():
    found = problems.split(_stacked(("text", "1. 가"), ("text", "2. 나"), ("text", "3. 다"),
                                    ("paragraph_title", "서술형"), ("text", "2. 보기 둘")))
    assert _labels(found) == ["1", "2", "3"]
    assert found[2]["text"] == "3. 다\n\n2. 보기 둘"


def test_only_the_first_problem_under_a_section_heading_may_start_again_at_one():
    found = problems.split(_stacked(("text", "1. 가"), ("text", "2. 나"), ("paragraph_title", "서술형"),
                                    ("text", "1. 다"), ("text", "2. 라"), ("text", "1. 보기 하나")))
    assert _labels(found) == ["1", "2", "2-1", "2-2"]
    assert found[3]["text"] == "2. 라\n\n1. 보기 하나"


def test_a_second_one_in_the_block_that_starts_a_section_stays_a_line_of_that_problem():
    found = problems.split(_stacked(("text", "1. 가"), ("text", "2. 나"), ("paragraph_title", "서술형"),
                                    ("text", "1. 다\n1. 보기 하나"), ("text", "2. 라")))
    assert _labels(found) == ["1", "2", "2-1", "2-2"]
    assert found[2]["text"] == "1. 다\n1. 보기 하나"


def test_a_number_alone_on_a_later_line_of_a_block_is_data_and_opens_no_problem():
    found = problems.split(_stacked(("text", "3\n다음 수 중 가장 큰 수를 고르시오.\n12\n15"),
                                    ("text", "4\n다음을 계산하시오.")))
    assert _labels(found) == ["3", "4"]
    assert found[0]["text"].endswith("고르시오.\n12\n15")


def test_numbers_followed_by_text_split_a_page_before_numbers_alone_on_their_line_are_tried():
    found = problems.split(_stacked(("text", "34 삼차방정식을 푸시오."), ("text", "1\n보기 가"),
                                    ("text", "35 이차방정식을 푸시오."), ("text", "2\n보기 나")))
    assert _labels(found) == ["34", "35"]


def test_a_figure_under_the_start_of_a_problem_and_one_under_its_text_in_the_next_column_both_go_to_that_problem():
    found = problems.split(page(
        block("text", [0, 0, 400, 100], "1. 가", 1),
        block("text", [0, 500, 400, 600], "2. 나", 2),
        block("text", [500, 0, 900, 100], "이어지는 글", 3),
        block("image", [0, 620, 400, 900], "", None),
        block("image", [500, 120, 900, 400], "", None),
        w=1000, h=1000))
    assert [sorted(problem["boxes"]) for problem in found] == [
        [[0.0, 0.0, 0.4, 0.1]], [[0.0, 0.5, 0.4, 0.9], [0.5, 0.0, 0.9, 0.4]]]


def test_text_under_a_heading_that_no_numbered_problem_follows_stays_with_the_last_problem():
    found = problems.split(page(
        block("text", [0, 0, 400, 50], "1. 가", 1),
        block("text", [0, 100, 400, 150], "2. 나", 2),
        block("paragraph_title", [0, 200, 400, 250], "참고", 3),
        block("text", [0, 260, 400, 300], "풀이 과정을 모두 쓰시오.", 4),
        w=1000, h=1000))
    assert (found[1]["text"], found[1]["boxes"]) == ("2. 나\n\n풀이 과정을 모두 쓰시오.", [[0.0, 0.1, 0.4, 0.3]])


def test_a_figure_already_given_to_a_problem_does_not_draw_the_next_figure_to_it():
    found = problems.split(page(
        block("text", [0, 0, 400, 100], "1. 가", 1),
        block("text", [0, 500, 400, 600], "2. 나", 2),
        block("image", [500, 0, 900, 300], "", None),
        block("image", [500, 500, 900, 800], "", None),
        w=1000, h=1000))
    assert [problem["boxes"] for problem in found] == [
        [[0.0, 0.0, 0.4, 0.1], [0.5, 0.0, 0.9, 0.3]], [[0.0, 0.5, 0.4, 0.6], [0.5, 0.5, 0.9, 0.8]]]


def test_the_box_of_the_text_before_the_first_number_belongs_to_the_first_problem():
    found = problems.split(page(
        block("text", [0, 0, 400, 100], "[1~2] 다음을 읽고 물음에 답하시오.", 1),
        block("text", [0, 150, 400, 250], "1. 가", 2),
        block("text", [0, 300, 400, 400], "2. 나", 3),
        w=1000, h=1000))
    assert found[0]["boxes"] == [[0.0, 0.0, 0.4, 0.25]]


def test_only_what_lies_below_the_top_of_the_answer_key_heading_and_not_left_of_it_is_left_out_with_the_key():
    in_the_column_to_its_left, above_it, beside_it, under_it = (
        f"<table><tr><td>{cell}</td></tr></table>" for cell in ("왼쪽 단의 표", "위의 표", "제목 옆의 정답", "정답표"))
    found = problems.split(page(
        block("text", [0, 0, 400, 50], "1. 가", 1),
        block("text", [500, 0, 900, 50], "2. 나", 2),
        block("paragraph_title", [500, 300, 600, 350], "정답", 3),
        block("table", [0, 400, 400, 600], in_the_column_to_its_left, None),
        block("table", [500, 60, 900, 250], above_it, None),
        block("table", [620, 300, 900, 340], beside_it, None),
        block("table", [450, 360, 900, 500], under_it, None),
        w=1000, h=1000))
    assert [problem["text"] for problem in found] == [f"1. 가\n\n{in_the_column_to_its_left}", f"2. 나\n\n{above_it}"]


@pytest.mark.parametrize("blocks, labels", [
    ([("text", "1. 가"), ("text", "2. 나"), ("text", "정답을 모두 고르시오."), ("text", "3. 다")], ["1", "2", "3"]),
    ([("text", "1. 가"), ("paragraph_title", "정답률 45%"), ("text", "2. 나")], ["1", "2"]),
    ([("paragraph_title", "정답 및 해설"), ("text", "1. 가"), ("text", "2. 나")], ["1", "2"]),
], ids=["a line of a problem", "a heading about the share of right answers", "a heading above the first problem"])
def test_the_word_for_answer_ends_the_page_only_in_an_answer_key_heading_after_the_first_problem(blocks, labels):
    assert _labels(problems.split(_stacked(*blocks))) == labels


def test_a_folder_holding_the_ocr_result_of_more_than_one_page_is_not_split(tmp_path):
    one_page = json.dumps(_stacked(("text", "1. 가"), ("text", "2. 나")))
    (tmp_path / "page1_res.json").write_text(one_page, encoding="utf-8")
    assert _labels(problems.split_dir(tmp_path)) == ["1", "2"]
    (tmp_path / "page2_res.json").write_text(one_page, encoding="utf-8")
    assert problems.split_dir(tmp_path) == []


@pytest.mark.parametrize("label", ["header", "footer", "number", "footnote", "header_image", "footer_image",
                                   "aside_text", "seal", "doc_title"])
def test_page_furniture_is_not_read_with_the_problem_it_stands_in(label):
    found = problems.split(page(
        block("text", [100, 200, 500, 300], "1. 가", 1),
        block(label, [100, 320, 500, 380], "수학 12쪽", 2),
        block("text", [100, 500, 500, 600], "2. 나", 3)))
    assert (found[0]["text"], found[0]["boxes"]) == ("1. 가", [[0.1, 0.1, 0.5, 0.15]])


@pytest.mark.parametrize("label", ["image", "chart", "figure"])
def test_a_picture_without_text_is_kept_in_the_box_of_its_problem(label):
    found = problems.split(page(
        block("text", [100, 200, 500, 300], "1. 가", 1),
        block(label, [100, 320, 500, 480], "", None),
        block("text", [100, 500, 500, 600], "2. 나", 2)))
    assert found[0]["boxes"] == [[0.1, 0.1, 0.5, 0.24]]


def _upload_of(client, size):
    image = _png()
    return client.post("/jobs", files={"image": ("q.png", image + bytes(size - len(image)), "image/png")})


def test_an_image_of_exactly_five_megabytes_is_accepted_and_one_byte_more_is_refused(api):
    client, _, _ = api
    assert _upload_of(client, FIVE_MEGABYTES).status_code == 202
    refusal = _upload_of(client, FIVE_MEGABYTES + 1)
    assert (refusal.status_code, refusal.json()["error"]["code"]) == (413, "file_too_large")


def test_a_body_too_long_for_any_upload_is_refused_by_its_declared_length_before_it_is_parsed(api):
    client, _, _ = api

    def answer_to_a_body_that_is_no_form(size):
        answer = client.post("/jobs", content=bytes(size),
                             headers={"Content-Type": "multipart/form-data; boundary=b"})
        return answer.status_code, answer.json()["error"]["code"]
    assert answer_to_a_body_that_is_no_form(1024) == (400, "bad_request")
    assert answer_to_a_body_that_is_no_form(6 * 1024 * 1024) == (413, "file_too_large")


@pytest.mark.parametrize("first_bytes, suffixes", [
    (b"\x89PNG\r\n\x1a\n", {".png"}),
    (b"\xff\xd8\xff\xe0", {".jpg", ".jpeg"}),
    (b"RIFF\0\0\0\0WEBP", {".webp"}),
    (b"BM", {".bmp"}),
    (b"II*\0", {".tif", ".tiff"}),
    (b"MM\0*", {".tif", ".tiff"}),
], ids=["png", "jpeg", "webp", "bmp", "tiff, low byte first", "tiff, high byte first"])
def test_an_upload_is_saved_under_the_suffix_of_its_kind_which_the_ocr_reads(first_bytes, suffixes):
    assert limits.sniff_image(first_bytes + bytes(16)) in suffixes & ocr_vl.IMAGE_EXTS


def test_no_upload_is_saved_under_a_suffix_the_ocr_does_not_read():
    assert {suffix for _, suffix in limits._SIGNATURES} <= ocr_vl.IMAGE_EXTS


def test_an_image_whose_header_reads_but_whose_data_is_damaged_is_refused():
    pillow = pytest.importorskip("PIL.Image")
    damaged = bytearray(_png((64, 64)))
    damaged[damaged.index(b"IDAT") + 8] ^= 0xFF
    assert pillow.open(io.BytesIO(damaged)).size == (64, 64)
    assert limits.check_decodes(bytes(damaged)) is not None


@pytest.mark.parametrize("azure_said, quota", [
    ("canceled: Error; WebSocket upgrade failed with status code (429)", True),
    ("Too many requests", True),
    ("the monthly quota is used up", True),
    ("request 4291 failed", False),
    ("request 1429 failed", False),
])
def test_a_429_too_many_requests_or_the_word_quota_alone_means_the_quota_and_429_in_a_longer_number_does_not(
        azure_said, quota):
    assert limits.is_quota_error(azure_said) is quota


@pytest.mark.parametrize("problem_texts", [
    ["$x+1=3$ 일 때 $x$ 의 값은?"],
    ["1. $x+1=3$ 일 때 $x$ 의 값은?", "2. $2x=4$ 일 때 $x$ 의 값은?"],
], ids=["one problem", "a page of problems"])
def test_the_stage_a_job_announces_is_the_one_its_status_then_shows_as_running(tmp_path, monkeypatch, problem_texts):
    outputs, shown_as_running = {}, []

    def announced(stage):
        status = progress.stage_status("running", dict(outputs))
        shown_as_running.append((stage, [name for name, state in status.items() if state == "running"]))
    monkeypatch.setattr(job, "_synthesize", lambda ssml, path: ("failed", ""))
    job.run_job(tmp_path / "upload.png", tmp_path / "work", "gpu", ocr=_ocr_that_reads(*problem_texts),
                on_stage=announced, on_output=outputs.__setitem__)
    assert shown_as_running == [(stage, [stage]) for stage in progress.STAGES]


@pytest.mark.parametrize("strict_ok, ssml, azure_is_asked", [
    (True, "<speak/>", True),
    (True, None, False),
    (False, "<speak/>", False),
    (False, None, False),
])
def test_azure_is_asked_for_a_reading_exactly_when_the_status_of_its_job_does_not_show_the_audio_as_skipped(
        tmp_path, monkeypatch, strict_ok, ssml, azure_is_asked):
    asked, announced = [], []
    monkeypatch.setattr(job, "_speech", lambda norm_path, stitch_dir, casual=True: ("엑스", ssml, strict_ok, []))
    monkeypatch.setattr(job, "_synthesize", lambda ssml, path: asked.append(ssml) or ("failed", ""))
    result = job.run_job(tmp_path / "upload.png", tmp_path / "work", "gpu", ocr=_ocr_that_reads("$x$ 의 값은?"),
                         on_stage=announced.append)
    assert asked == [ssml] * azure_is_asked
    assert ("tts" in announced, progress.stage_status("running", result["stages"])["tts"]) == (
        (True, "running") if azure_is_asked else (False, "skipped"))


@pytest.mark.parametrize("readings", [
    [(True, "<speak>1</speak>"), (True, "<speak>2</speak>")],
    [(True, "<speak>1</speak>"), (True, None)],
    [(True, "<speak>1</speak>"), (False, "<speak>2</speak>")],
    [(True, None), (True, None)],
    [(False, "<speak>1</speak>"), (False, "<speak>2</speak>")],
], ids=["both can be read", "the second has no ssml", "the second did not pass", "neither has an ssml",
        "neither passed"])
def test_on_a_page_azure_is_asked_for_the_problems_that_can_be_read_and_the_audio_shows_as_skipped_when_none_can(
        tmp_path, monkeypatch, readings):
    of_the_file = dict(zip(("problem1.norm.md", "problem2.norm.md"), readings))
    asked = []

    def speech(norm_path, stitch_dir, casual=True):
        strict_ok, ssml = of_the_file[norm_path.name]
        return "글", ssml, strict_ok, []
    result, announced = _fake_page(monkeypatch, tmp_path, speech,
                                   lambda ssml, path: asked.append(ssml) or ("failed", ""))
    readable = [ssml for strict_ok, ssml in readings if strict_ok and ssml]
    assert sorted(map(str, asked)) == readable
    assert ("tts" in announced, progress.stage_status("running", result["stages"])["tts"]) == (
        (True, "running") if readable else (False, "skipped"))


def test_the_parent_of_the_ocr_process_loads_only_the_standard_library_whatever_it_is_asked_to_do():
    this_file = Path(__file__)
    where_the_child_is_found = {"PYTHONPATH": str(this_file.parent)}
    loaded = _modules_loaded_by("\n".join([
        "from backend.ocr_proc import OcrProcess",
        f"ocr = OcrProcess('answers', child_module={this_file.stem!r}, env={where_the_child_is_found!r})",
        "ocr.start(timeout=20)",
        "ocr.run('page.png', 'out', timeout=20)",
        "ocr.stats()",
        "ocr.close()"]))
    assert _outside_the_standard_library(loaded) == {"backend", "backend.ocr_proc"}


def _stand_in_for_the_ocr_child(conn, behaviour):
    if behaviour == "prints":
        print("the stand-in child prints while it loads", flush=True)
        print("the stand-in child warns while it loads", file=sys.stderr, flush=True)
    conn.send(("ready", {"pid": os.getpid(), "allocator_strategy": os.environ.get("FLAGS_allocator_strategy"),
                         "set_for_the_worker": os.environ.get("MATHTTS_SET_FOR_THE_WORKER")}))
    while conn.poll(CHILD_GIVES_UP_AFTER_S):
        request = conn.recv()
        if request is None and behaviour == "stays":
            continue
        if request is None:
            print("the stand-in child leaves as asked", flush=True)
            return
        if behaviour == "prints":
            print("the stand-in child prints while it reads", flush=True)
            print("the stand-in child warns while it reads", file=sys.stderr, flush=True)
        conn.send(("ok", request))


@pytest.fixture
def ocr_child(monkeypatch):
    started = []

    def start(behaviour="answers", **options):
        ocr = OcrProcess(behaviour, child_module=Path(__file__).stem, **options)
        started.append(ocr)
        ocr.start(timeout=20)
        return ocr
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent))
    yield start
    for ocr in started:
        ocr.kill()


def test_what_the_ocr_child_prints_stays_out_of_the_answers_it_sends(ocr_child, capfd):
    image, out_dir, _, photo = ocr_child("prints").run("page.png", "out", timeout=30, photo=True)
    printed = capfd.readouterr()
    assert (image, out_dir, photo) == ("page.png", "out", True)
    assert "prints while it reads" in printed.out and "warns while it reads" in printed.err


def test_the_ocr_child_starts_with_the_environment_given_for_it_on_top_of_that_of_the_worker(ocr_child, monkeypatch):
    monkeypatch.setenv("FLAGS_allocator_strategy", "auto_growth")
    monkeypatch.setenv("MATHTTS_SET_FOR_THE_WORKER", "kept")
    info = ocr_child(env={"FLAGS_allocator_strategy": "naive_best_fit"}).info
    assert (info["allocator_strategy"], info["set_for_the_worker"]) == ("naive_best_fit", "kept")


def test_what_the_child_reports_once_it_has_loaded_is_the_info_of_the_ocr_process(ocr_child):
    ocr = ocr_child()
    assert ocr.info["pid"] == ocr.pid


@pytest.mark.parametrize("cutoff", [300, 60, 3])
def test_the_child_is_told_to_dump_its_stacks_in_the_last_ten_seconds_before_the_parent_cuts_the_call_off(
        ocr_child, cutoff):
    _, _, dump_after, _ = ocr_child().run("page.png", "out", timeout=cutoff)
    assert max(cutoff - 10, 0) < dump_after < cutoff


def test_closing_the_ocr_process_asks_the_child_to_leave(ocr_child, capfd):
    ocr = ocr_child()
    ocr.close()
    assert "leaves as asked" in capfd.readouterr().out
    assert not ocr.alive()


def test_closing_the_ocr_process_kills_a_child_that_does_not_leave_when_asked(ocr_child, monkeypatch):
    ocr = ocr_child("stays")
    wait, patience_with_the_child = ocr._proc.wait, iter([0.2])
    monkeypatch.setattr(ocr._proc, "wait", lambda timeout: wait(next(patience_with_the_child, timeout)))
    ocr.close()
    assert not ocr.alive()
    assert _group_gone(ocr.pid)


@pytest.fixture
def paddle_stand_in(monkeypatch):
    stand_in = SimpleNamespace(models_built=[], predict=lambda image, **options: [])

    class PaddleOCRVL:
        def __init__(self, **options):
            stand_in.models_built.append(options)

        def predict(self, image, **options):
            return stand_in.predict(image, **options)

    paddle = SimpleNamespace(get_flags=lambda names: dict.fromkeys(names, "naive_best_fit"), __version__="stand-in")
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCRVL=PaddleOCRVL))
    monkeypatch.setitem(sys.modules, "paddle", paddle)
    monkeypatch.setattr(ocr_vl, "_pipeline", None)
    monkeypatch.setattr(ocr_vl, "_photo_models", False)
    return stand_in


def _answers_of_the_ocr_child_to(*requests):
    requests_left, answers = iter([*requests, None]), []
    ocr_proc._serve(SimpleNamespace(recv=lambda: next(requests_left), send=answers.append), "cpu")
    return answers


def test_the_ocr_child_loads_the_photo_models_before_it_reports_ready_and_a_photo_loads_no_model_again(
        tmp_path, paddle_stand_in, capfd):
    requests = iter([(str(tmp_path / "photo.jpg"), str(tmp_path / "out"), 30, True), None])
    models_built_when_it_answered = []

    def send(answer):
        models_built_when_it_answered.append((answer[0], len(paddle_stand_in.models_built)))
    ocr_proc._serve(SimpleNamespace(recv=lambda: next(requests), send=send), "cpu")
    assert models_built_when_it_answered == [("ready", 1), ("ok", 1)]


def test_the_ocr_child_has_a_photo_turned_upright_and_flattened_and_reads_any_other_image_as_it_is(
        tmp_path, paddle_stand_in, capfd):
    read = []

    def predict(image, use_doc_orientation_classify, use_doc_unwarping, **options):
        read.append((Path(image).name, use_doc_orientation_classify, use_doc_unwarping))
        return []
    paddle_stand_in.predict = predict
    _answers_of_the_ocr_child_to((str(tmp_path / "photo.jpg"), str(tmp_path / "out"), 30, True),
                                 (str(tmp_path / "scan.png"), str(tmp_path / "out"), 30, False))
    assert read == [("photo.jpg", True, True), ("scan.png", False, False)]


def test_the_ocr_child_reports_a_read_that_raised_and_answers_the_next_call(tmp_path, paddle_stand_in, capfd):
    reads = iter([RuntimeError("the page could not be read"), []])

    def predict(image, **options):
        read = next(reads)
        if isinstance(read, Exception):
            raise read
        return read
    paddle_stand_in.predict = predict
    _, about_the_torn_page, about_the_next_page = _answers_of_the_ocr_child_to(
        (str(tmp_path / "torn.png"), str(tmp_path / "out"), 30, False),
        (str(tmp_path / "next.png"), str(tmp_path / "out"), 30, False))
    assert about_the_torn_page[0] == "error" and "the page could not be read" in about_the_torn_page[1]
    assert about_the_next_page[0] == "ok"


def test_the_ocr_child_writes_its_stacks_to_its_log_when_a_call_is_still_running_at_the_time_it_was_told(
        tmp_path, monkeypatch, paddle_stand_in):
    log = tmp_path / "stderr of the child"

    def stacks_are_in_the_log():
        return "in still_reading" in log.read_text(encoding="utf-8")

    def still_reading(image, **options):
        patience_ends = time.monotonic() + 10
        while not stacks_are_in_the_log() and time.monotonic() < patience_ends:
            time.sleep(0.01)
        return []
    paddle_stand_in.predict = still_reading
    with open(log, "w", encoding="utf-8") as stderr_of_the_child, monkeypatch.context() as while_it_serves:
        while_it_serves.setattr(sys, "stderr", stderr_of_the_child)
        _answers_of_the_ocr_child_to((str(tmp_path / "page.png"), str(tmp_path / "out"), 0.05, False))
    assert stacks_are_in_the_log()


if __name__ == "__main__":
    _stand_in_for_the_ocr_child(Connection(int(sys.argv[1])), sys.argv[2])
