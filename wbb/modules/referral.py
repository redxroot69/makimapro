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
# Referral join-verification — ported from the "refferalbot" codebase and
# adapted to the WilliamButcherBot framework (wbb db and app).
#
# How it works:
#   1. Admin runs /refconnect in PM, sends the group id (bot must be admin).
#   2. When someone joins the group, the bot sends a welcome with a
#      "Verify Access" button and a personal referral link.
#   3. The joiner must refer N friends (each friend clicks the referral
#      deep link) before the deadline, otherwise the bot bans them.

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from pyrogram import Client, filters, enums
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wbb import app, db, log
from wbb.modules.connections import get_connections

# --------------------------------------------------------------------------
# Database (MongoDB, motor async)
# --------------------------------------------------------------------------
refchats = db.refchats          # {chat_id, title, invite_link, settings}
refmembers = db.refmembers      # {chat_id, user_id, invite_link, deadline_ts, ...}
refreferrals = db.refreferrals  # {referrer_id, referred_id, chat_id}

DEFAULT_SETTINGS = {
    "ban_enabled": True,
    "ban_after_seconds": 3600,
    "referral_count": 3,
    "welcome": {},
}


async def get_connected_chat(chat_id: int):
    doc = await refchats.find_one({"chat_id": chat_id})
    if doc:
        doc["settings"] = {**DEFAULT_SETTINGS, **(doc.get("settings") or {})}
    return doc


async def connect_chat(user_id: int, chat_id: int, title: str, invite_link: str):
    await refchats.update_one(
        {"chat_id": chat_id},
        {
            "$set": {
                "chat_id": chat_id,
                "user_id": user_id,
                "title": title,
                "invite_link": invite_link,
                "settings": DEFAULT_SETTINGS,
            }
        },
        upsert=True,
    )


async def disable_chat(chat_id: int):
    """Remove referral verification for a chat (used by /disconnect)."""
    await refchats.delete_one({"chat_id": chat_id})
    cache_invalidate(chat_id)


async def update_chat_settings(chat_id: int, settings: dict):
    await refchats.update_one(
        {"chat_id": chat_id}, {"$set": {"settings": settings}}
    )


async def get_user_refchats(user_id: int) -> list:
    out = []
    async for doc in refchats.find({"user_id": user_id}):
        doc["settings"] = {**DEFAULT_SETTINGS, **(doc.get("settings") or {})}
        out.append(doc)
    return out


async def get_member(chat_id: int, user_id: int):
    return await refmembers.find_one({"chat_id": chat_id, "user_id": user_id})


async def set_member(chat_id: int, user_id: int, data: dict):
    await refmembers.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$set": data},
        upsert=True,
    )


async def count_referrals(user_id: int, chat_id: int) -> int:
    return await refreferrals.count_documents(
        {"referrer_id": user_id, "chat_id": chat_id}
    )


async def add_referral(referrer_id: int, referred_id: int, chat_id: int):
    await refreferrals.insert_one(
        {
            "referrer_id": referrer_id,
            "referred_id": referred_id,
            "chat_id": chat_id,
            "ts": datetime.now(timezone.utc),
        }
    )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _encode_id(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def _decode_id(token: str) -> str:
    padding = 4 - len(token) % 4
    if padding != 4:
        token += "=" * padding
    return base64.urlsafe_b64decode(token).decode()


_CHAT_CACHE: dict = {}


def cache_get(chat_id: int):
    return _CHAT_CACHE.get(chat_id)


def cache_set(chat_id: int, chat_doc: dict):
    _CHAT_CACHE[chat_id] = chat_doc


def cache_invalidate(chat_id: int):
    _CHAT_CACHE.pop(chat_id, None)


async def get_chat_doc(chat_id: int):
    doc = cache_get(chat_id)
    if doc is None:
        doc = await get_connected_chat(chat_id)
        if doc:
            cache_set(chat_id, doc)
    return doc


SETTINGS_STATE: dict = {}
_BOT_USERNAME = None


async def get_bot_username(client: Client) -> str:
    global _BOT_USERNAME
    if not _BOT_USERNAME:
        me = await client.get_me()
        _BOT_USERNAME = me.username
    return _BOT_USERNAME


def _join_markup(url):
    """Inline button to join a group — or None if no link is available."""
    if not url:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("Join Group", url=url)]])


