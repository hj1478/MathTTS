#!/usr/bin/env python3
"""Re-run stages 2 and 3 on OCR output that a Modal pass already produced.

    venv/bin/python scripts/replay_speech.py --run modal2 --route replay-fixed

No OCR, no model, no Azure: each page's saved OCR markdown and result JSON
(work/metering/<run>/ocr/<page>/upload.md, upload_res.json, fetched from the
metering volume's jobs/<id>/ocr/) go through backend/job.py's own run_job with
the OCR call replaced and stage 4 off. So a change to the splitter, normalize
or speak.js can be measured on the same 58 pages in a minute, on a laptop.

Writes work/metering/<run>/<route>/jobs/<page>.json in the shape the service
returns ({"stages": ...}), which scripts/grade_readings.py reads.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import job  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", required=True)
    ap.add_argument("--route", required=True, help="where to write, e.g. replay-before")
    ap.add_argument("--only", help="only pages whose name contains this")
    ap.add_argument("--ocr", default="ocr", help="folder of saved OCR under the run (default ocr)")
    a = ap.parse_args()
    base = ROOT / "work" / "metering" / a.run
    out = base / a.route / "jobs"
    out.mkdir(parents=True, exist_ok=True)
    pages = sorted(p for p in (base / a.ocr).iterdir() if p.is_dir() and (not a.only or a.only in p.name))
    failed = 0
    for i, page in enumerate(pages, 1):
        def saved_ocr(image, ocr_dir, device, photo=False, page=page):
            ocr_dir = Path(ocr_dir)
            ocr_dir.mkdir(parents=True, exist_ok=True)
            for name in ("upload.md", "upload_res.json"):
                shutil.copy(page / name, ocr_dir / name)
            md = ocr_dir / "upload.md"
            return md.read_text(encoding="utf-8"), str(md)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                result = job.run_job(Path(tmp) / "upload.png", tmp, "cpu", tts=False, ocr=saved_ocr)
                body = {"stages": result["stages"]}
                note = f"{len(result['stages'].get('problems') or []) or 1} reading(s)"
            except job.JobError as e:
                failed += 1
                body = {"stages": {}, "error": str(e)}
                note = f"FAILED: {e}"
        (out / f"{page.name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  {i:>2}/{len(pages)} {page.name}  {note}", flush=True)
    print(f"{len(pages)} page(s), {failed} failed -> {out}")


if __name__ == "__main__":
    main()
