from pyrogram import filters
from pyrogram.enums import ChatType
from pyrogram.types import Message

from wbb import SUDOERS, app, approved_chats
from wbb.core.decorators.errors import capture_err
from wbb.utils.dbfunctions import (
    approve_chat as db_approve_chat,
    disapprove_chat as db_disapprove_chat,
    get_approved_chats,
)

__MODULE__ = "Approved Chats"
__HELP__ = """
**THIS MODULE IS ONLY FOR DEVS**

In whitelist mode (APPROVED_CHATS_ONLY=True) the bot ignores every
group/channel unless that chat is approved here. Private chats and sudo
users are never blocked.

/approvechat [CHAT_ID] - Approve a chat. Run it inside the group, or
    pass the chat id when used in PM.
/disapprovechat [CHAT_ID] - Remove a chat from the approved list.
/approvedchats - List all approved chats.
"""


@app.on_message(filters.command("approvechat") & SUDOERS)
@capture_err
async def approve_chat_func(_, message: Message):
    if message.chat.type != ChatType.PRIVATE:
        chat_id = message.chat.id
    elif len(message.command) != 2:
        return await message.reply_text(
            "**Usage:**\\n/approvechat [CHAT_ID]"
        )
    else:
        chat_id = int(message.command[1])
    if chat_id in approved_chats:
        return await message.reply_text("Chat is already approved.")
    await db_approve_chat(chat_id)
    approved_chats.add(chat_id)
    await message.reply_text(f"Chat `{chat_id}` has been approved.")


@app.on_message(filters.command("disapprovechat") & SUDOERS)
@capture_err
async def disapprove_chat_func(_, message: Message):
    if message.chat.type != ChatType.PRIVATE:
        chat_id = message.chat.id
    elif len(message.command) != 2:
        return await message.reply_text(
            "**Usage:**\\n/disapprovechat [CHAT_ID]"
        )
    else:
        chat_id = int(message.command[1])
    if chat_id not in approved_chats:
        return await message.reply_text("Chat is not approved.")
    await db_disapprove_chat(chat_id)
    approved_chats.discard(chat_id)
    await message.reply_text(f"Chat `{chat_id}` is no longer approved.")


@app.on_message(filters.command("approvedchats") & SUDOERS)
@capture_err
async def approved_chats_func(_, message: Message):
    text = ""
    for count, chat_id in enumerate(sorted(await get_approved_chats()), 1):
        try:
            title = (await app.get_chat(chat_id)).title
        except Exception:
            title = "Private"
        text += f"**{count}. {title}** [`{chat_id}`]\\n"
    if text == "":
        return await message.reply_text("No approved chats found.")
    await message.reply_text(text)
