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
# Welcome (on join) + Goodbye (on leave) — ported from the "AleenaHelp"
# codebase. AleenaHelp only shipped the per-chat data model
# (welcome_settings / goodbye_settings); this module implements the actual
# behavior around it, adapted to the WilliamButcherBot framework.
#
# Per chat you can turn the welcome/goodbye on or off, choose a text or
# media message (with fillings and buttons), and "clean" mode, which deletes
# the previous welcome/goodbye message when a new one is sent.
#
#   /welcomeconfig / /goodbyeconfig  - configure for your active chat (in PM)
#   /settings -> Welcome / Goodbye    (same menus, one hub for everything)

import random
from types import SimpleNamespace

from pyrogram import filters, enums
from pyrogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wbb import BOT_ID, app, db, log
from wbb.core.keyboard import ikb
from wbb.modules.auto_accept import _format_fillings, find_button_lines
from wbb.modules.connections import get_active_chat, is_admin
from wbb.utils.functions import extract_text_and_keyb

__MODULE__ = "Welcome / Goodbye"
__HELP__ = """
/welcomeconfig - Configure the welcome message sent when someone joins your
    active chat (in PM).
/goodbyeconfig - Configure the goodbye message sent when someone leaves (in PM).

**How it works:**
When a member joins, the bot posts the welcome to the chat; when they leave,
it posts the goodbye. You can turn each on/off, set a text or a
photo/video/gif with caption, and enable "clean" mode to delete the previous
message before sending a new one. Fillings {first}, {last}, {fullname},
{username}, {mention}, {id}, {chatname} and `%%%` random picks are supported.
Add buttons with the usual format: `button=[Text, https://url]` after a `~`
line.
"""

welcomegoodbyedb = db.welcome_goodbye  # {chat_id, welcome, goodbye}

# Same shape as AleenaHelp's welcome_settings / goodbye_settings.
DEFAULT_WELCOME = {
    "status": False,
    "clean": False,
    "message": {
        "type": "text",
        "text": "Hey {first}, welcome to {chatname}!",
        "file_id": None,
    },
    "last": None,
}
DEFAULT_GOODBYE = {
    "status": False,
    "clean": False,
    "message": {
        "type": "text",
        "text": "Sad to see you leaving {first}.\nTake Care!",
        "file_id": None,
    },
    "last": None,
}


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
async def get_config(chat_id: int) -> dict:
    """Read-only config (defaults when nothing is saved yet) — never writes."""
    doc = await welcomegoodbyedb.find_one({"chat_id": chat_id})
    if not doc:
        return {
            "chat_id": chat_id,
            "welcome": dict(DEFAULT_WELCOME),
            "goodbye": dict(DEFAULT_GOODBYE),
        }
    welcome = doc.get("welcome") or {}
    goodbye = doc.get("goodbye") or {}
    return {
        "chat_id": chat_id,
        "welcome": {
            **DEFAULT_WELCOME,
            **welcome,
            "message": {**DEFAULT_WELCOME["message"], **(welcome.get("message") or {})},
        },
        "goodbye": {
            **DEFAULT_GOODBYE,
            **goodbye,
            "message": {**DEFAULT_GOODBYE["message"], **(goodbye.get("message") or {})},
        },
    }


async def set_config(chat_id: int, which: str, data: dict):
    await welcomegoodbyedb.update_one(
        {"chat_id": chat_id},
        {"$set": {"chat_id": chat_id, which: data}},
        upsert=True,
    )


