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
# Connections hub — the single place that stores "which chats has this user
# linked to their account". Both the Bulk Send (/send) and the Recurring
# Messages (/rconfig) modules reuse these connections, so there is exactly
# one /connect, one /connections and one database collection.
#
#   /connect      - Link a group/channel to your account (run it in the
#                   group/channel as admin, or /connect <chat_id> in PM).
#   /disconnect   - Unlink a chat (in PM).
#   /connections  - List your chats, pick the "active" one (in PM).

from pyrogram import filters, types, enums
from pyrogram.enums import ChatMemberStatus

from wbb import app, db

__MODULE__ = "Connections"
__HELP__ = """
/connect - Connect a group or channel to your account (run it inside the group as admin, or /connect <chat_id> in PM). The connected chat becomes your active chat.

/connections - List all your connected chats and pick the active one (in PM).

/disconnect <chat_id> - Unlink a chat (in PM).

**Reused by:** Bulk Send (/send), Recurring Messages (/rconfig), Referral Verify (/refconnect), Auto Delete (/adconfig), Auto Accept (/aaconfig) and Welcome/Goodbye (/welcomeconfig, /goodbyeconfig).
"""

connectionsdb = db.connections  # user_id -> {"chats": [...], "active": chat_id}


# --------------------------------------------------------------------------
# Shared helpers (used by other modules)
# --------------------------------------------------------------------------
async def is_admin(client, chat_id: int, user_id: int) -> bool:
    from wbb import SUDOERS

    if user_id in SUDOERS:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


async def get_connections(user_id: int) -> list:
    doc = await connectionsdb.find_one({"user_id": user_id})
    if not doc:
        return []
    return doc.get("chats", [])


async def add_connection(user_id: int, chat: dict, make_active: bool = True):
    doc = await connectionsdb.find_one({"user_id": user_id})
    chats = doc.get("chats", []) if doc else []
    # Replace by chat_id so reconnecting never creates duplicates.
    chats = [c for c in chats if c["chat_id"] != chat["chat_id"]]
    chats.append(chat)
    await connectionsdb.update_one(
        {"user_id": user_id}, {"$set": {"chats": chats}}, upsert=True
    )
    if make_active:
        await set_active_chat(user_id, chat["chat_id"])


async def remove_connection(user_id: int, chat_id: int):
    doc = await connectionsdb.find_one({"user_id": user_id})
    if not doc:
        return
    chats = [c for c in doc.get("chats", []) if c["chat_id"] != chat_id]
    active = doc.get("active")
    if active == chat_id:
        active = chats[0]["chat_id"] if chats else None
    await connectionsdb.update_one(
        {"user_id": user_id},
        {"$set": {"chats": chats, "active": active}},
        upsert=True,
    )


async def set_active_chat(user_id: int, chat_id):
    await connectionsdb.update_one(
        {"user_id": user_id}, {"$set": {"active": chat_id}}, upsert=True
    )


async def get_active_chat(user_id: int):
    doc = await connectionsdb.find_one({"user_id": user_id})
    if not doc:
        return None
    return doc.get("active")


# --------------------------------------------------------------------------
# /connect
# --------------------------------------------------------------------------
@app.on_message(filters.command("connect"))
async def connect_handler(client, message: types.Message):
    user_id = message.from_user.id if message.from_user else None
    if user_id is None:
        return await message.reply(
            "I can't see who sent this (anonymous admin?).\n"
            "Run /connect in a group as a visible admin, or use /connect <chat_id> in PM."
        )
    chat_id = None
    title = None
    chat_type = None

    if message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        if not await is_admin(client, message.chat.id, user_id):
            return await message.reply("Only group admins can connect this group.")
        chat_id = message.chat.id
        title = message.chat.title or str(chat_id)
        chat_type = message.chat.type.value
    elif message.chat.type == enums.ChatType.CHANNEL:
        if not await is_admin(client, message.chat.id, user_id):
            return await message.reply("Only channel admins can connect this channel.")
        chat_id = message.chat.id
        title = message.chat.title or str(chat_id)
        chat_type = message.chat.type.value
    elif message.chat.type == enums.ChatType.PRIVATE:
        if message.reply_to_message and message.reply_to_message.forward_from_chat:
            chat = message.reply_to_message.forward_from_chat
            chat_id = chat.id
            title = chat.title or str(chat_id)
            chat_type = chat.type.value
        else:
            parts = message.text.split()
            if len(parts) != 2:
                return await message.reply(
                    "Usage: /connect <chat_id> (in PM) or run /connect inside the group."
                )
            try:
                chat_id = int(parts[1])
            except ValueError:
                return await message.reply("Chat ID must be a number.")
            try:
                chat = await client.get_chat(chat_id)
                title = chat.title or str(chat_id)
                chat_type = chat.type.value
            except Exception:
                return await message.reply(
                    "Invalid chat ID or the bot is not a member of that chat."
                )
        if not await is_admin(client, chat_id, user_id):
            return await message.reply(
                "You must be an admin of that chat (and the bot must be admin too)."
            )
    else:
        return await message.reply("Use this command in a group/channel or in PM.")

    await add_connection(
        user_id,
        {"chat_id": chat_id, "title": title, "type": chat_type},
        make_active=True,
    )
    await message.reply(
        f"Connected to **{title}** (`{chat_id}`).\n"
        "It is now your active chat — use /rconfig (recurring messages) or /send (bulk send)."
    )


