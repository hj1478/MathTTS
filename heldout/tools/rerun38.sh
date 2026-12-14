#!/bin/bash
# Held-out pages on PaddleOCR 3.8.0 with the current code, then the judge on both sets. One step at a time.
cd "$(dirname "$0")/../.."
cap() { log="$1"; shift; venv/bin/python heldout/tools/capped.py --cap-gb 4 --log "$log" -- "$@" > /dev/null 2>&1; echo "$log exit $?"; }
MATHTTS_METER=1 venv/bin/modal deploy backend/modal_app.py > heldout/logs/modal_deploy_paddle38_b.txt 2>&1; echo "deploy exit $?"
cap heldout/logs/paddle38_heldout3_pipeline.log venv/bin/python scripts/meter_modal.py run --run heldout3 --pass warm --limit 21 --url https://joshuayoomin--mathtts-meter.us-east.modal.run
venv/bin/modal app stop mathtts-meter --yes > /dev/null 2>&1; echo "stop exit $?"
cap work/metering/modal3/grade.log venv/bin/python scripts/grade_readings.py grade --run modal3
cap heldout/logs/judge_heldout3.log venv/bin/python scripts/grade_readings.py grade --run heldout3 --limit 21 --grading judge
