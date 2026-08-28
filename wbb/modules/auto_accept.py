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
# Auto-Accept — ported from the "AleenaHelp" codebase and adapted to the
# WilliamButcherBot framework (wbb db, app, connections hub, /settings hub).
#
# When someone sends a join request to a group/channel the bot sends them a
# welcome message in PM and then accepts the request — either immediately or
# after a delay. If the feature is turned OFF for a chat, the requester only
# gets a "will be approved soon" note and the admins approve manually.
#
#   /aaconfig            - configure auto-accept for your active chat (in PM)
#   /settings -> Auto-Accept  (same menu, one hub for everything)

import random
from datetime import datetime, timedelta
from types import SimpleNamespace

from apscheduler.jobstores.base import ConflictingIdError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pyrogram import filters, enums
from pyrogram.types import (
    CallbackQuery,
    ChatJoinRequest,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wbb import app, db, log
from wbb.core.keyboard import ikb
from wbb.modules.connections import get_active_chat, is_admin
from wbb.utils.functions import extract_text_and_keyb

__MODULE__ = "Auto Accept"
__HELP__ = """
/aaconfig - Configure auto-accept for your active chat (in PM). Link the group
or channel with /connect first.

**How it works:**
When someone sends a join request to your group/channel, the bot messages them
a welcome and then accepts the request — right away or after the delay you set.
You can make the welcome a text or a photo/video/gif with caption, and use the
fillings {first}, {last}, {fullname}, {username}, {mention}, {id}, {chatname}
(plus `%%%` to pick a random message). Add buttons with the usual format:
`button=[Text, https://url]` after a `~` line.

If auto-accept is OFF the bot only tells the user their request will be
approved soon, and admins approve manually.
"""

autoacceptdb = db.auto_accept  # {chat_id, enabled, delay, welcome}

DEFAULT_WELCOME_TEXT = (
    "Hey {first}, your request to join {chatname} will be approved soon!"
)


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
def _default_welcome() -> dict:
    return {"type": "text", "text": DEFAULT_WELCOME_TEXT, "file_id": None}


async def get_config(chat_id: int, create: bool = False) -> dict:
    """Return the config for a chat (auto-accept is ON by default, like
    AleenaHelp's getConfig). Pass create=True to persist a config doc
    (claiming the chat for auto-accept) — plain reads never write."""
    doc = await autoacceptdb.find_one({"chat_id": chat_id})
    if not doc:
        if create:
            await autoacceptdb.update_one(
                {"chat_id": chat_id},
                {"$set": {"chat_id": chat_id}},
                upsert=True,
            )
        return {
            "chat_id": chat_id,
            "enabled": True,
            "delay": 0,
            "welcome": _default_welcome(),
        }
    return {
        "chat_id": chat_id,
        "enabled": bool(doc.get("enabled", True)),
        "delay": int(doc.get("delay", 0)),
        "welcome": doc.get("welcome") or _default_welcome(),
    }


async def set_config(chat_id: int, **updates):
    await autoacceptdb.update_one(
        {"chat_id": chat_id},
        {"$set": {"chat_id": chat_id, **updates}},
        upsert=True,
    )


async def is_configured(chat_id: int) -> bool:
    """True when auto-accept manages this chat (doc exists in the db)."""
    return bool(await autoacceptdb.find_one({"chat_id": chat_id}))


async def disable_chat(chat_id: int):
    """Remove auto-accept for a chat (used by /disconnect)."""
    await autoacceptdb.delete_one({"chat_id": chat_id})


# --------------------------------------------------------------------------
# Welcome message formatting (ported from AleenaHelp's parseUtils)
# --------------------------------------------------------------------------
class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _escape_md(text: str) -> str:
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, "\\" + ch)
    return text


def _format_fillings(text: str, user, chat) -> str:
    first = _escape_md(user.first_name or "")
    last = _escape_md(user.last_name or "")
    fullname = _escape_md(
        " ".join(x for x in (user.first_name, user.last_name) if x)
    )
    mention = f"[{first}](tg://user?id={user.id})"
    username = (
        f"@{user.username}" if user.username else mention
    )
    chatname = _escape_md(chat.title or "")
    values = {
        "first": first,
        "last": last,
        "fullname": fullname,
        "username": username,
        "mention": mention,
        "id": user.id,
        "chatname": chatname,
    }
    return text.format_map(_SafeDict(values))


async def _send_welcome(client, req: ChatJoinRequest, welcome: dict):
    return await _send_welcome_to(
        client, req.from_user.id, req.chat, req.from_user, welcome
    )


