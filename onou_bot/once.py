import asyncio
import logging
import os

from dotenv import load_dotenv
from telegram import Bot

from .service import run_check_and_book
from .bot import send_report

load_dotenv()
logging.basicConfig(level=logging.INFO)

async def main():
    token = os.environ["BOT_TOKEN"]
    chat_id = int(os.environ["TELEGRAM_CHAT_ID"])
    async with Bot(token=token) as bot:
        try:
            result = await run_check_and_book()
            await send_report(bot, chat_id, result)
        except Exception as exc:
            logging.exception("ONOU scheduled check failed")
            await bot.send_message(chat_id=chat_id, text=f"تعذّر إكمال فحص ONOU: {str(exc)[:700]}")
            raise

if __name__ == "__main__":
    asyncio.run(main())
