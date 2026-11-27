import io
import os
import asyncio
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from english_words import get_english_words_set

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── Dictionary (loaded once) ──────────────────────────────
_raw = get_english_words_set(["web2"], lower=True, alpha=True)
WORD_SET = {w for w in _raw if len(w) >= 2}

MAX_LETTERS_INPUT = 20      # max number of letters a user can send
MAX_WORD_LENGTH = 20        # upper cap for the max-length argument
TELEGRAM_LIMIT = 4000       # Telegram message limit is 4096 chars
MAX_CHAT_MESSAGES = 3       # more than this many messages -> send a .txt file


def find_words(letters: str, max_len: int | None = None) -> dict[int, list[str]]:
    """
    Return every dictionary word that can be built from the given letters.

    Rules:
    - Letters may be reused any number of times.
    - Default max length = number of letters the user typed.
    - Words longer than max length are ignored.

    This is equivalent to generating every combination (with repetition) up to
    max length and keeping those found in the dictionary, but much faster:
    a word is valid if all of its letters belong to the input letter set.
    """
    letters = letters.lower()
    letter_set = set(letters)
    limit = max_len if max_len else len(letters)

    result: dict[int, list[str]] = {}
    for word in WORD_SET:
        wlen = len(word)
        if wlen > limit:
            continue
        if set(word) <= letter_set:
            result.setdefault(wlen, []).append(word)

    for length in result:
        result[length].sort()
    return result


def build_messages(letters: str, word_dict: dict[int, list[str]], limit: int) -> list[str]:
    """Build the result text and split it into Telegram-sized messages."""
    header = (
        f"Letters: {letters.upper()}\n"
        f"Max word length: {limit}\n"
    )

    if not word_dict:
        return [header + "\nNo words found. Try different letters."]

    total = sum(len(v) for v in word_dict.values())
    header += f"Total words found: {total}\n"

    # Flatten into lines: a title per length, then word lines of bounded size.
    # Longest words first.
    lines: list[str] = [header]
    for length in sorted(word_dict.keys(), reverse=True):
        words = word_dict[length]
        lines.append(f"\n{length}-letter words ({len(words)}):")
        row = ""
        for w in words:
            piece = w if not row else ", " + w
            if len(row) + len(piece) > 500:
                lines.append(row + ",")
                row = w
            else:
                row += piece
        if row:
            lines.append(row)

    # Pack lines into messages under the Telegram limit
    messages: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > TELEGRAM_LIMIT:
            messages.append(current)
            current = ""
        current += ("\n" if current else "") + line
    if current.strip():
        messages.append(current)
    return messages


# ── Handlers ──────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Welcome to Word Puzzle Bot!\n\n"
        "Send me some letters and I will find every English word you can make "
        "from them. Letters can be reused.\n\n"
        "Usage:\n"
        "/solve aelpph - all words up to 6 letters (default max = number of letters)\n"
        "/solve aelpph 4 - words up to 4 letters\n\n"
        "Other commands:\n"
        "/help - show help\n"
        "/example - run an example"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Help\n\n"
        "Format:\n"
        "/solve <letters> [max_length]\n\n"
        "Examples:\n"
        "/solve alowr  (max length 5, the number of letters)\n"
        "/solve alowr 4  (max length 4)\n\n"
        "Rules:\n"
        "- English letters only\n"
        "- Letters can be reused (alowr can make 'arrow', 'wool', 'roll')\n"
        "- If you skip max_length, it equals the number of letters you typed\n"
        f"- Up to {MAX_LETTERS_INPUT} letters, max length up to {MAX_WORD_LENGTH}"
    )


async def send_results(update: Update, letters: str, max_len: int | None) -> None:
    limit = max_len if max_len else len(letters)
    status = await update.message.reply_text(f"Searching words for '{letters.upper()}'...")
    result = find_words(letters, max_len)
    messages = build_messages(letters, result, limit)
    await status.delete()

    # Small result: show directly in chat. Large result: send every word as a
    # .txt file, because dozens of messages would hit Telegram's rate limits.
    if len(messages) <= MAX_CHAT_MESSAGES:
        for msg in messages:
            await update.message.reply_text(msg)
        return

    total = sum(len(v) for v in result.values())
    full_text = "\n".join(messages)
    file = io.BytesIO(full_text.encode("utf-8"))
    file.name = f"words_{letters}_{limit}.txt"
    await update.message.reply_text(
        f"Found {total} words, which is too many for chat messages. "
        "Sending the complete list as a text file."
    )
    await update.message.reply_document(document=file, caption=f"All words for {letters.upper()} (max length {limit})")


async def example_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_results(update, "alowr", None)


async def solve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args

    if not args:
        await update.message.reply_text(
            "Please send some letters.\nExample: /solve alowr or /solve alowr 4"
        )
        return

    letters = args[0].lower()

    if not letters.isalpha() or not letters.isascii():
        await update.message.reply_text("Please use English letters only (no numbers or symbols).")
        return

    if len(letters) > MAX_LETTERS_INPUT:
        await update.message.reply_text(f"Please send at most {MAX_LETTERS_INPUT} letters.")
        return

    max_len = None
    if len(args) >= 2:
        try:
            max_len = int(args[1])
        except ValueError:
            await update.message.reply_text("Max length must be a number.")
            return
        if max_len < 2 or max_len > MAX_WORD_LENGTH:
            await update.message.reply_text(
                f"Max length must be between 2 and {MAX_WORD_LENGTH}."
            )
            return

    await send_results(update, letters, max_len)


async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Unknown command. Use /help to see what I can do.")


# ── Health check server (needed for Render web service) ───

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass


def run_health_server() -> None:
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    logger.info(f"Health server running on port {port}")
    server.serve_forever()


# ── Main ──────────────────────────────────────────────────

async def main() -> None:
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise ValueError("Please set the BOT_TOKEN environment variable.")

    threading.Thread(target=run_health_server, daemon=True).start()

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("example", example_command))
    app.add_handler(CommandHandler("solve", solve))
    app.add_handler(MessageHandler(filters.COMMAND, unknown))

    logger.info(f"Dictionary loaded: {len(WORD_SET)} words")
    logger.info("Bot starting...")

    async with app:
        await app.start()
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())