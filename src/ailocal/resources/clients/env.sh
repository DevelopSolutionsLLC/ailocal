#!/usr/bin/env bash
# Manual opt-in: point this whole shell's OpenAI/Anthropic SDK env at LiteLLM.
# Redirects plain `claude`/`codex` too; claude-local/codex-local are scoped.

STATE_ENV="${AILOCAL_STATE:-${XDG_STATE_HOME:-$HOME/.local/state}/ailocal}/env"
USER_ENV="${AILOCAL_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/ailocal}/.env.local"

# Resolve and validate the local endpoint before reading the saved credential.
_port="${AILOCAL_LITELLM_PORT:-4000}"
if [[ ! "$_port" =~ ^[0-9]{1,5}$ ]] || (( 10#$_port < 1 || 10#$_port > 65535 )); then
  echo "Invalid local LiteLLM port" >&2
  return 1 2>/dev/null || exit 1
fi
AILOCAL_BASE_URL_VAL="http://127.0.0.1:$_port"
_override="${AILOCAL_PROXY:-}"
if [ -n "$_override" ] && [ "$_override" != "$AILOCAL_BASE_URL_VAL" ]; then
  echo "Local proxy must match $AILOCAL_BASE_URL_VAL; use client-only installation for remote endpoints" >&2
  return 1 2>/dev/null || exit 1
fi
if [ -f "$USER_ENV" ]; then
  _override=$(grep '^AILOCAL_BASE_URL=' "$USER_ENV" | cut -d= -f2-)
  if [ -n "$_override" ] && [ "$_override" != "$AILOCAL_BASE_URL_VAL" ]; then
    echo "Local base URL must match $AILOCAL_BASE_URL_VAL" >&2
    return 1 2>/dev/null || exit 1
  fi
fi
unset _override _port
if [ ! -f "$STATE_ENV" ]; then
  echo "⚠  No ailocal environment at $STATE_ENV"
  echo "   Run: ailocal install"
  return 1 2>/dev/null || exit 1
fi
LITELLM_KEY=$(grep '^LITELLM_MASTER_KEY=' "$STATE_ENV" | cut -d= -f2-)

if [ -z "$LITELLM_KEY" ]; then
  echo "⚠  No API key found — run ailocal clients to generate one"
  return 1 2>/dev/null || exit 1
fi

export AILOCAL_BASE_URL="$AILOCAL_BASE_URL_VAL"
export NO_PROXY="${NO_PROXY:+$NO_PROXY,}127.0.0.1,localhost" no_proxy="${no_proxy:+$no_proxy,}127.0.0.1,localhost"

# Ollama MLX backend on Apple Silicon (32GB+).
export OLLAMA_USE_MLX=1

export OPENAI_API_KEY="$LITELLM_KEY"
export OPENAI_BASE_URL="${AILOCAL_BASE_URL}/v1"

export ANTHROPIC_BASE_URL="${AILOCAL_BASE_URL}"
export ANTHROPIC_API_KEY="$LITELLM_KEY"

echo "✓ ailocal: routing AI requests to ${AILOCAL_BASE_URL} (this shell session only)"
echo "  OpenAI:    OPENAI_BASE_URL=${OPENAI_BASE_URL}  OPENAI_API_KEY=<set>"
echo "  Anthropic: ANTHROPIC_BASE_URL=${ANTHROPIC_BASE_URL}  ANTHROPIC_API_KEY=<set>"
echo ""
echo "  Verify LiteLLM is running: curl ${AILOCAL_BASE_URL}/health/liveliness"