# --------------------------------------------------------------------------
# /disconnect
# --------------------------------------------------------------------------
@app.on_message(filters.command("disconnect") & filters.private)
async def disconnect_handler(client, message: types.Message):
    parts = message.text.split()
    if len(parts) != 2:
        return await message.reply("Usage: /disconnect <chat_id>")
    try:
        chat_id = int(parts[1])
    except ValueError:
        return await message.reply("Chat ID must be a number.")
    chats = await get_connections(message.from_user.id)
    if chat_id not in [c["chat_id"] for c in chats]:
        return await message.reply("That chat is not connected.")
    await remove_connection(message.from_user.id, chat_id)
    # Stop the chat's recurring messages, referral verification and
    # auto-delete too.
    try:
        from wbb.modules import recurring as recurring_module

        await recurring_module.deactivate_chat(chat_id)
    except Exception:
        pass
    try:
        from wbb.modules import referral as referral_module

        await referral_module.disable_chat(chat_id)
    except Exception:
        pass
    try:
        from wbb.modules import auto_delete as auto_delete_module

        await auto_delete_module.disable_chat(chat_id)
    except Exception:
        pass
    try:
        from wbb.modules import auto_accept as auto_accept_module

        await auto_accept_module.disable_chat(chat_id)
    except Exception:
        pass
    try:
        from wbb.modules import welcome_goodbye as wg_module

        await wg_module.disable_chat(chat_id)
    except Exception:
        pass
    await message.reply(
        f"Disconnected `{chat_id}`.\n"
        "(Its recurring messages, referral verification, auto-delete, "
        "auto-accept and welcome/goodbye were stopped.)"
    )


# --------------------------------------------------------------------------
# /connections
# --------------------------------------------------------------------------
async def _render_connections(user_id: int):
    chats = await get_connections(user_id)
    active = await get_active_chat(user_id)
    if not chats:
        return (
            "You do not have any chats connected!\nUse /connect to connect a chat.",
            None,
        )
    text = "**Your connected chats** (tap one to make it active):\n\n"
    buttons = []
    for c in chats:
        mark = "✅ " if c["chat_id"] == active else ""
        text += f"{mark}- {c['title']} (`{c['chat_id']}`)\n"
        buttons.append(
            [
                types.InlineKeyboardButton(
                    f"{mark}{c['title']}", callback_data=f"select_group:{c['chat_id']}"
                )
            ]
        )
    buttons.append([types.InlineKeyboardButton("✖️ Close", callback_data="conn_close")])
    return text, types.InlineKeyboardMarkup(buttons)


@app.on_message(filters.command("connections") & filters.private)
async def connections_handler(client, message: types.Message):
    text, markup = await _render_connections(message.from_user.id)
    await message.reply(text, reply_markup=markup)


@app.on_callback_query(filters.regex(r"^(select_group|conn_close)"))
async def connections_callbacks(client, query: types.CallbackQuery):
    if query.data == "conn_close":
        await query.answer()
        from wbb.core.ui import safe_delete

        return await safe_delete(query.message)

    chat_id = int(query.data.split(":", 1)[1])
    chats = await get_connections(query.from_user.id)
    if chat_id not in [c["chat_id"] for c in chats]:
        return await query.answer("That chat is no longer connected.", show_alert=True)
    if chat_id == await get_active_chat(query.from_user.id):
        return await query.answer("That is already the active chat.")
    await set_active_chat(query.from_user.id, chat_id)
    await query.answer("Active chat set!")
    text, markup = await _render_connections(query.from_user.id)
    await query.message.edit_text(text, reply_markup=markup)
