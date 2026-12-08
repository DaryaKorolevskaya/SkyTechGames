from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Все настройки сервиса. Значения берутся из переменных окружения / .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- База данных ---
    database_url: str = "postgresql+asyncpg://games:games@db:5432/games"

    # --- Доступ ---
    admin_token: str = ""  # если задан, POST /api/crawl/run требует заголовок X-Admin-Token

    # --- Обход ---
    timezone: str = "Europe/Moscow"  # граница "нового дня"
    crawl_enabled: bool = True
    crawl_on_startup: bool = True  # первый обход сразу после старта
    crawl_interval_minutes: int = 60
    crawl_batch_size: int = 20
    crawl_max_browse_pages_per_run: int = 5
    reviews_per_sentiment: int = 10  # по 10 позитивных / смешанных / негативных
    similar_games_limit: int = 5

    # --- Metacritic ---
    mc_base_url: str = "https://www.metacritic.com"
    mc_user_agent: str = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    mc_request_delay_sec: float = 1.5  # пауза между запросами к сайту
    mc_timeout_sec: float = 30
    mc_max_retries: int = 3

    # --- LLM (любой OpenAI-совместимый провайдер) ---
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    llm_temperature: float = 0.2
    llm_timeout_sec: float = 60
    llm_max_retries: int = 3
    llm_max_review_chars: int = 500  # обрезка текста одного отзыва в промпте


@lru_cache
def get_settings() -> Settings:
    return Settings()
