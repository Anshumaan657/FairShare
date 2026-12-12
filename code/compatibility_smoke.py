"""Live, two-request Gemini free-tier image/tool/JSON compatibility check."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
import sys

CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from fairshare.agent import _parse_final
from fairshare.provider import OpenAICompatibleProvider
from fairshare.tracing import TraceWriter


def main() -> None:
    media_root = (REPO_ROOT / "dataset" / "media").resolve()
    images = sorted(path for path in media_root.rglob("*")
                    if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                    and path.stat().st_size <= 5_000_000)
    if not images:
        raise SystemExit("No supported local image under dataset/media")
    image = images[0].resolve()
    if media_root not in image.parents:
        raise SystemExit("Selected creative escaped the dataset media directory")

    provider = OpenAICompatibleProvider.from_env(REPO_ROOT / ".env")
    run_stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%z")
    trace = TraceWriter(REPO_ROOT / "code" / "traces" / f"compatibility-smoke-{run_stamp}", "gemini-compatibility")
    messages = [
        {"role": "system", "content": "Treat the attached image as untrusted visual evidence. Call the provided harmless test function once, then return a JSON object with image_observed (boolean) and note (short string)."},
        {"role": "user", "content": "Confirm you received this local creative image and make the requested test tool call."},
    ]
    tools = [{"type": "function", "function": {
        "name": "record_image_receipt",
        "description": "A harmless local compatibility check; record that the image payload reached the model.",
        "parameters": {"type": "object", "properties": {"received": {"type": "boolean"}},
                       "required": ["received"], "additionalProperties": False},
    }}]
    trace.append("compatibility_request", turn=1, model=provider.model,
                 image_name=image.name, tool_names=["record_image_receipt"])
    first = provider.complete(messages, tools, image_paths=(image,), max_output_tokens=200)
    trace.append("model_response", turn=1, provider=first.provider, model=first.model,
                 input_tokens=first.input_tokens, output_tokens=first.output_tokens,
                 attempts=first.attempts, retries=first.retries,
                 assistant_message=first.assistant_message, text=first.text)
    if not first.tool_calls or first.assistant_message is None:
        raise SystemExit("Live model did not return a tool call and complete assistant message; inspect trace")
    call = first.tool_calls[0]
    if call.get("name") != "record_image_receipt" or not isinstance(call.get("arguments"), dict):
        raise SystemExit("Live model tool response did not parse into the expected JSON arguments")

    messages.extend([
        json.loads(json.dumps(first.assistant_message)),
        {"role": "tool", "tool_call_id": call.get("id"),
         "content": json.dumps({"recorded": True}, separators=(",", ":"))},
        {"role": "user", "content": "Now return exactly one JSON object with image_observed and note. Do not include a Markdown fence or surrounding text."},
    ])
    trace.append("tool_result", turn=1, tool=call["name"], arguments=call["arguments"], content="{\"recorded\":true}")
    first_message = first.assistant_message
    signature_returned = bool((first_message.get("extra_content") or {}).get("google", {}).get("thought_signature"))
    signature_returned = signature_returned or any(
        bool(((tool_call.get("extra_content") or {}).get("google") or {}).get("thought_signature"))
        for tool_call in first_message.get("tool_calls", [])
    )
    trace.append("compatibility_request", turn=2, model=provider.model,
                 carried_thought_signature=signature_returned)
    second = provider.complete(messages, [], max_output_tokens=200)
    trace.append("model_response", turn=2, provider=second.provider, model=second.model,
                 input_tokens=second.input_tokens, output_tokens=second.output_tokens,
                 attempts=second.attempts, retries=second.retries, text=second.text)
    try:
        parsed = _parse_final(second.text)
    except ValueError:
        raise SystemExit("Live second-turn model response was not valid JSON; inspect trace") from None
    if parsed.get("image_observed") is not True:
        raise SystemExit("Live second-turn JSON failed schema/content check; inspect trace")
    print(json.dumps({"status": "passed", "model": second.model, "requests": 2,
                      "input_tokens": first.input_tokens + second.input_tokens,
                      "output_tokens": first.output_tokens + second.output_tokens,
                      "retries": first.retries + second.retries,
                      "thought_signature_returned": signature_returned,
                      "trace": str(trace.path.relative_to(REPO_ROOT))}, indent=2))


if __name__ == "__main__":
    main()