def seconds_to_human(seconds: int) -> str:
    if seconds >= 86400:
        v = seconds // 86400
        return f"{v} day{'s' if v > 1 else ''}"
    elif seconds >= 3600:
        v = seconds // 3600
        return f"{v} hour{'s' if v > 1 else ''}"
    else:
        v = seconds // 60
        return f"{v} minute{'s' if v > 1 else ''}"


async def check_bot_admin(client: Client, chat_id: int) -> bool:
    try:
        me = await client.get_me()
        member = await client.get_chat_member(chat_id, me.id)
        return member.status in (
            enums.ChatMemberStatus.ADMINISTRATOR,
            enums.ChatMemberStatus.OWNER,
        )
    except Exception:
        return False


DEFAULT_WELCOME_TEXT = (
    "Welcome {mention}!\n\n"
    "**Your membership is pending. Complete the required task within {time} to stay in this group.**\n\n"
    "Click the button below to continue."
)


async def _send_welcome(
    client: Client,
    chat_id: int,
    user,
    chat_doc: dict,
    preview: bool = False,
):
    s = chat_doc["settings"]
    w = s.get("welcome", {})

    bot_username = await get_bot_username(client)
    user_id = user.id
    orig_chat_id = chat_doc["chat_id"]

    ref_link = f"https://t.me/{bot_username}?start=ref_{orig_chat_id}_{user_id}"
    user_invite_link = (
        f"https://t.me/{bot_username}?start=join_{_encode_id(str(orig_chat_id))}"
    )
    time_human = seconds_to_human(s["ban_after_seconds"])
    mention = f"[{user.first_name}](tg://user?id={user_id})"

    encoded_ref = quote(ref_link)
    share_text = quote("Join this group via my referral link!")
    share_url = f"https://t.me/share/url?url={encoded_ref}&text={share_text}"

    raw_text = w.get("text") or DEFAULT_WELCOME_TEXT
    text = raw_text.format(
        name=user.first_name,
        mention=mention,
        ref_link=ref_link,
        time=time_human,
        ref_count=s["referral_count"],
    )
    if preview:
        text = f"👁 **Preview:**\n\n{text}"

    custom_btns = w.get("buttons") or []
    button_rows = [
        [InlineKeyboardButton(b["text"], url=b["url"])] for b in custom_btns
    ]
    button_rows += [
        [InlineKeyboardButton("Verify Access", url=user_invite_link)],
    ]
    markup = InlineKeyboardMarkup(button_rows)

    media = w.get("media")
    try:
        if media and not preview:
            mtype = media.get("type")
            fid = media.get("file_id")
            if mtype == "photo":
                sent = await client.send_photo(chat_id, fid, caption=text, reply_markup=markup)
            elif mtype == "video":
                sent = await client.send_video(chat_id, fid, caption=text, reply_markup=markup)
            elif mtype == "animation":
                sent = await client.send_animation(chat_id, fid, caption=text, reply_markup=markup)
            else:
                sent = await client.send_message(
                    chat_id, text, reply_markup=markup, disable_web_page_preview=True
                )
        else:
            sent = await client.send_message(
                chat_id, text, reply_markup=markup, disable_web_page_preview=True
            )
        return sent.id
    except Exception as e:
        log.error(f"Failed to send welcome in {chat_id}: {e}")
        return None


async def schedule_ban(client: Client, chat_id: int, user_id: int, delay_seconds: int):
    await asyncio.sleep(delay_seconds)
    member = await get_member(chat_id, user_id)
    if not member:
        return
    if member.get("completed") or member.get("banned"):
        return

    chat_doc = await get_chat_doc(chat_id)
    if not chat_doc:
        return
    if not chat_doc["settings"].get("ban_enabled", True):
        return

    try:
        await client.ban_chat_member(chat_id, user_id)
        await client.unban_chat_member(chat_id, user_id)
        await set_member(chat_id, user_id, {"banned": True})
        log.info(f"Banned user {user_id} from {chat_id}")
    except Exception as e:
        log.error(f"Ban failed {user_id} from {chat_id}: {e}")


