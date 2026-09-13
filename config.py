from pathlib import Path
from starlette.config import Config

# Load .env located in the venv/ folder (where the env file lives)
ENV_FILE = Path(__file__).resolve().parent / "venv" / ".env"

config = Config(ENV_FILE)

# Admin credentials - loaded ONLY from the .env file (no hardcoded fallbacks)
ADMIN_USERNAME = config("ADMIN_USERNAME")
ADMIN_PASSWORD = config("ADMIN_PASSWORD")
ADMIN_EMAIL = config("ADMIN_EMAIL")

# JWT settings - loaded ONLY from the .env file
JWT_SECRET_KEY = config("JWT_SECRET_KEY")
JWT_ALGORITHM = config("JWT_ALGORITHM", default="HS256")
JWT_EXPIRE_MINUTES = config("JWT_EXPIRE_MINUTES", cast=int, default=60)