async def _send_welcome_to(client, dest_id: int, fill_chat, user, welcome: dict):
    """Send the welcome to dest_id, filling {chatname} etc. from fill_chat.

    Used for real join requests (dest = the requester) and for previews
    (dest = the admin's PM, fill_chat = the configured chat).
    """
    text = welcome.get("text") or ""
    if "%%%" in text:
        text = random.choice(text.split("%%%"))

    keyb = None
    if "~" in text and find_button_lines(text):
        parsed = extract_text_and_keyb(ikb, text)
        if parsed:
            text, keyb = parsed

    text = await _format_fillings(text, user, fill_chat)
    text += "\n\n**Send /start to know more**"

    wtype = welcome.get("type", "text")
    file_id = welcome.get("file_id")
    if wtype == "text" or not file_id:
        await client.send_message(
            dest_id,
            text,
            reply_markup=keyb,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
        return
    senders = {
        "photo": client.send_photo,
        "video": client.send_video,
        "animation": client.send_animation,
        "document": client.send_document,
    }
    sender = senders.get(wtype)
    if sender:
        await sender(
            dest_id,
            file_id,
            caption=text,
            reply_markup=keyb,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
    else:
        await client.send_message(
            dest_id,
            text,
            reply_markup=keyb,
            parse_mode=enums.ParseMode.MARKDOWN,
        )


def find_button_lines(text: str) -> bool:
    import re

    return bool(re.findall(r"\[.+\,.+\]", text))


# --------------------------------------------------------------------------
# Scheduler (delayed acceptance)
# --------------------------------------------------------------------------
scheduler = AsyncIOScheduler()


async def _accept_request(req: ChatJoinRequest):
    try:
        await req.approve()
    except Exception as e:
        log.error(f"Auto-accept failed in {req.chat.id} for {req.from_user.id}: {e}")


def _schedule_accept(req: ChatJoinRequest, delay: int):
    run_date = datetime.now() + timedelta(seconds=delay)
    try:
        scheduler.add_job(
            _accept_request,
            "date",
            [req],
            id=f"aa:{req.chat.id}:{req.from_user.id}",
            run_date=run_date,
            max_instances=1000000,
            misfire_grace_time=600,
        )
    except ConflictingIdError:
        pass


# --------------------------------------------------------------------------
# Join-request handler
# --------------------------------------------------------------------------
@app.on_chat_join_request()
async def handle_join_request(client, req: ChatJoinRequest):
    try:
        config = await get_config(req.chat.id, create=True)
        if config["enabled"]:
            try:
                await _send_welcome(client, req, config["welcome"])
            except Exception as e:
                log.error(f"Auto-accept welcome send failed: {e}")
            delay = config["delay"]
            if delay > 0:
                _schedule_accept(req, delay)
            else:
                await _accept_request(req)
        else:
            title = req.chat.title or str(req.chat.id)
            try:
                await client.send_message(
                    req.from_user.id,
                    f"Thankyou for sending request to join chat [{title}]"
                    "\n\nYour request will be approved soon! \nHit /start to know more!",
                )
            except Exception as e:
                log.error(f"Auto-accept notice send failed: {e}")
    except Exception as e:
        log.error(f"handle_join_request: {e}")


# --------------------------------------------------------------------------
# Configuration menu (PM)
# --------------------------------------------------------------------------
def _build_menu(chat_id: int, config: dict) -> InlineKeyboardMarkup:
    status = "✅ ON" if config["enabled"] else "❌ OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Status: {status}", callback_data=f"aa_toggle:{chat_id}"
                ),
                InlineKeyboardButton(
                    f"⏱ Delay: {config['delay']}s", callback_data=f"aa_delay:{chat_id}"
                ),
            ],
            [
                InlineKeyboardButton(
                    "💬 Welcome Message", callback_data=f"aa_welcome:{chat_id}"
                ),
                InlineKeyboardButton("👁 Preview", callback_data=f"aa_preview:{chat_id}"),
            ],
            [
                InlineKeyboardButton("🔙 Settings", callback_data=f"cfg_back:{chat_id}"),
                InlineKeyboardButton("❌ Close", callback_data=f"aa_close:{chat_id}"),
            ],
        ]
    )


async def render_config(client, event, chat_id: int, edit: bool = True):
    """Render the auto-accept config menu for a chat.

    Used by /aaconfig and by the unified /settings hub.
    """
    config = await get_config(chat_id)
    wtype = config["welcome"].get("type", "text")
    from wbb.core.ui import chat_title, divider, status

    text = (
        f"🤝 **Auto-Accept** — {await chat_title(client, chat_id)}\n"
        f"`{chat_id}`\n"
        f"{divider()}\n"
        f"Status: {status(config['enabled'])}\n"
        f"Delay: **{config['delay']}s**\n"
        f"Welcome: **{wtype}**\n"
        f"{divider()}\n"
        "When someone requests to join, the bot sends them the welcome "
        "message and then accepts the request (after the delay)."
    )
    markup = _build_menu(chat_id, config)
    if edit and hasattr(event, "edit_message_text"):
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(event, text, reply_markup=markup)
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=markup)
    else:
        await event.reply(text, reply_markup=markup)


