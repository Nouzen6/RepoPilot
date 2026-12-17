from pathlib import Path

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    postgres_host: str = Field(default="127.0.0.1", min_length=1)
    postgres_host_port: int = Field(ge=1, le=65535)
    postgres_db: str = Field(default="repopilot", min_length=1)
    postgres_user: str = Field(default="repopilot", min_length=1)
    postgres_password: SecretStr = Field(min_length=1)

    @field_validator("postgres_password")
    @classmethod
    def password_must_not_be_blank(cls, password: SecretStr) -> SecretStr:
        if not password.get_secret_value().strip():
            raise ValueError("Database password must not be blank")
        return password


def get_settings() -> Settings:
    """Load database settings and report errors without their input values."""
    try:
        return Settings()
    except ValidationError as error:
        details = ", ".join(
            f"{'.'.join(map(str, issue['loc']))} ({issue['type']})"
            for issue in error.errors(
                include_input=False, include_context=False, include_url=False
            )
        )
    except SettingsError:
        details = "unable to read environment settings"
    raise SettingsError(f"Invalid database settings: {details}")
