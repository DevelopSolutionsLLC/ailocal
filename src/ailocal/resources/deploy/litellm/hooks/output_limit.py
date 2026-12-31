"""Hold every request to its role's output limit.

LiteLLM lets a client's `max_tokens` replace the configured one. Ollama always
got the role's `num_predict` as well, but Splash and llama-server obey what
arrives: 200,000 went through, so a loop could hold the GPU for an hour (#282).
A smaller limit from the client counts. This is a deployment hook because only
there is the role known for every alias and request format.
"""
from __future__ import annotations

from typing import Any

from litellm.integrations.custom_logger import CustomLogger
from litellm.types.utils import CallTypes

FIELDS = ("max_tokens", "max_completion_tokens")


class OutputLimit(CustomLogger):
    async def async_pre_call_deployment_hook(self, kwargs: dict[str, Any],
                                             call_type: CallTypes | None) -> dict[str, Any] | None:
        most = (kwargs.get("model_info") or {}).get("max_output_tokens")
        if call_type not in (CallTypes.acompletion, CallTypes.atext_completion) or not most:
            return None
        # LiteLLM merges extra_body into the request last, over all else.
        extra = kwargs.get("extra_body")
        extra = extra if isinstance(extra, dict) else {}
        asked = [body.get(field) for body in (kwargs, extra) for field in FIELDS]
        held = {key: value for key, value in kwargs.items() if key != "max_completion_tokens"}
        if extra:
            held["extra_body"] = {key: value for key, value in extra.items() if key not in FIELDS}
        return {**held, "max_tokens": min([most, *(n for n in asked if isinstance(n, int) and n > 0)])}


proxy_handler_instance = OutputLimit()
