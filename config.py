import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_ID = int(os.getenv("API_ID", "0") or 0)
API_HASH = os.getenv("API_HASH", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7058712225") or 7058712225)

GEMINI_KEYS = [
    k.strip()
    for k in os.getenv("GEMINI_API_KEYS", "").replace("\n", ",").split(",")
    if k.strip()
]
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

MONGO_URI = os.getenv("MONGO_URI", "")
DATA_DIR = os.getenv("DATA_DIR", "data")
PORT = int(os.getenv("PORT", "10000") or 10000)
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "6") or 6)

SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are a friendly, helpful assistant replying to private Telegram messages "
    "on behalf of the account owner. Keep replies short, natural and polite "
    "(1-4 sentences). Plain text only, no markdown. Never invent facts about the "
    "owner. If someone sincerely asks whether you are a bot or an AI, say honestly "
    "that you are an AI assistant.",
)
