from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    HOST: str = "127.0.0.1"
    PORT: int = 8300
    REDIS_URL: str = "redis://127.0.0.1:6379/2"
    # Level logging global (app.*); invalid -> INFO di app/logging_config.py.
    LOG_LEVEL: str = "INFO"

    API_KEY: str = ""
    ALLOWED_ORIGINS: str = "https://mira.muaraai.com,https://ubsi-api.muaraai.com"
    WEB_BASE_URL: str = "https://mira.muaraai.com"
    TRUSTED_PROXIES: str = "127.0.0.1"
    ROOT_PATH: str = ""

    # Session Login BSI (Redis-backed, sliding 7 hari)
    SESSION_COOKIE_DOMAIN: str = ""
    SQLITE_DB_PATH: str = "data/ubsi.db"
    # PWA Web Push (VAPID / RFC 8291-8292) — generate via scripts/generate_vapid_keys.py
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_CLAIM_EMAIL: str = "admin@muaraai.com"
    # Password default kampus yang diingatkan untuk segera diganti (dipisahkan koma)
    CAMPUS_DEFAULT_PASSWORDS: str = ""
    # Saklar SIAKAD: False = seluruh endpoint SIAKAD balas 503 + CTA ke situs kampus.
    SIAKAD_ENABLED: bool = False
    SIAKAD_CTA_URL: str = "https://students.bsi.ac.id"
    # Saklar BSI.ID E-KTM (beta global, read-only). False = endpoint 503 + UI tersembunyi.
    BSIID_ENABLED: bool = False
    BSIID_BASE_URL: str = "https://ektm.my.id/ubsi/"
    BSIID_WEBVIEW_UA: str = (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Version/4.0 Chrome/124.0.0.0 Mobile Safari/537.36"
    )
    BSIID_TTL: int = 600
    BSIID_NOTIFY_INTERVAL: int = 21600
    # Maintenance mode: blokir semua API/dashboard kecuali NIM di whitelist.
    MAINTENANCE_MODE: bool = False
    MAINTENANCE_MESSAGE: str = "Mohon maaf, Mira untuk saat ini sedang maintenance."
    MAINTENANCE_REASON: str = (
        "Pihak BSI mengubah CAPTCHA MyBest/SIAKAD dan sedang kami perbaiki, "
        "jadi Mira belum bisa dipakai."
    )
    # NIM yang tetap boleh login/dashboard saat maintenance (dipisah koma).
    MAINTENANCE_WHITELIST_NIMS: str = ""
    # Scraper Proxy Configuration (Opsional - Single Proxy / Rotating Pool)
    SCRAPER_PROXY: str = ""
    SCRAPER_PROXY_POOL: str = ""

    TTL_DEFAULT: int = 60
    TTL_SCHEDULE: int = 7200
    TTL_GRADES: int = 1800
    TTL_ASSIGNMENTS: int = 600
    TTL_PRESENCE: int = 3
    TTL_NEWS: int = 900
    TTL_LIBRARY: int = 3600

    NEWS_WEBHOOK_URL: str = ""
    NEWS_WEBHOOK_INTERVAL: int = 600  # seconds (10 min)
    REALTIME_NOTIFY_INTERVAL: int = 60  # kelas segera mulai + pengingat absen (detik)
    DISCORD_WEBHOOK_URL: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""

    @field_validator("WEB_BASE_URL", mode="before")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/") if isinstance(v, str) else v

    # Supabase Social v3
    SUPABASE_URL: str = "https://duzehjktvbuqczjubshy.supabase.co"
    SUPABASE_SERVICE_ROLE_KEY: str | None = None
    SUPABASE_ANON_KEY: str | None = None
    # Wire protocol Postgres (Session pooler). Diisi di produksi -> social 100% ke Supabase;
    # dikosongkan (lokal/test) -> fallback SQLite offline.
    SUPABASE_DB_URL: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

settings = Settings()
