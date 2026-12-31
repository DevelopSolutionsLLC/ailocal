"""Let one Splash server at a time hold its model in memory.

Each Splash server holds one 35B model and knows nothing of the other. Both
loaded left 12% of a 64 GB Mac free, and two that work at once slow each other
down (#275, incoai/splash#370). So before a request goes to one server, the
others are asked to free their weights. That takes no time, a server refuses it
while it answers, and it keeps its prompt cache.

The servers are asked again for every request, so a restart, an idle release or
a client that uses a port directly needs no tracking. This is a deployment hook
because the follow-up of a web search and /health pass no pre-call hook, and a
client that leaves while it waits must not free the other model.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx
import litellm
from litellm.integrations.custom_logger import CustomLogger
from litellm.types.utils import CallTypes

log = logging.getLogger("ailocal.model_room")

#: Below the 300 s after which OpenCode gives up on a request.
WAIT_S = 240.0
#: Splash is busy only once a request has reached it: at most 0.16 s after the
#: start of a 27 MB upload (M5 Max, 2026-12-31).
SENT_S = 2.0
PAUSE_S = 0.5


def servers() -> dict[str, str]:
    """Return the configured Splash addresses, each with an alias it serves."""
    from litellm.proxy import proxy_server
    found: dict[str, str] = {}
    for entry in getattr(proxy_server.llm_router, "model_list", None) or []:
        params = entry["litellm_params"]
        if str(params.get("model", "")).startswith("custom_openai/") and params.get("api_base"):
            found.setdefault(params["api_base"], entry["model_name"])
    return found


class ModelRoom(CustomLogger):
    def __init__(self) -> None:
        super().__init__()
        self._turn = asyncio.Lock()
        self._sent: dict[str, float] = {}
        self._client: httpx.AsyncClient | None = None

    async def _held(self, base: str, key: object) -> str | None:
        """Ask a server to free its weights; return why it cannot, or None."""
        if time.monotonic() - self._sent.get(base, -SENT_S) < SENT_S:
            return "is still answering"
        self._client = client = self._client or httpx.AsyncClient(timeout=10, trust_env=False)
        try:
            reply = await client.post(f"{base}/memory/release", json={},
                                      headers={"Authorization": f"Bearer {key}"})
        except httpx.ConnectError:
            return None         # No server, so nothing in memory.
        except httpx.TransportError as error:
            log.warning("model_room: %s did not answer a release: %r", base, error)
            return "does not respond"
        if reply.status_code in (401, 403):
            raise RuntimeError(f"{base} refused SPLASH_API_KEY; run ailocal start")
        # 409 and 503 are a busy, loading or recovering engine; 500 a dead one.
        return "is still answering" if reply.status_code in (409, 503) else None

    async def async_pre_call_deployment_hook(self, kwargs: dict[str, Any], call_type: CallTypes | None) -> None:
        base, known = kwargs.get("api_base"), servers()
        if call_type not in (CallTypes.acompletion, CallTypes.atext_completion) or base not in known:
            return
        end = time.monotonic() + WAIT_S     # The wait for a turn counts too.
        async with self._turn:
            for other, alias in known.items():
                while other != base and (why := await self._held(other, kwargs.get("api_key"))):
                    if time.monotonic() > end:
                        raise litellm.ServiceUnavailableError(
                            f"{alias} {why}, and only one of the two models fits in memory. "
                            f"{known[base]} can start when it has finished: try again then.",
                            llm_provider="custom_openai", model=str(kwargs.get("model")))
                    await asyncio.sleep(PAUSE_S)
            self._sent[base] = time.monotonic()


proxy_handler_instance = ModelRoom()
