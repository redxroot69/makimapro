"""
MIT License

Copyright (c) 2024 TheHamkerCat

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
# Auto-delete — ported from the AleenaHelp codebase and adapted to the
# WilliamButcherBot framework.
#
# Every message posted in a configured chat is scheduled for deletion after
# a delay. Per-chat settings: on/off, delay (seconds), and which messages to
# delete (all / text / media).
#
# Configured in PM with /adconfig using the shared Connections hub's active
# chat (same flow as /rconfig).

from datetime import datetime, timedelta

from apscheduler.jobstores.base import ConflictingIdError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pyrogram import filters, enums
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from wbb import BOT_ID, app, db, log
from wbb.modules.connections import get_active_chat, is_admin

__MODULE__ = "Auto Delete"
__HELP__ = """
/adconfig - Configure auto-delete for your active chat (in PM). Link the group with /connect first.

**How it works:**
Every message posted in the configured chat is automatically deleted after
the delay you set. You can choose to delete all messages, or only text /
only media. Set the delay to 0 to delete messages immediately.
"""

autodeldb = db.auto_delete  # {chat_id, enabled, delay, mode}


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
async def get_config(chat_id: int) -> dict:
    doc = await autodeldb.find_one({"chat_id": chat_id})
    if not doc:
        return {"chat_id": chat_id, "enabled": False, "delay": 30, "mode": "all"}
    return {
        "chat_id": chat_id,
        "enabled": bool(doc.get("enabled", False)),
        "delay": int(doc.get("delay", 30)),
        "mode": doc.get("mode", "all"),
    }


async def set_config(chat_id: int, **updates):
    await autodeldb.update_one(
        {"chat_id": chat_id}, {"$set": updates}, upsert=True
    )


async def disable_chat(chat_id: int):
    """Remove auto-delete for a chat (used by /disconnect)."""
    await autodeldb.delete_one({"chat_id": chat_id})


# --------------------------------------------------------------------------
# Scheduler
# --------------------------------------------------------------------------
scheduler = AsyncIOScheduler()

_MODE_CYCLE = {"all": "text", "text": "media", "media": "all"}


async def _delete_message(chat_id: int, msg_id: int):
    try:
        await app.delete_messages(chat_id, msg_id)
    except Exception as e:
        log.error(f"Auto-delete failed in {chat_id} (msg {msg_id}): {e}")


def _schedule_delete(chat_id: int, msg_id: int, delay: int):
    run_date = datetime.now() + timedelta(seconds=delay)
    try:
        scheduler.add_job(
            _delete_message,
            "date",
            [chat_id, msg_id],
            id=f"ad:{chat_id}:{msg_id}",
            run_date=run_date,
            max_instances=1000000,
            misfire_grace_time=600,
        )
    except ConflictingIdError:
        pass


# --------------------------------------------------------------------------
# Catch-all: schedule deletion for every message in a configured chat.
# Runs before all other handlers (group=-2) and never stops propagation,
# so it cannot interfere with the rest of the bot.
# --------------------------------------------------------------------------
@app.on_message(group=-2)
async def auto_delete_watcher(client, message: Message):
    try:
        if message.chat.type == enums.ChatType.PRIVATE:
            return
        if message.service:
            return
        if message.from_user and message.from_user.id == BOT_ID:
            return

        config = await get_config(message.chat.id)
        if not config["enabled"]:
            return
        mode = config["mode"]
        if mode == "text" and not message.text:
            return
        if mode == "media" and not message.media:
            return

        _schedule_delete(message.chat.id, message.id, config["delay"])
    except Exception as e:
        log.error(f"auto_delete_watcher: {e}")


# --------------------------------------------------------------------------
# Configuration menu (PM)
# --------------------------------------------------------------------------
def _build_menu(chat_id: int, config: dict) -> InlineKeyboardMarkup:
    status = "✅ ON" if config["enabled"] else "❌ OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Status: {status}", callback_data=f"ad_toggle:{chat_id}"
                ),
                InlineKeyboardButton(
                    f"Type: {config['mode']}", callback_data=f"ad_mode:{chat_id}"
                ),
            ],
            [
                InlineKeyboardButton(
                    f"⏱ Delay: {config['delay']}s", callback_data=f"ad_delay:{chat_id}"
                )
            ],
            [
                InlineKeyboardButton("🔙 Settings", callback_data=f"cfg_back:{chat_id}"),
                InlineKeyboardButton("❌ Close", callback_data=f"ad_close:{chat_id}"),
            ],
        ]
    )


async def render_config(client, event, chat_id: int, edit: bool = True):
    """Render the auto-delete config menu for a chat.

    Used by /adconfig and by the unified /settings hub.
    """
    config = await get_config(chat_id)
    from wbb.core.ui import chat_title, divider, status

    text = (
        f"🗑️ **Auto-Delete** — {await chat_title(client, chat_id)}\n"
        f"`{chat_id}`\n"
        f"{divider()}\n"
        f"Status: {status(config['enabled'])}\n"
        f"Delay: **{config['delay']}s**\n"
        f"Type: **{config['mode']}**\n"
        f"{divider()}\n"
        "Every message posted here is deleted after the delay."
    )
    markup = _build_menu(chat_id, config)
    if edit and hasattr(event, "edit_message_text"):
        # Callback query: edit the button message in place.
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(event, text, reply_markup=markup)
    elif hasattr(event, "message"):
        # Callback query without editing: reply as a new message.
        await event.message.reply(text, reply_markup=markup)
    else:
        # Plain message.
        await event.reply(text, reply_markup=markup)


@app.on_message(filters.command("adconfig") & filters.private)
async def adconfig_handler(client, message: Message):
    chat_id = await get_active_chat(message.from_user.id)
    if not chat_id:
        return await message.reply(
            "No active chat selected. Link a group with /connect (inside the group) "
            "or pick one with /connections."
        )
    await render_config(client, message, chat_id, edit=False)


@app.on_message(filters.command("adconfig") & filters.group)
async def adconfig_group(client, message: Message):
    if not message.from_user:
        return await message.reply("This command cannot be used by anonymous admins.")
    if await is_admin(client, message.chat.id, message.from_user.id):
        return await message.reply("Please use /adconfig in private messages.")
    await message.reply("Only admins can use this command.")


# --------------------------------------------------------------------------
# Callbacks + delay-input FSM
# --------------------------------------------------------------------------
AD_STATE: dict = {}  # user_id -> {"chat_id": int, "awaiting_delay": bool}


@app.on_callback_query(filters.regex(r"^ad_(toggle|mode|delay|close):(-?\d+)$"))
async def ad_config_callbacks(client, query: CallbackQuery):
    action, chat_id = query.data.split(":", 1)
    action = action.split("_", 1)[1]  # strip the "ad_" prefix
    chat_id = int(chat_id)
    config = await get_config(chat_id)

    if action == "toggle":
        config["enabled"] = not config["enabled"]
        await set_config(chat_id, enabled=config["enabled"])
    elif action == "mode":
        config["mode"] = _MODE_CYCLE.get(config["mode"], "all")
        await set_config(chat_id, mode=config["mode"])
    elif action == "delay":
        AD_STATE[query.from_user.id] = {"chat_id": chat_id, "awaiting_delay": True}
        await query.answer()
        return await query.message.reply(
            "Send the delay in **seconds** (0 = delete immediately):"
        )
    elif action == "close":
        AD_STATE.pop(query.from_user.id, None)
        await query.answer()
        from wbb.core.ui import safe_delete

        return await safe_delete(query.message)

    await render_config(client, query, chat_id, edit=True)


@app.on_message(
    filters.private & filters.text & ~filters.command("adconfig"),
    group=5,
)
async def ad_delay_input(client, message: Message):
    uid = message.from_user.id
    state = AD_STATE.get(uid)
    if not state or not state.get("awaiting_delay"):
        return

    text = message.text.strip()
    if text == "/cancel":
        AD_STATE.pop(uid, None)
        return await message.reply("Cancelled.")
    if text.startswith("/"):
        return

    try:
        delay = int(text)
        if delay < 0:
            raise ValueError
    except ValueError:
        return await message.reply("❌ Invalid. Send a number of seconds (e.g. `30`):")

    chat_id = state["chat_id"]
    AD_STATE.pop(uid, None)
    await set_config(chat_id, delay=delay)
    await render_config(client, message, chat_id, edit=False)


# --------------------------------------------------------------------------
# Startup
# --------------------------------------------------------------------------
def _startup():
    try:
        scheduler.start()
    except Exception as e:
        log.error(f"Failed to start auto-delete scheduler: {e}")


_startup()
