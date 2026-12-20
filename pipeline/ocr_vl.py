#!/usr/bin/env python3
import argparse, os, re, sys, traceback
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
from pipeline import meter
from pipeline.normalize import SPAN as LATEX
HANGUL = re.compile(r"[가-힣ᄀ-ᇿ]")
MAX_NEW_TOKENS = 1024
VL_MODEL = "PaddleOCR-VL-1.8-0.9B"

_pipeline = None
_photo_models = False


def recognizer():
    url = os.environ.get("MATHTTS_OCR_URL")
    if not url:
        return {"vl_rec_backend": "native"}
    return {"vl_rec_backend": "vllm-server", "vl_rec_server_url": url,
            "vl_rec_api_model_name": os.environ.get("MATHTTS_OCR_MODEL", VL_MODEL)}


def pipeline(device, photo_models=False):
    global _pipeline, _photo_models
    if _pipeline is None or (photo_models and not _photo_models):
        print("\n[loading] First run downloads model weights (hundreds of MB) — "
              "slow the first time, cached after.\n", flush=True)
        from paddleocr import PaddleOCRVL
        # PaddleOCR loads the orientation and unwarping models only here; predict() can turn them off, not on.
        with meter.span("compute", "ocr_model_load", device=device, photo_models=photo_models):
            _pipeline = PaddleOCRVL(**recognizer(), device=device,
                                    use_doc_orientation_classify=photo_models,
                                    use_doc_unwarping=photo_models,
                                    use_seal_recognition=False,
                                    use_chart_recognition=False)
        _photo_models = photo_models
    return _pipeline


def auto_device():
    try:
        import paddle
        if paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count():
            return "gpu"
    except Exception:
        pass
    return "cpu"


def markdown_of(res):
    md = getattr(res, "markdown", None)
    if isinstance(md, dict):
        return md.get("markdown_texts", "") or ""
    return ""


def run_image(image, out_dir, device, photo=False):
    with meter.span("ocr", provider="paddleocr-vl", images=1, device=device, photo=photo,
                    item=Path(image).name, image=str(image),
                    model_loaded=_pipeline is not None) as m:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        text, md_path = "", ""
        results = pipeline(device, photo_models=photo).predict(
            str(image), use_doc_orientation_classify=photo, use_doc_unwarping=photo,
            max_new_tokens=MAX_NEW_TOKENS)
        for res in results:
            res.save_to_markdown(save_path=str(out))
            md_path = str(getattr(res, "save_path", "") or "")
            res.save_to_json(save_path=str(out))
            text += ("\n\n" if text else "") + markdown_of(res)
        m["chars_out"] = len(text)
        return text, md_path


def analyze(text):
    spans = list(dict.fromkeys(m.group(0).strip() for m in LATEX.finditer(text)))
    return spans, bool(HANGUL.search(text))


def expected_math(image):
    side = Path(str(image) + ".expect")
    if not side.exists():
        return None
    tok = side.read_text(encoding="utf-8").strip().lower()
    if tok.startswith(("math", "yes", "y", "true", "1")):
        return True
    if tok.startswith(("none", "no", "n", "false", "0")):
        return False
    return None


def verdict(found, expected):
    if expected is None:
        return "unverified"
    if expected and not found:
        return "MISS"
    if not expected and found:
        return "spurious?"
    return "ok"


def show_single(image, out_dir, device, photo=False):
    text, md_path = run_image(image, out_dir, device, photo=photo)
    math, korean = analyze(text)
    bar = "=" * 72

    print(f"\n{bar}\nREADING ORDER  (authoritative — math sits inline where the model placed it)\n{bar}")
    print(text.strip() or "(empty)")

    print(f"\n{bar}\nQUICK CHECK  (presence only, not position)\n{bar}")
    print(f"  math: {len(math)} span(s) -> {', '.join(math)}" if math
          else "  math: NONE found — if this image contains math, it was missed")
    print(f"  korean: {'present' if korean else 'ABSENT'}")
    print(f"  saved:  {md_path or '(unknown)'}  (+ _res.json alongside)")
    print(bar)


def run_eval(folder, out_dir, device):
    images = sorted(p for p in Path(folder).iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    if not images:
        print(f"No images found in {folder} (looked for {sorted(IMAGE_EXTS)}).")
        return
    print(f"Found {len(images)} image(s) in {folder}. Running batch...\n")
    print(f"{'image':<26} {'expect':<7} {'found':<6} {'verdict':<10} output")
    print("-" * 84)
    verdicts = []
    for p in images:
        try:
            text, md_path = run_image(p, out_dir, device)
            found, exp = bool(LATEX.search(text)), expected_math(p)
            v = verdict(found, exp)
            exp_s = "math" if exp else "none" if exp is False else "—"
            print(f"{p.name:<26} {exp_s:<7} {('yes' if found else 'no'):<6} {v:<10} {md_path}")
        except Exception as e:
            v = "ERROR"
            print(f"{p.name:<26} {'—':<7} {'—':<6} {'ERROR':<10} {type(e).__name__}: {e}")
        verdicts.append(v)
    print("-" * 84)
    print(f"MISS (expected math, found none): {verdicts.count('MISS')}   "
          f"ERROR (crashed, not judged): {verdicts.count('ERROR')}   "
          f"unverified (no <image>.expect sidecar): {verdicts.count('unverified')}")
    if "unverified" in verdicts:
        print("Add '<image>.expect' files (math|none) to turn 'unverified' rows into real pass/fail.")


def main():
    ap = argparse.ArgumentParser(description="Local PaddleOCR-VL harness (Korean + math). No paid API.")
    ap.add_argument("input", nargs="?", help="path to a single image")
    ap.add_argument("--eval", metavar="FOLDER", help="run every image in FOLDER, print a summary table")
    ap.add_argument("--out", default="./work/output", help="output folder (default ./work/output)")
    ap.add_argument("--device", choices=["cpu", "gpu"], help="force device (default: auto)")
    ap.add_argument("--photo", action="store_true",
                    help="single image only: a camera photo - turn it upright and flatten it first")
    a = ap.parse_args()

    device = a.device or auto_device()
    print(f"[device] {device}" + ("  — CPU-only: VLM inference will be SLOW (tens of sec/image)."
                                  if device == "cpu" else ""))
    if a.eval:
        run_eval(a.eval, a.out, device)
    elif a.input:
        try:
            show_single(a.input, a.out, device, photo=a.photo)
        except Exception:
            traceback.print_exc()
            sys.exit(1)
    else:
        ap.error("provide an image path, or use --eval FOLDER")


if __name__ == "__main__":
    main()