# --------------------------------------------------------------------------
# Connect flow — reuses the shared Connections hub (/connect)
# --------------------------------------------------------------------------
async def _enable_refchat(client: Client, user_id: int, chat: dict):
    """Turn on referral verification for one of the user's connected chats."""
    chat_id = chat["chat_id"]
    title = chat.get("title") or str(chat_id)

    if not await check_bot_admin(client, chat_id):
        return f"❌ I'm not an admin in **{title}**. Make the bot admin, then try again."

    try:
        invite = await client.create_chat_invite_link(chat_id)
        invite_link = invite.invite_link
    except Exception:
        invite_link = ""

    await connect_chat(user_id, chat_id, title, invite_link)
    cache_invalidate(chat_id)
    return (
        f"Connected: **{title}**\n"
        f"ID: `{chat_id}`\n\n"
        "Referral verification is ON.\n"
        "Use /refsettings to configure it."
    )


@app.on_message(filters.command("refconnect") & filters.private, group=0)
async def refconnect_handler(client: Client, message: Message):
    user_id = message.from_user.id
    chats = await get_connections(user_id)
    if not chats:
        return await message.reply(
            "No chats connected yet.\n\n"
            "First link the group: run /connect inside the group as admin "
            "(or /connect <chat_id> in PM).\n"
            "Then run /refconnect again, or /refconnect <chat_id>."
        )

    args = message.text.split()
    if len(args) == 2:
        try:
            chat_id = int(args[1])
        except ValueError:
            return await message.reply("Chat ID must be a number.")
        chat = next((c for c in chats if c["chat_id"] == chat_id), None)
        if not chat:
            return await message.reply(
                "That chat is not in your connections. Use /connect <chat_id> first."
            )
        return await message.reply(await _enable_refchat(client, user_id, chat))

    buttons = [
        [
            InlineKeyboardButton(
                c["title"], callback_data=f"refconnect_pick:{c['chat_id']}"
            )
        ]
        for c in chats
    ]
    await message.reply(
        "Pick which connected chat to enable referral verification on:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


@app.on_callback_query(filters.regex(r"^refconnect_pick:(-?\d+)$"))
async def refconnect_pick(client: Client, query: CallbackQuery):
    chat_id = int(query.matches[0].group(1))
    chats = await get_connections(query.from_user.id)
    chat = next((c for c in chats if c["chat_id"] == chat_id), None)
    if not chat:
        return await query.answer("That chat is no longer connected.", show_alert=True)
    await query.answer()
    result = await _enable_refchat(client, query.from_user.id, chat)
    await query.message.reply(result)


@app.on_message(
    filters.private & filters.text & ~filters.command(["start", "refconnect", "refsettings"]),
    group=1,
)
async def fsm_text_handler(client: Client, message: Message):
    uid = message.from_user.id
    state = SETTINGS_STATE.get(uid)
    if not state:
        return

    step = state.get("step")
    text = message.text.strip()

    if text == "/cancel":
        SETTINGS_STATE.pop(uid, None)
        return await message.reply("Cancelled.")
    if text.startswith("/"):
        # Commands are never consumed as configuration input.
        return

    if step == "await_ban_time":
        t = text.lower()
        try:
            if t.endswith("d"):
                secs = int(t[:-1]) * 86400
            elif t.endswith("h"):
                secs = int(t[:-1]) * 3600
            elif t.endswith("m"):
                secs = int(t[:-1]) * 60
            else:
                raise ValueError
            if secs < 60:
                raise ValueError
        except ValueError:
            await message.reply("❌ Invalid. Use `1d`, `6h`, or `30m`. Try again:")
            return

        chat_doc = await get_chat_doc(state["chat_id"])
        s = chat_doc["settings"]
        s["ban_after_seconds"] = secs
        await update_chat_settings(state["chat_id"], s)
        chat_doc["settings"] = s
        cache_set(state["chat_id"], chat_doc)
        state["step"] = None
        await _show_settings_menu(client, message, chat_doc, edit=False)

    elif step == "await_ref_count":
        try:
            count = int(text)
            if count < 1:
                raise ValueError
        except ValueError:
            await message.reply("❌ Invalid. Send a number >= 1:")
            return

        chat_doc = await get_chat_doc(state["chat_id"])
        s = chat_doc["settings"]
        s["referral_count"] = count
        await update_chat_settings(state["chat_id"], s)
        chat_doc["settings"] = s
        cache_set(state["chat_id"], chat_doc)
        state["step"] = None
        await _show_settings_menu(client, message, chat_doc, edit=False)

    elif step == "await_welcome_text":
        chat_doc = await get_chat_doc(state["chat_id"])
        s = chat_doc["settings"]
        s.setdefault("welcome", {})["text"] = text
        await update_chat_settings(state["chat_id"], s)
        chat_doc["settings"] = s
        cache_set(state["chat_id"], chat_doc)
        state["step"] = None
        await message.reply("Welcome text updated.")
        await _show_welcome_menu(client, message, chat_doc, edit=False)

    elif step == "await_welcome_buttons":
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        parsed = []
        errors = []
        for line in lines:
            if "|" not in line:
                errors.append(line)
                continue
            parts = line.split("|", 1)
            btn_text = parts[0].strip()
            btn_url = parts[1].strip()
            if not btn_text or not btn_url.startswith("http"):
                errors.append(line)
                continue
            parsed.append({"text": btn_text, "url": btn_url})

        if errors:
            await message.reply(
                "❌ Invalid lines (skipped):\n" + "\n".join(f"`{e}`" for e in errors) +
                "\n\nFormat: `Button Text | https://url.com`"
            )
            if not parsed:
                return

        chat_doc = await get_chat_doc(state["chat_id"])
        s = chat_doc["settings"]
        s.setdefault("welcome", {})["buttons"] = parsed
        await update_chat_settings(state["chat_id"], s)
        chat_doc["settings"] = s
        cache_set(state["chat_id"], chat_doc)
        state["step"] = None
        await message.reply(f"{len(parsed)} button(s) saved.")
        await _show_welcome_menu(client, message, chat_doc, edit=False)


@app.on_message(
    filters.private & (filters.photo | filters.video | filters.animation),
    group=1,
)
async def fsm_media_handler(client: Client, message: Message):
    uid = message.from_user.id
    state = SETTINGS_STATE.get(uid)
    if not state or state.get("step") != "await_welcome_media":
        return

    if message.photo:
        media_type = "photo"
        file_id = message.photo.file_id
    elif message.video:
        media_type = "video"
        file_id = message.video.file_id
    elif message.animation:
        media_type = "animation"
        file_id = message.animation.file_id
    else:
        return

    chat_doc = await get_chat_doc(state["chat_id"])
    s = chat_doc["settings"]
    s.setdefault("welcome", {})["media"] = {"type": media_type, "file_id": file_id}
    await update_chat_settings(state["chat_id"], s)
    chat_doc["settings"] = s
    cache_set(state["chat_id"], chat_doc)
    state["step"] = None
    await message.reply(f"Welcome {media_type} saved.")
    await _show_welcome_menu(client, message, chat_doc, edit=False)


# --------------------------------------------------------------------------
# Settings menus
# --------------------------------------------------------------------------
@app.on_message(filters.command("refsettings") & filters.private, group=0)
async def settings_handler(client: Client, message: Message):
    chats = await get_user_refchats(message.from_user.id)
    if not chats:
        await message.reply("No referral-enabled chats. Use /refconnect first.")
        return

    buttons = [
        [InlineKeyboardButton(c["title"], callback_data=f"refsettings_chat_{c['chat_id']}")]
        for c in chats
    ]
    await message.reply(
        "Select chat to configure:", reply_markup=InlineKeyboardMarkup(buttons)
    )


@app.on_callback_query(filters.regex(r"^refsettings_chat_(-?\d+)$"))
async def settings_chat_select(client: Client, query: CallbackQuery):
    chat_id = int(query.matches[0].group(1))
    chat_doc = await get_chat_doc(chat_id)
    if not chat_doc:
        await query.answer("Chat not found.", show_alert=True)
        return
    SETTINGS_STATE[query.from_user.id] = {"chat_id": chat_id, "step": None}
    await _show_settings_menu(client, query, chat_doc, edit=True)


async def _show_settings_menu(client, event, chat_doc: dict, edit: bool = True):
    s = chat_doc["settings"]
    from wbb.core.ui import divider, status

    time_human = seconds_to_human(s["ban_after_seconds"])
    buttons = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"Ban: {status(s['ban_enabled'])}", callback_data="toggle_ban")],
            [InlineKeyboardButton(f"⏱ Ban After: {time_human}", callback_data="set_ban_time")],
            [InlineKeyboardButton(f"👥 Referrals Needed: {s['referral_count']}", callback_data="set_ref_count")],
            [InlineKeyboardButton("💬 Welcome Message", callback_data="welcome_settings")],
            [
                InlineKeyboardButton("🔙 Settings", callback_data=f"cfg_back:{chat_doc['chat_id']}"),
                InlineKeyboardButton("❌ Close", callback_data="settings_close"),
            ],
        ]
    )
    text = (
        f"👥 **Referral Verify** — **{chat_doc['title']}**\n"
        f"`{chat_doc['chat_id']}`\n"
        f"{divider()}\n"
        f"Ban: {status(s['ban_enabled'])}\n"
        f"Ban after: **{time_human}**\n"
        f"Referrals needed: **{s['referral_count']}**\n"
        f"{divider()}\n"
        "New members must collect referrals before their membership is "
        "confirmed, otherwise they are banned after the deadline."
    )
    if edit and hasattr(event, "edit_message_text"):
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(event, text, reply_markup=buttons)
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=buttons)
    else:
        await event.reply(text, reply_markup=buttons)


