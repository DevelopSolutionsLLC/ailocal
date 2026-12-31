"""Refuse a request body that switches provider or supplies a credential.

LiteLLM 1.113.0 merges body fields over a deployment's parameters, so a key
holder could send `custom_llm_provider: "sap"` with a JSON `api_key` and make
the proxy POST to any URL it names and return the reply (GHSA-xxg4-3v2c-w2vc,
#208). No ailocal client sends either field: the generated config names each
route's provider and its key, if it has one. Retain the guard until the
upstream rejection is verified through every supported client path.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

REFUSED = ("custom_llm_provider", "api_key")


class RequestGuard(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict: Any, cache: Any, data: object,
                                  call_type: str) -> object:
        named = [k for k in REFUSED if isinstance(data, dict) and k in data]
        if named:
            raise HTTPException(status_code=400, detail={
                "error": f"request field {', '.join(named)} is not accepted: routes are fixed "
                         "by the proxy configuration (ailocal#208)"})
        return data


proxy_handler_instance = RequestGuard()
