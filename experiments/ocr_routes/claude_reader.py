import base64
import os

import anthropic

from experiments.ocr_routes.hosted import Declined

MODEL = "claude-haiku-5-5"
SECONDS_PER_CALL = 60
RETRIES = 4


def reader(model=MODEL):
    key = os.environ.get("CLAUDE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(timeout=SECONDS_PER_CALL, max_retries=RETRIES,
                                 **({"api_key": key} if key else {}))

    def read(image, media_type, system, task, max_tokens):
        message = client.messages.create(
            model=model, max_tokens=max_tokens, system=system,
            thinking={"type": "disabled"}, output_config={"effort": "low"},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                             "data": base64.standard_b64encode(image).decode("ascii")}},
                {"type": "text", "text": task}]}])
        if message.stop_reason == "refusal":
            raise Declined(f"{model} declined to read a block")
        text = "".join(block.text for block in message.content if block.type == "text")
        return text, {"model_served": message.model, "stop_reason": message.stop_reason,
                      "input_tokens": message.usage.input_tokens,
                      "output_tokens": message.usage.output_tokens}

    return read