async def render_settings(client, event, chat_id: int, edit: bool = True):
    """Open the referral settings menu for a chat (used by /refsettings and
    by the unified /settings hub).
    """
    chat_doc = await get_chat_doc(chat_id)
    if not chat_doc:
        return await event.message.reply(
            "Referral verification is not enabled for this chat. "
            "Use /refconnect to enable it first."
        )
    SETTINGS_STATE[event.from_user.id] = {"chat_id": chat_id, "step": None}
    await _show_settings_menu(client, event, chat_doc, edit=edit)


async def _show_welcome_menu(client, event, chat_doc: dict, edit: bool = True):
    s = chat_doc["settings"]
    w = s.get("welcome", {})
    has_text = "✅" if w.get("text") else "❌"
    has_media = "✅" if w.get("media") else "❌"
    has_buttons = "✅" if w.get("buttons") else "❌"

    buttons = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"{has_text} Edit Text", callback_data="welcome_set_text")],
            [InlineKeyboardButton(f"{has_media} Set Photo/Video", callback_data="welcome_set_media")],
            [InlineKeyboardButton(f"{has_buttons} Set Buttons", callback_data="welcome_set_buttons")],
            [InlineKeyboardButton("🗑 Clear Media", callback_data="welcome_clear_media")],
            [InlineKeyboardButton("🗑 Clear Buttons", callback_data="welcome_clear_buttons")],
            [InlineKeyboardButton("👁 Preview", callback_data="welcome_preview")],
            [InlineKeyboardButton("◀️ Back", callback_data=f"refsettings_chat_{chat_doc['chat_id']}")],
        ]
    )
    text = (
        f"💬 Welcome Message — **{chat_doc['title']}**\n\n"
        f"Text: {has_text}\n"
        f"Media: {has_media}\n"
        f"Buttons: {has_buttons}\n\n"
        "Variables you can use in text:\n"
        "`{name}` — user's first name\n"
        "`{mention}` — clickable mention\n"
        "`{ref_link}` — referral link\n"
        "`{time}` — ban deadline time\n"
        "`{ref_count}` — referrals needed"
    )
    if edit and hasattr(event, "edit_message_text"):
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(event, text, reply_markup=buttons)
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=buttons)
    else:
        await event.reply(text, reply_markup=buttons)


