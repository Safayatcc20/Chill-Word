import os
import asyncio
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from collections import Counter
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# Logger
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Dictionary load — একবার লোড হবে
# english-words package থেকে ~370k word
from english_words import get_english_words_set
_raw = get_english_words_set(["web2"], lower=True, alpha=True)
# 1 letter word বাদ দাও, proper noun বাদ দাও (lowercase ই থাকবে)
WORD_SET = set(w for w in _raw if len(w) >= 2)

def find_words(letters: str, max_len: int | None = None) -> dict[int, list[str]]:
    """
    দেওয়া letter গুলো দিয়ে সব meaningful word খোঁজে বের করে।
    Rule: word-এর সব unique letter, input letter-এর মধ্যে থাকতে হবে।
    Letter repeat করে ব্যবহার করা যাবে।
    max_len দিলে শুধু ওই পর্যন্ত letter-এর word দেখাবে।
    """
    letter_set = set(letters.lower())  # unique letter set
    limit = max_len if max_len else None  # None = no upper limit

    result: dict[int, list[str]] = {}

    for word in WORD_SET:
        wlen = len(word)
        if wlen < 2:
            continue
        if limit and wlen > limit:
            continue
        # word-এর সব letter, input letter set-এ আছে কিনা check
        if set(word) <= letter_set:
            result.setdefault(wlen, []).append(word)

    # প্রতিটা length alphabetically sort
    for length in result:
        result[length].sort()

    return result


def format_result(letters: str, word_dict: dict[int, list[str]], max_len: int | None) -> str:
    """Result message format করে।"""
    if not word_dict:
        return (
            f"❌ <b>'{letters.upper()}'</b> দিয়ে কোনো meaningful word পাওয়া যায়নি।\n"
            "অন্য letter চেষ্টা করো!"
        )
    
    total = sum(len(v) for v in word_dict.values())
    max_word_len = max(word_dict.keys())
    
    lines = [
        f"🔤 <b>Letters:</b> <code>{letters.upper()}</code>",
        f"📏 <b>Max length:</b> {max_len if max_len else len(letters)} letters",
        f"✅ <b>মোট word পাওয়া গেছে:</b> {total}",
        "",
    ]
    
    # বড় থেকে ছোট order-এ দেখাও
    for length in sorted(word_dict.keys(), reverse=True):
        words = word_dict[length]
        # বেশি হলে প্রথম ২০টা দেখাও
        display = words[:20]
        extra = len(words) - 20 if len(words) > 20 else 0
        
        word_str = ", ".join(f"<code>{w}</code>" for w in display)
        if extra:
            word_str += f" <i>...এবং আরও {extra}টা</i>"
        
        lines.append(f"<b>{length} letter:</b> {word_str}")
    
    lines += [
        "",
        f"🏆 <b>সবচেয়ে বড় word:</b> {max_word_len} letter",
    ]
    
    return "\n".join(lines)


# ── Handlers ──────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        "👋 <b>Word Puzzle Bot-এ স্বাগতম!</b>\n\n"
        "আমি দেওয়া letter দিয়ে সব meaningful English word খুঁজে দেব।\n\n"
        "<b>কিভাবে ব্যবহার করবে:</b>\n"
        "• <code>/solve aelpph</code> — সব possible word\n"
        "• <code>/solve aelpph 4</code> — সর্বোচ্চ 4 letter-এর word\n\n"
        "<b>অন্য command:</b>\n"
        "• /help — সাহায্য\n"
        "• /example — উদাহরণ দেখো"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        "📖 <b>Help</b>\n\n"
        "<b>Command format:</b>\n"
        "<code>/solve [letters] [max_length]</code>\n\n"
        "<b>উদাহরণ:</b>\n"
        "• <code>/solve listen</code>\n"
        "• <code>/solve triangle 5</code>\n"
        "• <code>/solve aelpph 4</code>\n\n"
        "<b>নিয়ম:</b>\n"
        "• শুধু English letter দাও\n"
        "• max_length না দিলে দেওয়া সব letter ব্যবহার করা যাবে\n"
        "• একটা letter যতবার দেওয়া আছে, word-এ ততবারই ব্যবহার করা যাবে"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def example_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "⏳ উদাহরণ চালাচ্ছি: <code>listen</code>...",
        parse_mode="HTML"
    )
    result = find_words("listen")
    text = format_result("listen", result, None)
    await update.message.reply_text(text, parse_mode="HTML")


async def solve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args
    
    if not args:
        await update.message.reply_text(
            "⚠️ Letter দাও!\n"
            "উদাহরণ: <code>/solve aelpph</code> বা <code>/solve aelpph 4</code>",
            parse_mode="HTML"
        )
        return
    
    letters = args[0].lower()
    
    # Validation
    if not letters.isalpha():
        await update.message.reply_text(
            "❌ শুধু English letter দাও, কোনো number বা special character না।",
            parse_mode="HTML"
        )
        return
    
    if len(letters) < 2:
        await update.message.reply_text("❌ কমপক্ষে ২টা letter দাও।")
        return
    
    if len(letters) > 20:
        await update.message.reply_text("❌ সর্বোচ্চ ২০টা letter দেওয়া যাবে।")
        return
    
    # Max length parse
    max_len = None
    if len(args) >= 2:
        try:
            max_len = int(args[1])
            if max_len < 1 or max_len > len(letters):
                await update.message.reply_text(
                    f"⚠️ Max length ১ থেকে {len(letters)}-এর মধ্যে দাও।"
                )
                return
        except ValueError:
            await update.message.reply_text("⚠️ Max length একটা number হতে হবে।")
            return
    
    # Processing message
    processing_msg = await update.message.reply_text(
        f"🔍 <b>'{letters.upper()}'</b> দিয়ে word খুঁজছি...",
        parse_mode="HTML"
    )
    
    result = find_words(letters, max_len)
    text = format_result(letters, result, max_len)
    
    await processing_msg.edit_text(text, parse_mode="HTML")


async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "❓ এই command চিনি না।\n/help দিয়ে দেখো কী কী করা যায়।"
    )


# ── Health check server (Render web service এর জন্য) ─────

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass  # HTTP log suppress


def run_health_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    logger.info(f"Health server চালু: port {port}")
    server.serve_forever()


# ── Main ──────────────────────────────────────────────────

async def main() -> None:
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise ValueError("BOT_TOKEN environment variable set করো!")

    # Health check server আলাদা thread-এ চালাও
    health_thread = threading.Thread(target=run_health_server, daemon=True)
    health_thread.start()

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("example", example_command))
    app.add_handler(CommandHandler("solve", solve))
    app.add_handler(MessageHandler(filters.COMMAND, unknown))

    logger.info("Bot চালু হচ্ছে...")

    async with app:
        await app.start()
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        # চলতে থাকবে যতক্ষণ না বন্ধ করা হয়
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())