async def disable_chat(chat_id: int):
    """Remove welcome/goodbye for a chat (used by /disconnect)."""
    await welcomegoodbyedb.delete_one({"chat_id": chat_id})


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------
async def _send_message(
    dest_chat_id: int, message_cfg: dict, user, fill_chat_id: int = None
) -> Message:
    """Send the message to dest_chat_id, filling {chatname} etc. from the
    configured chat (used for the real message and for previews)."""
    text = message_cfg.get("text") or ""
    if "%%%" in text:
        text = random.choice(text.split("%%%"))

    keyb = None
    if "~" in text and find_button_lines(text):
        parsed = extract_text_and_keyb(ikb, text)
        if parsed:
            text, keyb = parsed

    try:
        fill_chat = await app.get_chat(fill_chat_id or dest_chat_id)
    except Exception:
        fill_chat = SimpleNamespace(title=str(fill_chat_id or dest_chat_id))
    text = _format_fillings(text, user, fill_chat)

    wtype = message_cfg.get("type", "text")
    file_id = message_cfg.get("file_id")
    if wtype == "text" or not file_id:
        return await app.send_message(
            dest_chat_id, text, reply_markup=keyb, parse_mode=enums.ParseMode.MARKDOWN
        )
    senders = {
        "photo": app.send_photo,
        "video": app.send_video,
        "animation": app.send_animation,
        "document": app.send_document,
    }
    sender = senders.get(wtype)
    if sender:
        return await sender(
            dest_chat_id,
            file_id,
            caption=text,
            reply_markup=keyb,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
    return await app.send_message(
        dest_chat_id, text, reply_markup=keyb, parse_mode=enums.ParseMode.MARKDOWN
    )


async def _handle(chat, user, which: str):
    try:
        if user.is_bot or user.id == BOT_ID:
            return
        config = await get_config(chat.id)
        section = config[which]
        if not section.get("status"):
            return
        if section.get("clean") and section.get("last"):
            try:
                await app.delete_messages(chat.id, section["last"])
            except Exception as e:
                log.error(f"Welcome/goodbye clean failed in {chat.id}: {e}")
        msg = await _send_message(chat.id, section["message"], user)
        if msg:
            await set_config(chat.id, which, {**section, "last": msg.id})
    except Exception as e:
        log.error(f"Welcome/goodbye {which} failed in {chat.id}: {e}")


@app.on_chat_member_updated()
async def welcome_goodbye_watcher(_, update: ChatMemberUpdated):
    # New member joined (not restricted/banned, not a status change).
    if (
        update.new_chat_member
        and update.new_chat_member.status not in {enums.ChatMemberStatus.RESTRICTED, enums.ChatMemberStatus.BANNED}
        and not update.old_chat_member
    ):
        return await _handle(
            update.chat, update.new_chat_member.user, "welcome"
        )
    # Member left the chat.
    if not update.new_chat_member and update.old_chat_member:
        return await _handle(
            update.chat, update.old_chat_member.user, "goodbye"
        )


# --------------------------------------------------------------------------
# Configuration menu (PM)
# --------------------------------------------------------------------------
def _build_menu(chat_id: int, which: str, section: dict) -> InlineKeyboardMarkup:
    status = "✅ ON" if section["status"] else "❌ OFF"
    clean = "✅ ON" if section["clean"] else "❌ OFF"
    wtype = section["message"].get("type", "text")
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Status: {status}", callback_data=f"wg_toggle:{which}:{chat_id}"
                ),
                InlineKeyboardButton(
                    f"🧹 Clean: {clean}", callback_data=f"wg_clean:{which}:{chat_id}"
                ),
            ],
            [
                InlineKeyboardButton(
                    f"💬 Message ({wtype})",
                    callback_data=f"wg_message:{which}:{chat_id}",
                ),
                InlineKeyboardButton(
                    "👁 Preview", callback_data=f"wg_preview:{which}:{chat_id}"
                ),
            ],
            [
                InlineKeyboardButton("🔙 Settings", callback_data=f"cfg_back:{chat_id}"),
                InlineKeyboardButton("❌ Close", callback_data=f"wg_close:{which}:{chat_id}"),
            ],
        ]
    )


async def render_config(client, event, chat_id: int, which: str, edit: bool = True):
    """Render the welcome or goodbye config menu for a chat.

    Used by /welcomeconfig, /goodbyeconfig and the unified /settings hub.
    """
    config = await get_config(chat_id)
    section = config[which]
    from wbb.core.ui import chat_title, divider, status as status_chip

    text = (
        f"👋 **{which.capitalize()}** — {await chat_title(client, chat_id)}\n"
        f"`{chat_id}`\n"
        f"{divider()}\n"
        f"Status: {status_chip(section['status'])}\n"
        f"Clean: {status_chip(section['clean'])} (delete the previous message when a new one is sent)\n"
        f"Type: **{section['message'].get('type', 'text')}**\n"
        f"{divider()}\n"
        + ("Sent to the chat when someone **joins**." if which == "welcome" else "Sent to the chat when someone **leaves**.")
    )
    markup = _build_menu(chat_id, which, section)
    if edit and hasattr(event, "edit_message_text"):
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(event, text, reply_markup=markup)
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=markup)
    else:
        await event.reply(text, reply_markup=markup)


