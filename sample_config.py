import os

from dotenv import load_dotenv

# Load the first env file that exists. Priority:
#   config.env   (your filled copy — recommended)
#   .env
#   sample.env   (the template, if you filled it in place)
#   sample_config.env (fallback with dummy values)
_ENV_CANDIDATES = ("config.env", ".env", "sample.env", "sample_config.env")

load_dotenv(
    next((f for f in _ENV_CANDIDATES if os.path.isfile(f)), "sample_config.env")
)

def _get_int(key, default=0):
    val = os.environ.get(key)
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        return default

BOT_TOKEN = os.environ.get("BOT_TOKEN")
API_ID = _get_int("API_ID")
SESSION_STRING = os.environ.get("SESSION_STRING", "")
API_HASH = os.environ.get("API_HASH")
USERBOT_PREFIX = os.environ.get("USERBOT_PREFIX", "\\")
PHONE_NUMBER = os.environ.get("PHONE_NUMBER")
SUDO_USERS_ID = [
    int(x) for x in os.environ.get("SUDO_USERS_ID", "").split() if x.isdigit() or (x.startswith("-") and x[1:].isdigit())
]
LOG_GROUP_ID = _get_int("LOG_GROUP_ID")
GBAN_LOG_GROUP_ID = _get_int("GBAN_LOG_GROUP_ID")
MESSAGE_DUMP_CHAT = _get_int("MESSAGE_DUMP_CHAT")
WELCOME_DELAY_KICK_SEC = _get_int("WELCOME_DELAY_KICK_SEC", 600)
MONGO_URL = os.environ.get("MONGO_URL")
ARQ_API_KEY = os.environ.get("ARQ_API_KEY")
ARQ_API_URL = os.environ.get("ARQ_API_URL", "https://arq.hamker.dev")
LOG_MENTIONS = os.environ.get("LOG_MENTIONS", "True").lower() in ["true", "1"]
RSS_DELAY = _get_int("RSS_DELAY", 300)
PM_PERMIT = os.environ.get("PM_PERMIT", "True").lower() in ["true", "1"]
APPROVED_CHATS_ONLY = os.environ.get(
    "APPROVED_CHATS_ONLY", "False"
).lower() in ["true", "1"]
