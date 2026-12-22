from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_ENV: str = "development"

    DATABASE_URL: str = "mysql+asyncmy://app_user:password@mysql:3306/buzzer"
    REDIS_URL: str = "redis://redis:6379/0"

    JWT_PRIVATE_KEY: str = ""
    JWT_PUBLIC_KEY: str = ""

    CORS_ORIGINS: str = (
        "http://localhost:8080,http://localhost:8000,http://localhost:5173"
    )
    MAX_ROOMS: int = 50

    # Images (T8, docs/plans/image-support.md §7): the raw upload limit (before
    # decoding), the stored limit (after re-encoding) and the per-course library quota.
    IMAGE_MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024
    IMAGE_MAX_BYTES: int = 2 * 1024 * 1024
    IMAGE_COURSE_QUOTA_BYTES: int = 200 * 1024 * 1024

    FRONTEND_URL: str = "http://localhost:8080"

    # AI quiz authoring (docs/plans/ai-quiz-authoring.md). LLM_PROVIDER selects the
    # provider: "mock" (deterministic, free, no network) or "vertex" (Gemini on
    # Google Cloud Vertex AI, signed in with Application Default Credentials, no API
    # key). "vertex" with an empty GOOGLE_CLOUD_PROJECT falls back to "mock" at startup.
    AI_AUTHORING_ENABLED: bool = True
    LLM_PROVIDER: str = "mock"
    GOOGLE_CLOUD_PROJECT: str = ""
    GOOGLE_CLOUD_LOCATION: str = "global"
    LLM_MODEL: str = "gemini-3.5-flash-lite"
    AI_MAX_INPUT_CHARS: int = 60000
    AI_MAX_UPLOAD_BYTES: int = 5 * 1024 * 1024
    AI_MAX_PDF_PAGES: int = 100
    AI_MAX_QUESTIONS: int = 30
    AI_REQUESTS_PER_USER_PER_HOUR: int = 20
    AI_MAX_CONCURRENT_GENERATIONS: int = 3
    AI_REQUEST_TIMEOUT_SECONDS: int = 60
    # Price assumption for the cost *estimate* (USD per million tokens); thinking
    # tokens bill as output.
    AI_COST_PER_M_INPUT_USD: float = 0.30
    AI_COST_PER_M_OUTPUT_USD: float = 2.50

    # Bootstrap — set once to create the first admin; ignored once an admin exists
    ADMIN_USERNAME: str = ""
    ADMIN_PASSWORD: str = ""

    # Stress testing — set to a long random secret to enable rate-limit bypass and
    # verbose logging. Remove from Portainer when not actively stress-testing.
    STRESS_TEST_KEY: str = ""

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",")]

    @property
    def is_development(self) -> bool:
        return self.APP_ENV == "development"

    @property
    def is_stress_test_mode(self) -> bool:
        return bool(self.STRESS_TEST_KEY)


settings = Settings()
