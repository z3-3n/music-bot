import os

from dotenv import load_dotenv

# Load local values before exposing configuration constants; production may inject them.
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_IDS = {int(x) for x in os.getenv("OWNER_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DB_PATH = os.getenv("DB_PATH", "zina.sqlite3")
AR_PREFIXES = (".", "!")
