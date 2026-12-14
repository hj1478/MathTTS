"""Make the audio for the 30 problems: each problem read by our pipeline and by the plain voice.

    venv/bin/python "30 problems/make_audio.py"

ours/NN.mp3     problems_latex.txt -> normalize.py -> speak.js --casual --ssml -> Azure
regular/NN.mp3  problems.txt (plain text, no markup) -> the same Azure voice
Same voice in both, so the only difference is the text the voice is given.
Needs the Azure key that azure_tts.make_config uses.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import azure.cognitiveservices.speech as sdk  # noqa: E402

import normalize  # noqa: E402
from azure_tts import make_config  # noqa: E402

VOICE = "ko-KR-SunHiNeural"


def lines(name):
    return [l.strip() for l in (HERE / name).read_text(encoding="utf-8").splitlines() if l.strip()]


def synth(path, text=None, ssml=None):
    cfg = make_config(VOICE)
    cfg.set_speech_synthesis_output_format(sdk.SpeechSynthesisOutputFormat.Audio24Khz48KBitRateMonoMp3)
    for attempt in (1, 2):  # Azure's transient codec error clears on one retry
        s = sdk.SpeechSynthesizer(speech_config=cfg, audio_config=None)
        r = s.speak_ssml_async(ssml).get() if ssml else s.speak_text_async(text).get()
        if r.reason == sdk.ResultReason.SynthesizingAudioCompleted:
            path.write_bytes(r.audio_data)
            return f"{len(r.audio_data) // 1024} KB, {r.audio_duration.total_seconds():.1f} s"
    return "FAILED: " + r.cancellation_details.error_details[:200]


def main():
    latex, plain = lines("problems_latex.txt"), lines("problems.txt")
    if len(latex) != len(plain):
        sys.exit(f"problems_latex.txt has {len(latex)} lines, problems.txt has {len(plain)}")
    for d in ("ours", "regular"):
        (HERE / d).mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "in").mkdir()
        for i, l in enumerate(latex, 1):
            (tmp / "in" / f"{i:02d}.norm.md").write_text(normalize.normalize_math(l), encoding="utf-8")
        subprocess.run(["node", str(ROOT / "pipeline" / "speech" / "speak.js"), "--casual", "--ssml", "--strict",
                        "--voice", VOICE, "--combos", "clearspeak/default",
                        "--write", str(tmp / "out"), "--dir", str(tmp / "in")],
                       capture_output=True, text=True, check=True)
        for i, p in enumerate(plain, 1):
            ssml = (tmp / "out" / f"{i:02d}.stitched.ssml").read_text(encoding="utf-8").strip()
            print(f"{i:02d}  ours: {synth(HERE / 'ours' / f'{i:02d}.mp3', ssml=ssml)}"
                  f"   regular: {synth(HERE / 'regular' / f'{i:02d}.mp3', text=p)}")


if __name__ == "__main__":
    main()
