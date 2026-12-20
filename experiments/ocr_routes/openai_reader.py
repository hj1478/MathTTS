import base64
import os

import openai

from experiments.ocr_routes.hosted import Declined

MODEL = "gpt-6-luna"
SECONDS_PER_CALL = 60
RETRIES = 4
REASONING = "low"
ROOM_FOR_REASONING = 1024


def reader(model=MODEL):
    client = openai.OpenAI(timeout=SECONDS_PER_CALL, max_retries=RETRIES)
    reasoning = os.environ.get("MATHTTS_OCR_REASONING", REASONING)

    def read(image, media_type, system, task, max_tokens):
        picture = f"data:{media_type};base64,{base64.standard_b64encode(image).decode('ascii')}"
        reply = client.chat.completions.create(
            model=model, max_completion_tokens=max_tokens + ROOM_FOR_REASONING,
            **({"reasoning_effort": reasoning} if reasoning else {}),
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": [
                          {"type": "image_url", "image_url": {"url": picture}},
                          {"type": "text", "text": task}]}])
        choice = reply.choices[0]
        if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
            raise Declined(f"{model} declined to read a block")
        return choice.message.content or "", {
            "model_served": reply.model,
            "stop_reason": "max_tokens" if choice.finish_reason == "length" else choice.finish_reason,
            "input_tokens": reply.usage.prompt_tokens,
            "output_tokens": reply.usage.completion_tokens}

    return read
