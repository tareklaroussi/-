import asyncio
import html
import logging
import os
from datetime import time as clock_time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from .service import run_check_and_book

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("onou-bot")
BOT_TOKEN = os.environ["BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["TELEGRAM_CHAT_ID"])
TZ_NAME = os.getenv("TIMEZONE", "Africa/Algiers")
TZ = ZoneInfo(TZ_NAME)


def authorized(update: Update) -> bool:
    return bool(update.effective_chat and update.effective_chat.id == ALLOWED_CHAT_ID)


async def send_report(bot, chat_id, result, prefix="تقرير حجوزات الوجبات"):
    student = result.get("student") or {}
    lines = [f"🍽️ {prefix}", "", f"👤 الطالب: {student.get('name', 'غير متوفر')}",
             f"🎓 التخصص: {student.get('specialty', 'غير متوفر')}",
             f"🏛️ المطعم: {result.get('restaurant', 'المطعم المركزي')}", ""]
    if not result.get("report"):
        lines.append("لم يتم العثور على وجبات مفعّلة في جدول الإعدادات لهذه الأيام.")
    else:
        for item in result["report"]:
            mark = "✅" if item["confirmed"] else "❌"
            lines.append(f"{mark} {item['weekday']} {item['date']} — {item['meal']}")
    lines += ["", f"📊 الحجوزات المؤكدة: {result.get('confirmed_count', 0)}/{result.get('desired_count', 0)}"]
    if not result.get("desired_count"):
        lines.append("ℹ️ لا توجد وجبات مفعّلة في جدول الإعدادات لهذه الفترة.")
    else:
        lines.append("✅ جميع الوجبات المطلوبة محجوزة." if result.get("all_booked") else "⚠️ توجد وجبات ناقصة.")
    if result.get("missing"):
        lines.append("\nالنواقص:")
        for item in result["missing"]:
            lines.append(f"• {item['date']} — {item['meal']}")
    if result.get("errors"):
        lines.append("\n⛔ أخطاء أثناء الحجز:")
        for error in result["errors"]:
            lines.append(f"• {error}")
    elif result.get("attempted"):
        lines.append("\n🟢 لم يُرجع الخادم أخطاء أثناء إرسال طلبات الحجز.")
    await bot.send_message(chat_id=chat_id, text="\n".join(lines))


async def do_check(bot, chat_id):
    try:
        result = await run_check_and_book()
        await send_report(bot, chat_id, result)
    except Exception as exc:
        log.exception("Daily ONOU check failed")
        await bot.send_message(chat_id=chat_id, text=f"⚠️ تعذّر إكمال فحص ONOU:\n{str(exc)[:800]}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update): return
    await update.message.reply_text("بوت متابعة وحجز وجبات ONOU جاهز.\n/check — فحص الآن ومحاولة حجز الوجبات الناقصة\n/status — معلومات الجدولة")


async def check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update): return
    await update.message.reply_text("بدأ الفحص ومحاولة استكمال الوجبات الناقصة…")
    await do_check(context.bot, update.effective_chat.id)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update): return
    await update.message.reply_text(f"الحالة: يعمل\nالفحص اليومي: 02:00\nالمنطقة الزمنية: {TZ_NAME}\nالنطاق: اليوم وغدًا وبعد غد")


async def daily_job(context: ContextTypes.DEFAULT_TYPE):
    await do_check(context.bot, ALLOWED_CHAT_ID)


async def post_init(app: Application):
    hour = int(os.getenv("CHECK_HOUR", "2"))
    minute = int(os.getenv("CHECK_MINUTE", "0"))
    app.job_queue.run_daily(daily_job, time=clock_time(hour=hour, minute=minute, tzinfo=TZ), name="onou-daily-check")


def main():
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("check", check))
    app.add_handler(CommandHandler("status", status))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
