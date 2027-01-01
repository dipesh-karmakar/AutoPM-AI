"""Online model configuration and provider requests."""

import contextvars
import json
import logging
import re
import time
from contextlib import contextmanager

import httpx

from app.ai_operations import post
from app.config import settings
from app.models import ProjectAIProvider


PROVIDERS = {
    "openai": ("ChatGPT / OpenAI", "https://api.openai.com/v1/chat/completions"),
    "anthropic": ("Claude / Anthropic", "https://api.anthropic.com/v1/messages"),
    "gemini": ("Gemini / Google", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
    "mistral": ("Mistral AI", "https://api.mistral.ai/v1/chat/completions"),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1/chat/completions"),
}
logger = logging.getLogger("uvicorn.error")


class OnlineAIError(ValueError):
    pass


def incomplete_response(label: str, reason) -> OnlineAIError:
    messages = {
        "length": "The response reached the model's output token limit.",
        "max_tokens": "The response reached the model's output token limit.",
        "content_filter": "The provider blocked the response.",
        "refusal": "The provider declined to answer.",
        "tool_calls": "The provider returned an unexpected tool request.",
        "function_call": "The provider returned an unexpected tool request.",
    }
    detail = messages.get(reason) if isinstance(reason, str) else None
    return OnlineAIError(f"{label} did not complete the response." + (f" {detail}" if detail else ""))


def anthropic_bad_request_reason(response: httpx.Response) -> str:
    fallback = "Anthropic rejected the request. Check API billing, model access, and request settings."
    try:
        body = response.json()
    except ValueError:
        return fallback
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return fallback
    message = error.get("message")
    message = message[:2048].lower() if isinstance(message, str) else ""
    if error.get("type") == "billing_error" or "credit balance is too low" in message:
        return "Anthropic reports an API billing or credit problem. Check the API account's billing and credits."
    if "max_tokens" in message:
        return "Anthropic rejected the output token setting. Check the selected model and request settings."
    return fallback


def openai_rate_limit_reason(response: httpx.Response) -> str:
    fallback = "Check OpenAI API rate limits, usage limits, and billing."
    try:
        body = response.json()
    except ValueError:
        return fallback
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return fallback
    messages = {
        "credit_balance_exhausted": "The OpenAI API credit balance is exhausted. Check API billing.",
        "organization_usage_limit_exceeded": "The OpenAI organization has reached its API usage limit.",
        "organization_spend_limit_exceeded": "The OpenAI organization has reached its API spending limit.",
        "project_spend_limit_exceeded": "The OpenAI API project has reached its spending limit.",
        "api_key_spend_limit_exceeded": "The OpenAI API key has reached its spending limit.",
        "rate_limit_exceeded": "OpenAI's request or token rate limit was reached. Wait before retrying.",
        "slow_down": "OpenAI is throttling request bursts. Wait before retrying.",
        "rate_limit_error": "OpenAI's request or token rate limit was reached. Wait before retrying.",
        "insufficient_quota": "OpenAI reports an API quota or billing limit. Check API billing and usage limits.",
    }
    code = error.get("code")
    if isinstance(code, str) and code in messages:
        return messages[code]
    error_type = error.get("type")
    return messages.get(error_type, fallback) if isinstance(error_type, str) else fallback


_active_configs = contextvars.ContextVar("online_provider_configs", default=None)


def provider_configs(db=None, project_id=None) -> dict:
    configs = {
        provider: {
            "key": getattr(settings, f"{provider}_api_key").get_secret_value(),
            "model": getattr(settings, f"{provider}_model").strip(),
            "source": "server",
        }
        for provider in PROVIDERS
    }
    if db is not None and project_id is not None and (settings.dev_auth or settings.local_auth):
        for item in db.query(ProjectAIProvider).filter_by(project_id=project_id).all():
            if item.provider in configs:
                configs[item.provider] = {"key": item.api_key, "model": item.model, "source": "project"}
    return configs


def configs_in_use() -> dict:
    configs = _active_configs.get()
    return provider_configs() if configs is None else configs


@contextmanager
def use_provider_configs(configs):
    token = _active_configs.set(configs)
    try:
        yield
    finally:
        _active_configs.reset(token)


def online_models(configs=None) -> list[dict]:
    if configs is None:
        configs = _active_configs.get()
    if configs is None:
        configs = provider_configs()
    models = []
    for provider, (label, _) in PROVIDERS.items():
        key = configs[provider]["key"]
        model = configs[provider]["model"]
        if key and model:
            models.append({"name": f"online/{provider}/{model}", "label": f"{label} · {model}", "online": True})
    return models


def provider_status(configs) -> list[dict]:
    return [{"id": provider, "label": label, "configured": bool(configs[provider]["key"] and configs[provider]["model"]),
             "model": configs[provider]["model"],
             "source": configs[provider]["source"] if configs[provider]["key"] else None,
             "editable": settings.dev_auth or settings.local_auth}
            for provider, (label, _) in PROVIDERS.items()]


def online_completion(system_prompt: str, content: str, model: str, max_tokens: int, schema: dict | None) -> str:
    if model not in {item["name"] for item in online_models()}:
        raise OnlineAIError("The selected online model is not configured.")
    _, provider, model_id = model.split("/", 2)
    label, url = PROVIDERS[provider]
    configs = _active_configs.get()
    if configs is None:
        configs = provider_configs()
    key = configs[provider]["key"]
    if schema is not None:
        system_prompt += "\nReturn only a JSON object matching this schema: " + json.dumps(schema, ensure_ascii=False)
    if provider == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        payload = {
            "model": model_id, "max_tokens": max_tokens, "system": system_prompt,
            "messages": [{"role": "user", "content": content}],
        }
    else:
        headers = {"Authorization": f"Bearer {key}"}
        payload = {
            "model": model_id, "messages": [
                {"role": "system", "content": system_prompt}, {"role": "user", "content": content},
            ],
        }
        payload["max_completion_tokens" if provider == "openai" else "max_tokens"] = max_tokens
        if provider == "openai" and model_id == "gpt-6-luna":
            payload["reasoning_effort"] = "none"
        elif provider == "gemini" and model_id == "gemini-helium":
            payload["reasoning_effort"] = "minimal"
        if schema is not None:
            payload["response_format"] = {"type": "json_object"}
    started = time.monotonic()
    outcome = "interrupted"
    try:
        response = post(url, json=payload, headers=headers, timeout=httpx.Timeout(600, connect=10), trust_env=False)
        outcome = f"HTTP {response.status_code}"
    except httpx.TimeoutException as error:
        outcome = "timed out"
        raise OnlineAIError(f"{label} timed out. Check the provider and try again.") from error
    except httpx.HTTPError as error:
        outcome = "connection failed"
        raise OnlineAIError(f"Could not connect to {label}. Check your network.") from error
    finally:
        logger.info("%s request %s after %.2fs", label, outcome, time.monotonic() - started)
    if response.status_code >= 400:
        if provider == "anthropic" and response.status_code == 400:
            reason = anthropic_bad_request_reason(response)
        elif provider == "mistral" and response.status_code == 402:
            reason = "Check your Mistral organization billing, API credits, plan, and spending limits."
        elif provider == "openrouter" and response.status_code == 402:
            reason = "Check your OpenRouter credits and API key spending limit."
        elif provider == "openrouter" and response.status_code == 404:
            reason = "Check the OpenRouter model ID and its availability to your account."
        elif response.status_code in (401, 403):
            reason = "Check the API key and model access."
        elif provider == "openai" and response.status_code == 429:
            reason = openai_rate_limit_reason(response)
        elif response.status_code == 429:
            reason = "Check the provider's rate limits and billing."
        elif response.status_code == 503:
            reason = "The provider may be temporarily unavailable or overloaded. Check its status and retry later."
        else:
            reason = "Check the model configuration and provider status."
        raise OnlineAIError(f"{label} returned HTTP {response.status_code}. {reason}")
    try:
        result = response.json()
        if not isinstance(result, dict):
            raise OnlineAIError(f"{label} returned an invalid response.")
        if provider == "anthropic":
            if result.get("stop_reason") != "end_turn":
                raise incomplete_response(label, result.get("stop_reason"))
            text = "".join(block["text"] for block in result["content"]
                           if isinstance(block, dict) and block.get("type") == "text")
        else:
            choice = result["choices"][0]
            if not isinstance(choice, dict):
                raise OnlineAIError(f"{label} returned an invalid response.")
            if choice.get("finish_reason") != "stop":
                raise incomplete_response(label, choice.get("finish_reason"))
            text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise OnlineAIError(f"{label} returned an invalid response.") from error
    if not isinstance(text, str) or not text.strip():
        raise OnlineAIError(f"{label} returned an empty response.")
    text = text.strip()
    if schema is not None:
        fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, flags=re.IGNORECASE | re.DOTALL)
        if fenced:
            text = fenced.group(1).strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as error:
            raise OnlineAIError(f"{label} returned invalid JSON. Try again or choose another model.") from error
        if not isinstance(parsed, dict):
            raise OnlineAIError(f"{label} returned an invalid structured response.")
    return text
