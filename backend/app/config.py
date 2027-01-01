# @file      config.py
# @brief     Loads simple backend environment settings.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr


class Settings(BaseSettings):
    database_url: str = "sqlite:///./autopm.db"
    dev_auth: bool = True
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    cors_origins: str = "http://localhost:5173"
    document_storage: str = "/app/storage/documents"
    max_document_size_mb: int = 20
    ollama_model: str = "qwen2.5:7b-instruct-q4_K_M"
    ollama_embedding_model: str = "nomic-embed-text:latest"
    openai_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    mistral_api_key: SecretStr = SecretStr("")
    openrouter_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6-luna"
    anthropic_model: str = "claude-haiku-5-5"
    gemini_model: str = "gemini-helium"
    mistral_model: str = "mistral-small-latest"
    openrouter_model: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def local_auth(self) -> bool:
        return not self.dev_auth and not self.oidc_jwks_url


settings = Settings()
