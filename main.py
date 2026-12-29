"""Start the bot: python main.py"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import certifi
from dotenv import load_dotenv

# A fresh Windows Server may lack the root certificates Python needs to reach Discord.
# This must be set before discord is imported.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import discord  # noqa: E402

from cardbot.bot import CardBot  # noqa: E402
from cardbot.storage import Storage  # noqa: E402

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("cardbot")


def set_up_logging() -> None:
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(
                log_dir / "cardbot.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            ),
        ],
    )


def main() -> int:
    set_up_logging()
    load_dotenv(ROOT / ".env", encoding="utf-8-sig")
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        log.error("No bot token found. Put it in the .env file as DISCORD_TOKEN=...")
        return 1

    storage = Storage(ROOT / "data")
    try:
        CardBot(storage).run(token, log_handler=None)
    except discord.LoginFailure:
        log.error("Discord rejected the bot token. Check DISCORD_TOKEN in the .env file.")
        return 1
    except OSError as error:
        log.error("Can't reach Discord. Check this computer's internet access. (%s)", error)
        return 1
    except Exception:
        log.exception("The bot stopped because of an unexpected error")
        return 1
    finally:
        storage.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
