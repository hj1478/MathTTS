import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from pipeline import meter


def load_dotenv():
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip("'\"")
        if k and v and k not in os.environ:
            os.environ[k] = v


def make_config(voice):
    import azure.cognitiveservices.speech as speechsdk
    load_dotenv()
    key = os.environ.get("AZURE_SPEECH_KEY")
    region = os.environ.get("AZURE_SPEECH_REGION")
    endpoint = os.environ.get("AZURE_SPEECH_ENDPOINT")
    if not key or not (region or endpoint):
        sys.exit(
            "Missing Azure credentials. Either export them:\n"
            "  export AZURE_SPEECH_KEY=<your speech resource key>\n"
            "  export AZURE_SPEECH_ENDPOINT=<https://<resource>.cognitiveservices.azure.com>\n"
            "  (or AZURE_SPEECH_REGION instead of the endpoint)\n"
            "or fill in the .env file in the repo root (AZURE_SPEECH_KEY= is\n"
            "currently blank there). Keys are never hardcoded."
        )
    if endpoint:
        p = urlparse(endpoint)
        cfg = speechsdk.SpeechConfig(subscription=key, endpoint=f"{p.scheme}://{p.netloc}")
    else:
        cfg = speechsdk.SpeechConfig(subscription=key, region=region)
    cfg.speech_synthesis_voice_name = voice
    cfg.set_speech_synthesis_output_format(
        speechsdk.SpeechSynthesisOutputFormat.Riff24Khz16BitMonoPcm)
    return cfg


def synth(cfg, path, text=None, ssml=None):
    with meter.span("tts", provider="azure_tts", voice=cfg.speech_synthesis_voice_name,
                    item=Path(path).name) as m:
        meter.tts_request(m, text, ssml)
        m["ok"], m["detail"] = ok, detail = _synth(cfg, path, text, ssml, m)
        return ok, detail


def _synth(cfg, path, text, ssml, m):
    import azure.cognitiveservices.speech as speechsdk
    audio = speechsdk.audio.AudioOutputConfig(filename=str(path))
    synthesizer = speechsdk.SpeechSynthesizer(speech_config=cfg, audio_config=audio)
    result = (synthesizer.speak_ssml_async(ssml) if ssml
              else synthesizer.speak_text_async(text)).get()
    if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
        m["audio_s"] = result.audio_duration.total_seconds()
        size = path.stat().st_size if path.exists() else 0
        if size <= 44:  # the Azure SDK reports success even when no audio arrives; the file is then empty
            return False, f"reported success but file is empty ({size} B)"
        return True, f"{size:,} B"
    if result.reason == speechsdk.ResultReason.Canceled:
        c = result.cancellation_details
        return False, f"canceled: {c.reason}; {c.error_details or '(no details)'}"
    return False, f"unexpected result: {result.reason}"