@app.on_callback_query(filters.regex(r"^toggle_ban$"))
async def toggle_ban(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    chat_doc = await get_chat_doc(state["chat_id"])
    s = chat_doc["settings"]
    s["ban_enabled"] = not s["ban_enabled"]
    await update_chat_settings(state["chat_id"], s)
    chat_doc["settings"] = s
    cache_set(state["chat_id"], chat_doc)
    await _show_settings_menu(client, query, chat_doc, edit=True)


@app.on_callback_query(filters.regex(r"^set_ban_time$"))
async def set_ban_time_prompt(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    state["step"] = "await_ban_time"
    await query.message.reply(
        "Send ban time. Examples:\n"
        "`1d` = 1 day\n`6h` = 6 hours\n`30m` = 30 minutes"
    )
    await query.answer()


@app.on_callback_query(filters.regex(r"^set_ref_count$"))
async def set_ref_count_prompt(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    state["step"] = "await_ref_count"
    await query.message.reply("Send number of referrals required (e.g. `3`):")
    await query.answer()


@app.on_callback_query(filters.regex(r"^settings_close$"))
async def settings_close(client: Client, query: CallbackQuery):
    SETTINGS_STATE.pop(query.from_user.id, None)
    from wbb.core.ui import safe_delete

    await safe_delete(query.message)


@app.on_callback_query(filters.regex(r"^welcome_settings$"))
async def welcome_settings_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    chat_doc = await get_chat_doc(state["chat_id"])
    await _show_welcome_menu(client, query, chat_doc, edit=True)


@app.on_callback_query(filters.regex(r"^welcome_set_text$"))
async def welcome_set_text_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    state["step"] = "await_welcome_text"
    await query.message.reply(
        "Send the new welcome message text.\n\n"
        "Available variables:\n"
        "`{name}` `{mention}` `{ref_link}` `{time}` `{ref_count}`"
    )
    await query.answer()


@app.on_callback_query(filters.regex(r"^welcome_set_media$"))
async def welcome_set_media_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    state["step"] = "await_welcome_media"
    await query.message.reply("Send a photo, video, or GIF to use as welcome media:")
    await query.answer()


@app.on_callback_query(filters.regex(r"^welcome_set_buttons$"))
async def welcome_set_buttons_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    state["step"] = "await_welcome_buttons"
    await query.message.reply(
        "Send buttons, one per line:\n"
        "`Button Label | https://url.com`\n\n"
        "Example:\n"
        "`Join Channel | https://t.me/mychannel`\n"
        "`Our Website | https://example.com`"
    )
    await query.answer()


@app.on_callback_query(filters.regex(r"^welcome_clear_media$"))
async def welcome_clear_media_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    chat_doc = await get_chat_doc(state["chat_id"])
    s = chat_doc["settings"]
    s.setdefault("welcome", {})["media"] = None
    await update_chat_settings(state["chat_id"], s)
    chat_doc["settings"] = s
    cache_set(state["chat_id"], chat_doc)
    await query.answer("Media cleared.")
    await _show_welcome_menu(client, query, chat_doc, edit=True)


@app.on_callback_query(filters.regex(r"^welcome_clear_buttons$"))
async def welcome_clear_buttons_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    chat_doc = await get_chat_doc(state["chat_id"])
    s = chat_doc["settings"]
    s.setdefault("welcome", {})["buttons"] = []
    await update_chat_settings(state["chat_id"], s)
    chat_doc["settings"] = s
    cache_set(state["chat_id"], chat_doc)
    await query.answer("Buttons cleared.")
    await _show_welcome_menu(client, query, chat_doc, edit=True)


@app.on_callback_query(filters.regex(r"^welcome_preview$"))
async def welcome_preview_cb(client: Client, query: CallbackQuery):
    state = SETTINGS_STATE.get(query.from_user.id)
    if not state:
        await query.answer("Start from /refsettings.", show_alert=True)
        return
    chat_doc = await get_chat_doc(state["chat_id"])
    await _send_welcome(client, query.message.chat.id, query.from_user, chat_doc, preview=True)
    await query.answer("Preview sent!")


# --------------------------------------------------------------------------
# Member join handling
# --------------------------------------------------------------------------
_LAST_WELCOME: dict = {}
_LAST_COMPLETED: dict = {}


@app.on_message(filters.new_chat_members, group=0)
async def member_join_handler(client: Client, message: Message):
    chat_id = message.chat.id
    chat_doc = await get_chat_doc(chat_id)
    if not chat_doc:
        return

    # delete previous welcome message for this chat
    last_msg_id = _LAST_WELCOME.get(chat_id)
    if last_msg_id:
        try:
            await client.delete_messages(chat_id, last_msg_id)
        except Exception:
            pass
        _LAST_WELCOME.pop(chat_id, None)

    for user in message.new_chat_members:
        if user.is_bot:
            continue

        user_id = user.id
        s = chat_doc["settings"]
        ban_after = s["ban_after_seconds"]
        deadline_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(
            seconds=ban_after
        )
        deadline_ts = int(deadline_dt.timestamp())

        existing_member = await get_member(chat_id, user_id)
        was_completed = bool(existing_member) and existing_member.get("completed", False)

        try:
            user_specific_link = await client.create_chat_invite_link(
                chat_id, member_limit=s["referral_count"]
            )
            raw_invite_link = user_specific_link.invite_link
        except Exception as e:
            log.error(
                f"Failed to create invite link for {user_id} in {chat_id}: {e}"
            )
            raw_invite_link = chat_doc.get("invite_link", "")

        await refmembers.update_one(
            {"chat_id": chat_id, "user_id": user_id},
            {
                "$set": {
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "invite_link": raw_invite_link,
                    "deadline_ts": deadline_ts,
                    "completed": was_completed,
                    "banned": False,
                    "join_msg_id": None,
                }
            },
            upsert=True,
        )

        msg_id = await _send_welcome(client, chat_id, user, chat_doc)
        if msg_id:
            await set_member(chat_id, user_id, {"join_msg_id": msg_id})
            _LAST_WELCOME[chat_id] = msg_id

        asyncio.create_task(schedule_ban(client, chat_id, user_id, ban_after))


# --------------------------------------------------------------------------
# Deep links: start=ref_* and start=join_*
# (wbb's own /start handler runs first and ignores unknown params)
# --------------------------------------------------------------------------
@app.on_message(filters.command("start") & filters.private, group=1)
async def start_deep_link(client: Client, message: Message):
    if len(message.command) < 2:
        return

    param = message.command[1]

    if param.startswith("join_"):
        parts = param.split("_", 1)
        if len(parts) != 2:
            return
        try:
            chat_id = int(_decode_id(parts[1]))
        except Exception:
            return
        user_id = message.from_user.id

        chat_doc = await get_chat_doc(chat_id)
        if not chat_doc:
            await message.reply("This group is no longer connected to the bot.")
            return

        s = chat_doc["settings"]
        bot_username = await get_bot_username(client)
        ref_token = _encode_id(f"{chat_id}_{user_id}")
        ref_link = f"https://t.me/{bot_username}?start=ref_{ref_token}"
        ref_done = await count_referrals(user_id, chat_id)
        ref_needed = s["referral_count"]
        remaining = max(0, ref_needed - ref_done)
        completed = remaining == 0

        if completed:
            await message.reply(
                f"Your status in **{chat_doc['title']}**:\n\n"
                f"Referrals: {ref_done}/{ref_needed}\n\n"
                f"**TASK COMPLETED — YOUR MEMBERSHIP IS CONFIRMED**",
                reply_markup=_join_markup(chat_doc.get("invite_link", "")),
            )
        else:
            encoded_ref = quote(ref_link)
            share_text = quote("Join this group via my referral link!")
            share_url = f"https://t.me/share/url?url={encoded_ref}&text={share_text}"
            await message.reply(
                f"Your status in **{chat_doc['title']}**:\n\n"
                f"Referrals: {ref_done}/{ref_needed} — {remaining} referral(s) remaining\n\n"
                f"Share your link to avoid being banned:",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("Share Referral Link", url=share_url)],
                    ]
                ),
            )

    elif param.startswith("ref_"):
        parts = param.split("_", 1)
        if len(parts) != 2:
            return
        try:
            decoded = _decode_id(parts[1])
            chat_id_s, referrer_id_s = decoded.split("_")
            chat_id, referrer_id = int(chat_id_s), int(referrer_id_s)
        except Exception:
            return

        chat_doc = await get_chat_doc(chat_id)
        if not chat_doc:
            await message.reply("This group is no longer connected.")
            return

        joiner_id = message.from_user.id
        if joiner_id == referrer_id:
            await message.reply("Can't refer yourself.")
            return

        existing = await refreferrals.find_one(
            {
                "referrer_id": referrer_id,
                "referred_id": joiner_id,
                "chat_id": chat_id,
            }
        )
        if not existing:
            await add_referral(referrer_id, joiner_id, chat_id)

            s = chat_doc["settings"]
            ref_needed = s["referral_count"]
            ref_done = await count_referrals(referrer_id, chat_id)
            remaining = max(0, ref_needed - ref_done)

            try:
                if remaining == 0:
                    await set_member(chat_id, referrer_id, {"completed": True})

                    referrer_member = await get_member(chat_id, referrer_id)
                    old_link = referrer_member.get("invite_link") if referrer_member else None

                    if old_link:
                        try:
                            await client.revoke_chat_invite_link(chat_id, old_link)
                        except Exception as e:
                            log.error(
                                f"Failed to revoke invite link for {referrer_id}: {e}"
                            )

                    try:
                        perm_invite = await client.create_chat_invite_link(chat_id)
                        perm_link = perm_invite.invite_link
                        await set_member(chat_id, referrer_id, {"invite_link": perm_link})
                    except Exception as e:
                        log.error(
                            f"Failed to create permanent invite for {referrer_id}: {e}"
                        )
                        perm_link = chat_doc.get("invite_link", "")

                    try:
                        await client.send_message(
                            referrer_id,
                            f"**TASK COMPLETED**\n\n"
                            f"You have successfully referred enough members to **{chat_doc['title']}**.\n\n"
                            f"Your membership is now confirmed. Use the link below to join:",
                            reply_markup=_join_markup(perm_link),
                        )
                    except Exception as e:
                        log.error(
                            f"Failed to send completion message to {referrer_id}: {e}"
                        )

                    try:
                        referrer_user = await client.get_users(referrer_id)
                        mention = f"[{referrer_user.first_name}](tg://user?id={referrer_id})"
                    except Exception:
                        mention = f"User {referrer_id}"

                    last_comp_id = _LAST_COMPLETED.get(chat_id)
                    if last_comp_id:
                        try:
                            await client.delete_messages(chat_id, last_comp_id)
                        except Exception:
                            pass

                    try:
                        comp_msg = await client.send_message(
                            chat_id,
                            f"**MEMBERSHIP CONFIRMED**\n\n"
                            f"{mention} has completed the referral task and is now a verified member.",
                        )
                        _LAST_COMPLETED[chat_id] = comp_msg.id
                    except Exception as e:
                        log.error(
                            f"Failed to send completion announcement in {chat_id}: {e}"
                        )

                else:
                    await client.send_message(
                        referrer_id,
                        f"Someone joined via your link in **{chat_doc['title']}**!\n"
                        f"{remaining} more referral(s) needed.",
                    )
            except Exception as e:
                log.error(f"Failed to notify referrer {referrer_id}: {e}")

        referrer_member = await get_member(chat_id, referrer_id)
        joiner_invite = (
            referrer_member.get("invite_link", chat_doc.get("invite_link", ""))
            if referrer_member
            else chat_doc.get("invite_link", "")
        )
        await message.reply(
            f"You were referred to **{chat_doc['title']}**!\n\n"
            f"Click below to join:",
            reply_markup=_join_markup(joiner_invite),
        )


__MODULE__ = "Referral Verify"
__HELP__ = """
/refconnect - Enable referral verification for one of your connected chats. First link the group with /connect, then run /refconnect (or /refconnect <chat_id>) in PM.

/refsettings - Configure the referral rules for your referral-enabled chats (in PM).

**How it works:**
1. You join a group that uses this feature.
2. The bot sends you a personal referral link.
3. Share that link with friends and get them to click it.
4. Once you hit the required referral count your membership is confirmed;
   otherwise you are banned after the deadline.
"""