@app.on_message(filters.command(["welcomeconfig", "goodbyeconfig"]) & filters.private)
async def wg_config_handler(client, message: Message):
    chat_id = await get_active_chat(message.from_user.id)
    if not chat_id:
        return await message.reply(
            "No active chat selected. Link a group with /connect (inside the group) "
            "or pick one with /connections."
        )
    which = "welcome" if message.command[0] == "welcomeconfig" else "goodbye"
    await render_config(client, message, chat_id, which, edit=False)


@app.on_message(filters.command(["welcomeconfig", "goodbyeconfig"]) & filters.group)
async def wg_config_group(client, message: Message):
    if not message.from_user:
        return await message.reply("This command cannot be used by anonymous admins.")
    if await is_admin(client, message.chat.id, message.from_user.id):
        return await message.reply("Please use this command in private messages.")
    await message.reply("Only admins can use this command.")


# --------------------------------------------------------------------------
# Callbacks + input FSM
# --------------------------------------------------------------------------
WG_STATE: dict = {}  # user_id -> {"chat_id": int, "which": str}


@app.on_callback_query(
    filters.regex(r"^wg_(toggle|clean|message|preview|close):(welcome|goodbye):-?\d+$")
)
async def wg_config_callbacks(client, query: CallbackQuery):
    _, action, which, chat_id = query.data.split(":")
    chat_id = int(chat_id)
    config = await get_config(chat_id)
    section = config[which]

    if action == "preview":
        try:
            await _send_message(
                query.from_user.id,
                section["message"],
                query.from_user,
                fill_chat_id=chat_id,
            )
            return await query.answer("Preview sent to your PM!")
        except Exception as e:
            log.error(f"Welcome/goodbye preview failed in {chat_id}: {e}")
            return await query.answer("Preview failed.", show_alert=True)

    if action == "toggle":
        section["status"] = not section["status"]
        await set_config(chat_id, which, section)
    elif action == "clean":
        section["clean"] = not section["clean"]
        await set_config(chat_id, which, section)
    elif action == "message":
        WG_STATE[query.from_user.id] = {"chat_id": chat_id, "which": which}
        await query.answer()
        return await query.message.reply(
            f"Send the {which} message now: a **text**, or a photo/video/gif "
            "with caption.\n\nFillings: {first} {last} {fullname} {username} "
            "{mention} {id} {chatname} (%%% picks a random message).\n"
            "Buttons (optional): add a `~` line, then `button=[Text, https://url]`."
        )
    elif action == "close":
        WG_STATE.pop(query.from_user.id, None)
        await query.answer()
        from wbb.core.ui import safe_delete

        return await safe_delete(query.message)

    await render_config(client, query, chat_id, which, edit=True)


@app.on_message(
    filters.private
    & (filters.text | filters.photo | filters.video | filters.animation | filters.document)
    & ~filters.command("welcomeconfig")
    & ~filters.command("goodbyeconfig"),
    group=5,
)
async def wg_input_handler(client, message: Message):
    uid = message.from_user.id
    state = WG_STATE.get(uid)
    if not state:
        return

    chat_id = state["chat_id"]
    which = state["which"]

    if message.text and message.text.strip() == "/cancel":
        WG_STATE.pop(uid, None)
        return await message.reply("Cancelled.")

    message_cfg = None
    if message.text:
        message_cfg = {"type": "text", "text": message.text.markdown if hasattr(message.text, "markdown") else str(message.text), "file_id": None}
    elif message.photo:
        caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
        message_cfg = {
            "type": "photo",
            "text": caption_text,
            "file_id": message.photo.file_id,
        }
    elif message.video:
        caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
        message_cfg = {
            "type": "video",
            "text": caption_text,
            "file_id": message.video.file_id,
        }
    elif message.animation:
        caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
        message_cfg = {
            "type": "animation",
            "text": caption_text,
            "file_id": message.animation.file_id,
        }
    elif message.document:
        caption_text = (message.caption.markdown if hasattr(message.caption, "markdown") else str(message.caption)) if message.caption else ""
        message_cfg = {
            "type": "document",
            "text": caption_text,
            "file_id": message.document.file_id,
        }
    if not message_cfg:
        return await message.reply(
            "❌ Invalid. Send a **text**, or a photo/video/gif with caption."
        )

    WG_STATE.pop(uid, None)
    config = await get_config(chat_id)
    section = config[which]
    section["message"] = message_cfg
    await set_config(chat_id, which, section)
    return await render_config(client, message, chat_id, which, edit=False)
