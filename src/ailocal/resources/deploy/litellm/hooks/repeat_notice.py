"""Tell a model when a tool call it repeats keeps returning the same result.

Qwen4 at 3 bits can run one call, or a short cycle of calls, until the client
stops it (#272). From MIN_RUNS equal runs on, the request to Ollama, where all
three client protocols have one shape, carries the first run and the last one,
marked with the count: a model that sees more equal steps ignores the notice.
Fewer runs go out as they are, since a wait for a job or a check that the user
wants several times also repeats a call (#278). A step whose text was not said
before stays. Nothing is stored. While a loop runs, the prompt cache holds up to
its first run; after it, later turns send the same bytes again.
Scope: backends the registry's `repeat_notice` names.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator, Sequence
from types import ModuleType
from typing import Any, NamedTuple

from litellm.integrations.custom_logger import CustomLogger

log = logging.getLogger("ailocal.repeat_notice")

#: The wording is part of the measurement in registry.yaml; measure a change.
NOTICE = ("\n\n[Notice: this exact call has now run {count} times and returned the same result each "
          "time. If the result says that work is still running, or you were asked for this many runs, "
          "keep calling it until that is done. If not, running it again gives no new information: use "
          "the result you have, take a different step, or finish and report.]")
MIN_RUNS = 20
PATCH_MARKER = "_ailocal_repeat_notice"

#: OpenCode sends this for an old result; different results then look equal.
CLEARED = "[Old tool result content cleared]"


def _load_registry_module() -> ModuleType:
    """Import sibling capability_registry.py by path; hooks are off sys.path."""
    import importlib.util
    import sys as _sys
    if "capability_registry" in _sys.modules:
        return _sys.modules["capability_registry"]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capability_registry.py")
    spec = importlib.util.spec_from_file_location("capability_registry", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    _sys.modules["capability_registry"] = module
    spec.loader.exec_module(module)
    return module


class _Step(NamedTuple):
    """One answered turn: its calls, their results and what was said."""
    key: str
    first: int
    last: int
    said: set[str]
    cleared: bool


def _steps(messages: Sequence[dict[str, Any]]) -> Iterator[_Step | None]:
    """Yield each answered turn in order, and None for a user message.

    Call ids differ on every run, so the key leaves them out.
    """
    calls: list[Any] = []
    results: list[Any] = []
    said: set[str] = set()
    end: dict[str, Any] = {"role": "end"}
    first = 0
    for index, message in enumerate([*messages, end]):
        if message.get("role") == "tool":
            results.append({k: v for k, v in message.items() if k not in ("id", "tool_call_id")})
            continue
        if calls and results:
            yield _Step(json.dumps([calls, results], sort_keys=True, default=str), first, index - 1, said,
                        any(r.get("content") == CLEARED for r in results))
        if results or message.get("role") == "user":
            calls, results = [], []
        if message.get("role") == "user":
            yield None
        if not calls:
            first, said = index, set()
        calls = calls + [c.get("function") for c in message.get("tool_calls") or []]
        said |= {str(message[k]) for k in ("content", "thinking") if message.get(k)}


def with_repeat_notice(messages: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Return the messages to send, and the last step's runs if it is marked.

    A step repeats when its calls and results equal an earlier step's and no
    step since then was new, so a test run again after an edit does not count.
    Once one of the repeats in a row is run MIN_RUNS, only the last of them is
    sent, marked; the first run stays.
    """
    out: list[dict[str, Any] | None] = list(messages)
    runs: dict[str, tuple[int, int]] = {}
    said: set[str] = set()
    held: list[tuple[_Step, int, bool]] = []    # repeats in a row, runs, old text
    new = 0

    def close() -> int:
        """Shorten the repeats in a row; return the last one's runs."""
        if max((count for _, count, _ in held), default=0) < MIN_RUNS:
            held.clear()
            return 0
        for step, count, old_text in held:
            if old_text and step is not held[-1][0]:
                out[step.first:step.last + 1] = [None] * (step.last + 1 - step.first)
            else:
                text = messages[step.last]["content"]
                out[step.last] = {**messages[step.last], "content": text + NOTICE.format(count=count)}
        count = held[-1][1]
        held.clear()
        return count

    for step in _steps(messages):
        if step is None:
            close()
            runs = {}
            continue
        seen, count = runs.get(step.key, (0, 0))
        new += not count or step.cleared
        count = count + 1 if seen == new else 1
        runs[step.key] = new, count
        old_text = step.said <= said
        said |= step.said
        if count == 1 or not isinstance(messages[step.last].get("content"), str):
            close()
        else:
            held.append((step, count, old_text))
    marked = close()
    return [m for m in out if m is not None], marked


def apply_repeat_notice() -> str:
    """Wrap the Ollama request transform once; return a short status string."""
    try:
        from litellm.llms.ollama.chat.transformation import OllamaChatConfig
        registry = _load_registry_module().Registry()
    except Exception as exc:  # noqa: BLE001 - a missing notice never stops the proxy
        return f"skipped: {exc}"
    target = getattr(OllamaChatConfig, "transform_request", None)
    if target is None:
        return "skipped: transform_request absent (upstream refactor?)"
    if getattr(target, PATCH_MARKER, False):
        return "already patched"

    def patched(self: object, model: str, messages: Sequence[object],
                *args: object, **kwargs: object) -> object:
        request = target(self, model, messages, *args, **kwargs)
        try:
            if registry.gets_repeat_notice(model) and isinstance(request, dict):
                request["messages"], count = with_repeat_notice(request["messages"])
                if count:
                    log.warning("repeat_notice: %s ran the same call %d times with the same result", model, count)
        except Exception as exc:  # noqa: BLE001 - never fail a request over a notice
            log.warning("repeat_notice: not applied (%s)", exc)
        return request

    setattr(patched, PATCH_MARKER, True)
    patched.__doc__ = (target.__doc__ or "") + "\n\n[ailocal] adds a notice to a repeated tool result."
    OllamaChatConfig.transform_request = patched
    return "patched"


class RepeatNotice(CustomLogger):
    """Registration vehicle only: a callbacks entry is what triggers import."""


STATUS = apply_repeat_notice()
print(f"repeat_notice: {STATUS}", flush=True)

proxy_handler_instance = RepeatNotice()