@app.on_message(filters.command("aaconfig") & filters.private)
async def aaconfig_handler(client, message: Message):
    chat_id = await get_active_chat(message.from_user.id)
    if not chat_id:
        return await message.reply(
            "No active chat selected. Link a group with /connect (inside the group) "
            "or pick one with /connections."
        )
    await render_config(client, message, chat_id, edit=False)


@app.on_message(filters.command("aaconfig") & filters.group)
async def aaconfig_group(client, message: Message):
    if not message.from_user:
        return await message.reply("This command cannot be used by anonymous admins.")
    if await is_admin(client, message.chat.id, message.from_user.id):
        return await message.reply("Please use /aaconfig in private messages.")
    await message.reply("Only admins can use this command.")


# --------------------------------------------------------------------------
# Callbacks + input FSM
# --------------------------------------------------------------------------
AA_STATE: dict = {}  # user_id -> {"chat_id": int, "awaiting": "delay"|"welcome"}


@app.on_callback_query(filters.regex(r"^aa_(toggle|delay|welcome|preview|close):-?\d+$"))
async def aa_config_callbacks(client, query: CallbackQuery):
    action, chat_id = query.data.split(":", 1)
    action = action.split("_", 1)[1]  # strip the "aa_" prefix
    chat_id = int(chat_id)
    config = await get_config(chat_id)

    if action == "preview":
        try:
            fill_chat = await client.get_chat(chat_id)
        except Exception:
            fill_chat = SimpleNamespace(title=str(chat_id))
        await _send_welcome_to(
            client,
            query.from_user.id,
            fill_chat,
            query.from_user,
            config["welcome"],
        )
        return await query.answer("Preview sent to your PM!")

    if action == "toggle":
        config["enabled"] = not config["enabled"]
        await set_config(chat_id, enabled=config["enabled"])
    elif action == "delay":
        AA_STATE[query.from_user.id] = {"chat_id": chat_id, "awaiting": "delay"}
        await query.answer()
        return await query.message.reply(
            "Send the delay in **seconds** (0 = accept immediately):"
        )
    elif action == "welcome":
        AA_STATE[query.from_user.id] = {"chat_id": chat_id, "awaiting": "welcome"}
        await query.answer()
        return await query.message.reply(
            "Send the welcome message now: a **text**, or a photo/video/gif "
            "with caption.\n\nFillings: {first} {last} {fullname} {username} "
            "{mention} {id} {chatname} (%%% picks a random message).\n"
            "Buttons (optional): add a `~` line, then `button=[Text, https://url]`."
        )
    elif action == "close":
        AA_STATE.pop(query.from_user.id, None)
        await query.answer()
        from wbb.core.ui import safe_delete

        return await safe_delete(query.message)

    await render_config(client, query, chat_id, edit=True)


@app.on_message(
    filters.private
    & (filters.text | filters.photo | filters.video | filters.animation | filters.document)
    & ~filters.command("aaconfig"),
    group=5,
)
async def aa_input_handler(client, message: Message):
    uid = message.from_user.id
    state = AA_STATE.get(uid)
    if not state:
        return

    chat_id = state["chat_id"]
    awaiting = state["awaiting"]

    if message.text and message.text.strip() == "/cancel":
        AA_STATE.pop(uid, None)
        return await message.reply("Cancelled.")

    if awaiting == "delay":
        if not message.text:
            return await message.reply("❌ Invalid. Send a number of seconds (e.g. `30`):")
        try:
            delay = int(message.text.strip())
            if delay < 0:
                raise ValueError
        except ValueError:
            return await message.reply("❌ Invalid. Send a number of seconds (e.g. `30`):")
        AA_STATE.pop(uid, None)
        await set_config(chat_id, delay=delay)
        return await render_config(client, message, chat_id, edit=False)

    if awaiting == "welcome":
        welcome = None
        if message.text:
            welcome = {"type": "text", "text": message.text.markdown if hasattr(message.text, "markdown") else str(message.text), "file_id": None}
        elif message.photo:
            caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
            welcome = {
                "type": "photo",
                "text": caption_text,
                "file_id": message.photo.file_id,
            }
        elif message.video:
            caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
            welcome = {
                "type": "video",
                "text": caption_text,
                "file_id": message.video.file_id,
            }
        elif message.animation:
            caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
            welcome = {
                "type": "animation",
                "text": caption_text,
                "file_id": message.animation.file_id,
            }
        elif message.document:
            caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
            welcome = {
                "type": "document",
                "text": caption_text,
                "file_id": message.document.file_id,
            }
        if not welcome:
            return await message.reply(
                "❌ Invalid. Send a **text**, or a photo/video/gif with caption."
            )
        AA_STATE.pop(uid, None)
        await set_config(chat_id, welcome=welcome)
        return await render_config(client, message, chat_id, edit=False)


# --------------------------------------------------------------------------
# Startup
# --------------------------------------------------------------------------
def _startup():
    try:
        scheduler.start()
    except Exception as e:
        log.error(f"Failed to start auto-accept scheduler: {e}")


_startup()
