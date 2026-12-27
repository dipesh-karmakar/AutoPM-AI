# @file      ollama_service.py
# @brief     Lists local Ollama models and imports GGUF model files.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import hashlib
import re
import shlex
import uuid

import httpx
from fastapi import UploadFile

from app.config import settings


OLLAMA_URL = "http://ollama:11434"
MAX_MODEL_SIZE = 12 * 1024 * 1024 * 1024


def installed_models() -> list[dict]:
    response = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=10, trust_env=False)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("models"), list):
        raise ValueError("Invalid Ollama model list")
    for model in result["models"]:
        if not isinstance(model, dict) or not isinstance(model.get("name"), str):
            raise ValueError("Invalid Ollama model entry")
    return result["models"]


def model_name(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def list_models() -> list[dict]:
    embedding_model = model_name(settings.ollama_embedding_model)
    return [
        {"name": model["name"], "size": model.get("size", 0)}
        for model in installed_models()
        if model_name(model["name"]) != embedding_model
    ]


def embedding_model_digest() -> str:
    expected = model_name(settings.ollama_embedding_model)
    for model in installed_models():
        if model_name(model["name"]) == expected:
            digest = model.get("digest")
            if not isinstance(digest, str) or not digest:
                raise ValueError("Ollama did not provide the embedding model digest")
            return f"{expected}@{digest}"
    raise ValueError(f"Embedding model {expected} is not installed")


def unload_model(model: str) -> None:
    response = httpx.post(
        f"{OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": 0, "stream": False},
        timeout=30, trust_env=False,
    )
    response.raise_for_status()
    response = httpx.get(f"{OLLAMA_URL}/api/ps", timeout=10, trust_env=False)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("models"), list):
        raise ValueError("Invalid Ollama running model list")
    for item in result["models"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("Invalid Ollama running model entry")
        if model_name(item["name"]) == model_name(model):
            raise ValueError("Ollama still reports the model as loaded")


def import_model(file: UploadFile, template_model: str) -> str:
    if not file.filename or not file.filename.lower().endswith(".gguf"):
        raise ValueError("Select a single GGUF model file")
    if file.size is None or file.size == 0 or file.size > MAX_MODEL_SIZE:
        raise ValueError("Model file must be between 1 byte and 12 GiB")
    if file.file.read(4) != b"GGUF":
        raise ValueError("The selected file is not a GGUF model")
    file.file.seek(0)

    if template_model not in [model["name"] for model in list_models()]:
        raise ValueError("Choose an installed model from the same family as the GGUF file")
    response = httpx.post(
        f"{OLLAMA_URL}/api/show", json={"model": template_model}, timeout=10, trust_env=False
    )
    response.raise_for_status()
    model_info = response.json()
    if not isinstance(model_info, dict):
        raise ValueError("Could not read the selected model's chat template")
    template = model_info.get("template")
    if not isinstance(template, str) or not template.strip() or template.strip() == "{{ .Prompt }}":
        raise ValueError("The selected model does not have a usable chat template")
    parameters = model_info.get("parameters") or ""
    if not isinstance(parameters, str):
        raise ValueError("Could not read the selected model's parameters")
    stops = []
    for line in parameters.splitlines():
        parts = shlex.split(line)
        if len(parts) == 2 and parts[0] == "stop":
            stops.append(parts[1])

    digest = hashlib.sha256()
    while chunk := file.file.read(1024 * 1024):
        digest.update(chunk)
    file.file.seek(0)
    checksum = f"sha256:{digest.hexdigest()}"

    def chunks():
        while chunk := file.file.read(1024 * 1024):
            yield chunk

    base_name = re.sub(r"[^a-z0-9-]+", "-", file.filename[:-5].lower()).strip("-")[:35] or "model"
    model_name = f"import-{base_name}-{uuid.uuid4().hex[:8]}"
    with httpx.Client(timeout=1800, trust_env=False) as client:
        response = client.post(
            f"{OLLAMA_URL}/api/blobs/{checksum}",
            content=chunks(),
            headers={"Content-Length": str(file.size), "Content-Type": "application/octet-stream"},
        )
        response.raise_for_status()
        create_request = {
            "model": model_name,
            "files": {"model.gguf": checksum},
            "template": template,
            "stream": False,
        }
        if stops:
            create_request["parameters"] = {"stop": stops}
        response = client.post(f"{OLLAMA_URL}/api/create", json=create_request)
        if response.status_code == 400:
            raise ValueError("Ollama could not import this GGUF file; check model compatibility and template")
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("status") != "success":
            raise ValueError("Ollama could not import this model")
    return f"{model_name}:latest"
