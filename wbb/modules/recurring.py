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
# Recurring messages — ported from the "recurring-bot" codebase and adapted
# to the WilliamButcherBot framework (wbb db, app and SUDOERS).
#
# How it works:
#   1. An admin links a group with /connect (see the Connections module).
#   2. In PM they run /rconfig to open a button menu and set the text,
#      media, inline buttons, frequency, pin and auto-delete options.
#   3. The bot then posts the message to the group on a schedule using
#      APScheduler.

import asyncio
import logging
import re

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from pyrogram import Client, filters, enums
from pyrogram.errors.exceptions.bad_request_400 import MessageNotModified
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from pyrogram.enums import ChatType

from wbb import app, db
from wbb.modules.connections import get_active_chat, is_admin

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Database (MongoDB, motor async)
# --------------------------------------------------------------------------
recurringdb = db.recurring          # one document per group with its config


async def init_group(chat_id: int):
    doc = await recurringdb.find_one({"chat_id": chat_id})
    if not doc:
        await recurringdb.update_one(
            {"chat_id": chat_id},
            {
                "$set": {
                    "chat_id": chat_id,
                    "text": "",
                    "buttons": [],
                    "media": None,
                    "interval": 3600,
                    "pin": False,
                    "delete": False,
                    "active": False,
                    "last_msg_id": None,
                }
            },
            upsert=True,
        )


async def get_group(chat_id: int):
    doc = await recurringdb.find_one({"chat_id": chat_id})
    if not doc:
        await init_group(chat_id)
        doc = await recurringdb.find_one({"chat_id": chat_id})
    return doc


async def get_group_peek(chat_id: int) -> dict:
    """Read-only config — never creates a document (used by the dashboard)."""
    doc = await recurringdb.find_one({"chat_id": chat_id})
    if not doc:
        return {"chat_id": chat_id, "active": False}
    return doc


async def update_group(chat_id: int, data: dict):
    await recurringdb.update_one(
        {"chat_id": chat_id}, {"$set": data}, upsert=True
    )


async def set_status(chat_id: int, active: bool):
    await update_group(chat_id, {"active": active})


async def deactivate_chat(chat_id: int):
    """Stop any scheduled recurring message for a chat (keeps its config)."""
    remove_group_job(chat_id)
    await set_status(chat_id, False)


async def update_last_msg_id(chat_id: int, msg_id: int):
    await update_group(chat_id, {"last_msg_id": msg_id})


async def get_all_groups():
    data = []
    async for doc in recurringdb.find({"chat_id": {"$exists": 1}}):
        data.append(doc)
    return data


# --------------------------------------------------------------------------
# Scheduler
# --------------------------------------------------------------------------
scheduler = AsyncIOScheduler()


def parse_config(group_data) -> InlineKeyboardMarkup:
    buttons = group_data.get("buttons", [])
    if not buttons:
        return None
    rows = []
    for row in buttons:
        rows.append(
            [InlineKeyboardButton(b["text"], url=b["url"]) for b in row]
        )
    return InlineKeyboardMarkup(rows)


async def _send_text(client, chat_id: int, text: str, **kwargs):
    """Send recurring text, robust to empty content and parse errors.

    The stored text defaults to "" — sending that raises MESSAGE_EMPTY, and
    unescaped HTML raises a parse error. Fall back to a placeholder and, if
    the first send fails, retry as plain text.
    """
    text = text or "No message configured."
    try:
        return await client.send_message(chat_id, text, **kwargs)
    except Exception:
        kwargs.pop("parse_mode", None)
        return await client.send_message(chat_id, text, **kwargs)


def schedule_group_job(client: Client, group_data: dict):
    chat_id = group_data["chat_id"]
    interval = group_data.get("interval", 3600)

    async def job():
        group_data = await get_group(chat_id)
        last_msg_id = group_data.get("last_msg_id")
        if group_data.get("delete") and last_msg_id:
            try:
                await client.delete_messages(chat_id, last_msg_id)
            except Exception:
                pass
        media = group_data.get("media")
        if media and media.get("type"):
            mtype = media["type"]
            fid = media["file_id"]
            if mtype == "photo":
                sent = await client.send_photo(
                    chat_id,
                    fid,
                    caption=group_data.get("text") or "",
                    reply_markup=parse_config(group_data),
                    disable_notification=True,
                    parse_mode=enums.ParseMode.HTML,
                )
            elif mtype == "video":
                sent = await client.send_video(
                    chat_id,
                    fid,
                    caption=group_data.get("text") or "",
                    reply_markup=parse_config(group_data),
                    disable_notification=True,
                    parse_mode=enums.ParseMode.HTML,
                )
            elif mtype == "document":
                sent = await client.send_document(
                    chat_id,
                    fid,
                    caption=group_data.get("text") or "",
                    reply_markup=parse_config(group_data),
                    disable_notification=True,
                    parse_mode=enums.ParseMode.HTML,
                )
            else:
                sent = await _send_text(
                    client,
                    chat_id,
                    group_data.get("text"),
                    reply_markup=parse_config(group_data),
                    disable_notification=True,
                    parse_mode=enums.ParseMode.HTML,
                )
        else:
            sent = await _send_text(
                client,
                chat_id,
                group_data.get("text"),
                reply_markup=parse_config(group_data),
                disable_notification=True,
                parse_mode=enums.ParseMode.HTML,
            )
        if group_data.get("pin"):
            try:
                await client.pin_chat_message(
                    chat_id, sent.id, disable_notification=True
                )
            except Exception:
                pass
        await update_last_msg_id(chat_id, sent.id)

    scheduler.add_job(
        job,
        "interval",
        seconds=interval,
        id=str(chat_id),
        replace_existing=True,
    )


def remove_group_job(chat_id):
    try:
        scheduler.remove_job(str(chat_id))
    except Exception:
        pass


async def load_all_jobs(client: Client):
    groups = await get_all_groups()
    for g in groups:
        if g.get("active"):
            schedule_group_job(client, g)


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------
CONFIG_COMMANDS = {
    "set_text": {
        "desc": "Set the text for the recurring message. You can use standard Telegram formatting (Markdown or HTML).",
        "field": "text",
    },
    "set_buttons": {
        "desc": "Set inline buttons for the message. Provide the buttons in the format:\n<code>1stbuttonname - link</code>\n<code>join - https://example.com/2</code>\n\nTo create a new row of buttons, add an empty line between them.",
        "field": "buttons",
    },
    "set_media": {
        "desc": "Set a media file (photo, video, or document) to be sent with the message.",
        "field": "media",
    },
    "set_freq": {
        "desc": "Set the frequency of the message. Use 's' for seconds, 'm' for minutes, and 'h' for hours (e.g., <code>30s</code>, <code>10m</code>, <code>1h</code>).",
        "field": "freq",
    },
    "toggle_pin": {
        "desc": "If ON, the message will be pinned in the group each time it is sent.",
        "field": "pin",
    },
    "toggle_delete": {
        "desc": "If ON, the previous recurring message will be deleted when a new one is sent.",
        "field": "delete",
    },
}

# Only answer callbacks that belong to this module so the other
# wbb modules' buttons keep working.
CB_FILTER = filters.regex(
    r"^(set_text|set_media|set_buttons|set_freq|toggle_pin"
    r"|toggle_delete|preview|activate|deactivate|show_media|close_media"
    r"|back_config|edit_text|edit_buttons|edit_media|edit_freq|reset_text"
    r"|reset_buttons|reset_media|reset_freq|toggle_pin_action"
    r"|toggle_delete_action):-?\d+$"
)

pending_edits = {}


def register_handlers(client: Client):

    @client.on_message(filters.command("rconfig") & filters.private)
    async def config(client: Client, message: Message):
        try:
            chat_id = await get_active_chat(message.from_user.id)
            if not chat_id:
                return await message.reply(
                    "No active chat selected. Link a group with <code>/connect</code> (inside the group) or pick one with <code>/connections</code>.",
                    parse_mode=enums.ParseMode.HTML,
                )
            await render_config(client, message, chat_id, edit=False)
        except Exception as e:
            logger.error(f"Error in config: {str(e)}")
            await message.reply(
                "An error occurred while loading configuration.",
                parse_mode=enums.ParseMode.HTML,
            )

    @client.on_message(filters.command("rconfig") & filters.group)
    async def config_group(client: Client, message: Message):
        try:
            if await is_admin(client, message.chat.id, message.from_user.id):
                await message.reply(
                    "Please use the /rconfig command in private messages.",
                    parse_mode=enums.ParseMode.HTML,
                )
            else:
                await message.reply(
                    "You are not an admin or owner to use this command.",
                    parse_mode=enums.ParseMode.HTML,
                )
        except Exception as e:
            logger.error(f"Error in config_group: {str(e)}")
            await message.reply(
                "An error occurred while processing the command.",
                parse_mode=enums.ParseMode.HTML,
            )

    @client.on_message(filters.command("rviewconfig"))
    async def view_config(client: Client, message: Message):
        try:
            parts = message.text.split()
            if len(parts) != 2:
                return await message.reply("Usage: /rviewconfig group_id")
            chat_id = int(parts[1])
            data = await get_group(chat_id)
            logger.info(f"Viewing config for chat {chat_id}: {data}")
            if not data:
                return await message.reply(
                    "No configuration found for this group.",
                    parse_mode=enums.ParseMode.HTML,
                )
            try:
                chat = await client.get_chat(chat_id)
                title = chat.title or chat_id
            except Exception as e:
                logger.warning(
                    f"Failed to get chat info for group {chat_id}: {str(e)}"
                )
                title = str(chat_id)
            msg = f"<b>🔧 Current Configuration for {title}:</b>\n\n"
            msg += f"<b>📝 Text:</b> {data.get('text', 'Not set')}\n"
            msg += f"<b>🔘 Buttons:</b> {len(data.get('buttons', []))} row(s)\n"
            msg += (
                f"<b>⏱️ Interval:</b> Every {data.get('interval', 3600)//60} min(s)\n"
            )
            msg += (
                f"<b>📌 Pin Message:</b> {'✅ Enabled' if data.get('pin') else '❌ Disabled'}\n"
            )
            msg += f"<b>🗑️ Delete Previous Last Msg:</b> {'✅ Yes' if data.get('delete') else '❌ No'}\n"
            msg += f"<b>🚀 Status:</b> {'✅ Active' if data.get('active') else '❌ Inactive'}\n"
            msg += f"<b>🆔 Last Message ID:</b> {data.get('last_msg_id', 'N/A')}"
            await message.reply(msg, parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            logger.error(f"Error in view_config: {str(e)}")
            await message.reply(
                "An error occurred while viewing configuration.",
                parse_mode=enums.ParseMode.HTML,
            )

    @client.on_callback_query(CB_FILTER)
    async def handle_callbacks(client: Client, callback_query: CallbackQuery):
        try:
            data = callback_query.data
            user_id = callback_query.from_user.id
            message_id = callback_query.message.id
            chat_type = callback_query.message.chat.type
            if ":" not in data:
                return
            cmd, chat_id = data.split(":", 1)
            chat_id = int(chat_id)
            if chat_type in (ChatType.GROUP, ChatType.SUPERGROUP) and not await is_admin(
                client, chat_id, user_id
            ):
                return await callback_query.answer(
                    "Only group admins can configure.", show_alert=True
                )
            try:
                chat = await client.get_chat(chat_id)
                chat_title = chat.title or chat_id
            except Exception as e:
                logger.warning(
                    f"Failed to get chat info for group {chat_id}: {str(e)}"
                )
                chat_title = str(chat_id)

            async def show_config_menu():
                await callback_query.edit_message_text(
                    f"<b>Configuration for {chat_title}\n\n</b>",
                    reply_markup=build_config_menu(chat_id),
                    parse_mode=enums.ParseMode.HTML,
                )

            async def handle_set_command(cmd_key: str):
                group = await get_group(chat_id)
                field = CONFIG_COMMANDS[cmd_key]["field"]
                value = group.get(
                    field,
                    "Not set"
                    if field not in ("buttons", "delete", "pin")
                    else []
                    if field == "buttons"
                    else False,
                )
                value_str = (
                    value
                    if field not in ("buttons", "delete", "pin")
                    else "\n".join(
                        [
                            ", ".join([f"{b['text']} ({b['url']})" for b in row])
                            for row in value
                        ]
                    )
                    or "Not set"
                    if field == "buttons"
                    else "ON"
                    if value
                    else "OFF"
                )
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                f"Turn {'OFF' if value else 'ON'}"
                                if field in ("pin", "delete")
                                else "Edit",
                                callback_data=f"toggle_{field}_action:{chat_id}"
                                if field in ("pin", "delete")
                                else f"edit_{field}:{chat_id}",
                            ),
                            InlineKeyboardButton(
                                "Reset", callback_data=f"reset_{field}:{chat_id}"
                            ),
                        ],
                        *(
                            [
                                InlineKeyboardButton(
                                    "Show Current Media",
                                    callback_data=f"show_media:{chat_id}",
                                )
                            ]
                            if field == "media" and value
                            else []
                        ),
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await callback_query.edit_message_text(
                    f"<b>{field.capitalize()} for {chat_title}\n\n</b>\n{CONFIG_COMMANDS[cmd_key]['desc']}\n\n<b>\n\nCurrent:\n</b>\n{'Media set' if field == 'media' and value else value_str}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )

            async def handle_show_media():
                group = await get_group(chat_id)
                media = group.get("media")
                if not media:
                    await callback_query.answer("No media set.", show_alert=True)
                    return
                send_func = {
                    "photo": client.send_photo,
                    "video": client.send_video,
                    "document": client.send_document,
                }.get(media["type"])
                if send_func:
                    await send_func(
                        user_id,
                        media["file_id"],
                        caption=f"<b>Current Media for {chat_title}</b>",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Close", callback_data=f"close_media:{chat_id}"
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                else:
                    await callback_query.answer(
                        "Error displaying media.", show_alert=True
                    )

            async def handle_edit_command(field: str, prompt: str):
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"set_{field}:{chat_id}"
                            )
                        ]
                    ]
                )
                await callback_query.edit_message_text(
                    f"<b>Edit {field.capitalize()} for {chat_title}\n\n</b>\n{prompt}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )
                pending_edits[user_id] = {
                    "chat_id": chat_id,
                    "field": field,
                    "message_id": message_id,
                }

            async def handle_reset_command(field: str, default_value):
                await update_group(chat_id, {field: default_value})
                group = await get_group(chat_id)
                value = group.get(
                    field,
                    "Not set"
                    if field not in ("buttons", "delete", "pin")
                    else []
                    if field == "buttons"
                    else False,
                )
                value_str = (
                    value
                    if field not in ("buttons", "delete", "pin")
                    else "\n".join(
                        [
                            ", ".join([f"{b['text']} ({b['url']})" for b in row])
                            for row in value
                        ]
                    )
                    or "Not set"
                    if field == "buttons"
                    else "ON"
                    if value
                    else "OFF"
                )
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                f"Turn {'OFF' if value else 'ON'}"
                                if field in ("pin", "delete")
                                else "Edit",
                                callback_data=f"toggle_{field}_action:{chat_id}"
                                if field in ("pin", "delete")
                                else f"edit_{field}:{chat_id}",
                            ),
                            InlineKeyboardButton(
                                "Reset", callback_data=f"reset_{field}:{chat_id}"
                            ),
                        ],
                        *(
                            [
                                InlineKeyboardButton(
                                    "Show Current Media",
                                    callback_data=f"show_media:{chat_id}",
                                )
                            ]
                            if field == "media" and value
                            else []
                        ),
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await callback_query.edit_message_text(
                    f"<b>{field.capitalize()} for {chat_title}\n\n</b>\n{CONFIG_COMMANDS['set_' + field]['desc']}\n\n<b>\n\nCurrent:\n</b>\n{'Media set' if field == 'media' and value else value_str}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )

            async def handle_toggle_command(field: str, action: str = None):
                group = await get_group(chat_id)
                value = group.get(field, False)
                if action:
                    await update_group(chat_id, {field: not value})
                    if field == "delete" and group.get("active"):
                        group_data = await get_group(chat_id)
                        schedule_group_job(client, group_data)
                    value = not value
                status = "ON" if value else "OFF"
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                f"Turn {'OFF' if value else 'ON'}",
                                callback_data=f"toggle_{field}_action:{chat_id}",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await callback_query.edit_message_text(
                    f"<b>{field.replace('_last', '').capitalize()} for {chat_title}\n\n</b>\n{CONFIG_COMMANDS[f'toggle_{field}']['desc']}\n\n<b>\n\nCurrent:\n</b> {status}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )

            if cmd == "back_config":
                await show_config_menu()
            elif cmd == "preview":
                data = await get_group(chat_id)
                target_id = (
                    chat_id
                    if chat_type in (ChatType.GROUP, ChatType.SUPERGROUP)
                    else user_id
                )
                try:
                    if data.get("media") and data["media"].get("type"):
                        media = data["media"]
                        send_func = {
                            "photo": client.send_photo,
                            "video": client.send_video,
                            "document": client.send_document,
                        }.get(media["type"])
                        if send_func:
                            await send_func(
                                target_id,
                                media["file_id"],
                                caption=data.get("text") or "",
                                reply_markup=parse_config(data),
                                parse_mode=enums.ParseMode.HTML,
                            )
                    else:
                        await _send_text(
                            client,
                            target_id,
                            data.get("text"),
                            reply_markup=parse_config(data),
                            parse_mode=enums.ParseMode.HTML,
                        )
                except Exception as e:
                    logger.error(f"Error sending preview for chat {chat_id}: {str(e)}")
                    await callback_query.answer(
                        "Failed to send preview.", show_alert=True
                    )
            elif cmd == "activate":
                await set_status(chat_id, True)
                group_data = await get_group(chat_id)
                schedule_group_job(client, group_data)
                await client.send_message(
                    user_id if chat_type == ChatType.PRIVATE else chat_id,
                    f"<b>Success!</b>\n\nGroup <b>{chat_title}</b>\nActivated!",
                    parse_mode=enums.ParseMode.HTML,
                )
                await callback_query.answer("Activated", show_alert=True)
            elif cmd == "deactivate":
                await set_status(chat_id, False)
                remove_group_job(chat_id)
                await client.send_message(
                    user_id if chat_type == ChatType.PRIVATE else chat_id,
                    f"<b>Success!</b>\n\nGroup <b>{chat_title}</b>\nDeactivated!",
                    parse_mode=enums.ParseMode.HTML,
                )
                await callback_query.answer("Deactivated", show_alert=True)
            elif cmd == "show_media":
                await handle_show_media()
            elif cmd == "close_media":
                from wbb.core.ui import safe_delete

                await safe_delete(callback_query.message)
            elif cmd in CONFIG_COMMANDS:
                await handle_set_command(cmd)
            elif cmd.startswith("edit_"):
                field = cmd.split("_")[1]
                prompts = {
                    "text": "Send the new text for this setting. You can use standard Telegram formatting.",
                    "buttons": "Reply with the buttons in the format: <code>Button Text - URL</code>. Separate buttons with a new line. To create a new row, add an empty line.",
                    "media": "Reply with a photo, video, or document to set the media for the message.",
                    "freq": "Reply with the new frequency. Use 's' for seconds, 'm' for minutes, and 'h' for hours (e.g., <code>30s</code>, <code>10m</code>, <code>1h</code>).",
                }
                if field in ("pin", "delete"):
                    await handle_toggle_command(field, action=True)
                else:
                    await handle_edit_command(field, prompts[field])
            elif cmd.startswith("reset_"):
                field = cmd.split("_")[1]
                defaults = {
                    "text": "",
                    "buttons": [],
                    "media": None,
                    "freq": 3600,
                    "pin": False,
                    "delete": False,
                }
                await handle_reset_command(field, defaults[field])
            elif cmd.startswith("toggle_") and cmd.endswith("_action"):
                field = cmd.split("_")[1]
                await handle_toggle_command(field, action=True)
            elif cmd.startswith("toggle_"):
                field = cmd.split("_")[1]
                await handle_toggle_command(field)
            else:
                await callback_query.answer("Coming soon")
        except MessageNotModified:
            # Editing a button message with the same content (e.g. tapping
            # a button twice) — nothing to change, no error to show.
            pass
        except Exception as e:
            logger.error(f"Error in handle_callbacks: {str(e)}")
            await callback_query.answer("An error occurred.", show_alert=True)

    @client.on_message(
        filters.private & (filters.photo | filters.video | filters.document | filters.text),
        group=5,
    )
    async def reply_handler(client: Client, message: Message):
        try:
            user_id = message.from_user.id
            edit_state = pending_edits.get(user_id)
            if not edit_state:
                return
            chat_id = edit_state["chat_id"]
            field = edit_state["field"]
            message_id = edit_state["message_id"]
            del pending_edits[user_id]
            try:
                chat = await client.get_chat(chat_id)
                chat_title = chat.title or chat_id
            except Exception as e:
                logger.warning(
                    f"Failed to get chat info for group {chat_id}: {str(e)}"
                )
                chat_title = str(chat_id)
            try:
                await message.delete()
            except Exception as e:
                logger.warning(
                    f"Failed to delete user message {message.id}: {str(e)}"
                )
            if field == "text":
                if not message.text:
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"\nPlease send valid text for group <b>{chat_title}</b>.",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Back",
                                        callback_data=f"set_text:{chat_id}",
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                await update_group(chat_id, {"text": message.text})
                group = await get_group(chat_id)
                text = group.get("text", "Not set")
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Edit", callback_data=f"edit_text:{chat_id}"
                            ),
                            InlineKeyboardButton(
                                "Reset", callback_data=f"reset_text:{chat_id}"
                            ),
                        ],
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await client.edit_message_text(
                    user_id,
                    message_id,
                    f"<b>Text for {chat_title}\n\n</b>\n{CONFIG_COMMANDS['set_text']['desc']}\n\n<b>\n\nCurrent:\n</b>\n{text}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )

            elif field == "buttons":
                if not message.text:
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"\nPlease send valid button format for group <b>{chat_title}</b>.",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Back",
                                        callback_data=f"set_buttons:{chat_id}",
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                btns = []
                for row in message.text.strip().split("\n\n"):
                    btn_row = []
                    for line in row.strip().split("\n"):
                        if " - " in line and len(line.split(" - ", 1)) == 2:
                            txt, url = line.split(" - ", 1)
                            if txt.strip() and re.match(r"^https?://", url.strip()):
                                btn_row.append({"text": txt.strip(), "url": url.strip()})
                    if btn_row:
                        btns.append(btn_row)
                await update_group(chat_id, {"buttons": btns})
                group = await get_group(chat_id)
                btns = group.get("buttons", [])
                btns_str = (
                    "\n".join(
                        [
                            ", ".join([f"{b['text']} ({b['url']})" for b in row])
                            for row in btns
                        ]
                    )
                    or "Not set"
                )
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Edit", callback_data=f"edit_buttons:{chat_id}"
                            ),
                            InlineKeyboardButton(
                                "Reset", callback_data=f"reset_buttons:{chat_id}"
                            ),
                        ],
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await client.edit_message_text(
                    user_id,
                    message_id,
                    f"<b>Buttons for {chat_title}\n\n</b>\n{CONFIG_COMMANDS['set_buttons']['desc']}\n\n<b>\n\nCurrent:\n</b>\n{btns_str}",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )
            elif field == "freq":
                if not message.text:
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"\nPlease send a valid frequency for group <b>{chat_title}</b>.",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Back",
                                        callback_data=f"set_freq:{chat_id}",
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                value = message.text.strip().lower()
                seconds = None
                if value.endswith("s"):
                    try:
                        seconds = int(value[:-1])
                    except ValueError:
                        pass
                elif value.endswith("m"):
                    try:
                        seconds = int(value[:-1]) * 60
                    except ValueError:
                        pass
                elif value.endswith("h"):
                    try:
                        seconds = int(value[:-1]) * 3600
                    except ValueError:
                        pass
                else:
                    try:
                        seconds = int(value)
                    except ValueError:
                        pass
                if seconds is None or seconds <= 0:
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"\nInvalid frequency for group <b>{chat_title}</b>. Please send a positive number with s/m/h or just seconds.",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Back",
                                        callback_data=f"set_freq:{chat_id}",
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                else:
                    await update_group(chat_id, {"interval": seconds})
                    group = await get_group(chat_id)
                    freq = group.get("interval", 3600)
                    markup = InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "Edit", callback_data=f"edit_freq:{chat_id}"
                                ),
                                InlineKeyboardButton(
                                    "Reset", callback_data=f"reset_freq:{chat_id}"
                                ),
                            ],
                            [
                                InlineKeyboardButton(
                                    "Back", callback_data=f"back_config:{chat_id}"
                                )
                            ],
                        ]
                    )
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"<b>Frequency for {chat_title}\n\n</b>\n{CONFIG_COMMANDS['set_freq']['desc']}\n\n<b>\n\nCurrent:\n</b>\n{freq} seconds",
                        reply_markup=markup,
                        parse_mode=enums.ParseMode.HTML,
                    )
            elif field == "media":
                media = None
                if message.photo:
                    media = {"type": "photo", "file_id": message.photo.file_id}
                elif message.video:
                    media = {"type": "video", "file_id": message.video.file_id}
                elif message.document:
                    media = {"type": "document", "file_id": message.document.file_id}
                if not media:
                    await client.edit_message_text(
                        user_id,
                        message_id,
                        f"\nPlease reply with a valid media file (photo, video, or document) for group <b>{chat_title}</b>.",
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton(
                                        "Back",
                                        callback_data=f"set_media:{chat_id}",
                                    )
                                ]
                            ]
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                await update_group(chat_id, {"media": media})
                group = await get_group(chat_id)
                media = group.get("media")
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Edit", callback_data=f"edit_media:{chat_id}"
                            ),
                            InlineKeyboardButton(
                                "Reset", callback_data=f"reset_media:{chat_id}"
                            ),
                        ],
                        [
                            InlineKeyboardButton(
                                "Show Current Media",
                                callback_data=f"show_media:{chat_id}",
                            )
                        ],
                        [
                            InlineKeyboardButton(
                                "Back", callback_data=f"back_config:{chat_id}"
                            )
                        ],
                    ]
                )
                await client.edit_message_text(
                    user_id,
                    message_id,
                    f"<b>Media for {chat_title}\n\n</b>\n{CONFIG_COMMANDS['set_media']['desc']}\n\n<b>\n\nCurrent:\n</b> Media set",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                )
        except MessageNotModified:
            pass
        except Exception as e:
            logger.error(f"Error in reply_handler: {str(e)}")


def build_config_menu(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📝 Text", callback_data=f"set_text:{chat_id}"),
                InlineKeyboardButton("🖼️ Media", callback_data=f"set_media:{chat_id}"),
                InlineKeyboardButton("🔗 Buttons", callback_data=f"set_buttons:{chat_id}"),
            ],
            [
                InlineKeyboardButton("⏱️ Frequency", callback_data=f"set_freq:{chat_id}"),
                InlineKeyboardButton("📌 Pin", callback_data=f"toggle_pin:{chat_id}"),
                InlineKeyboardButton("🗑️ Auto-Delete", callback_data=f"toggle_delete:{chat_id}"),
            ],
            [
                InlineKeyboardButton("👁️ Preview", callback_data=f"preview:{chat_id}")
            ],
            [
                InlineKeyboardButton("✅ Activate", callback_data=f"activate:{chat_id}"),
                InlineKeyboardButton("🚫 Deactivate", callback_data=f"deactivate:{chat_id}"),
            ],
            [InlineKeyboardButton("🔙 Settings", callback_data=f"cfg_back:{chat_id}")],
        ]
    )


async def render_config(client, event, chat_id: int, edit: bool = True):
    """Render the recurring-messages config menu for a chat.

    Used by /rconfig and by the unified /settings hub.
    """
    await init_group(chat_id)
    keyboard = build_config_menu(chat_id)
    try:
        chat = await client.get_chat(chat_id)
        title = chat.title or str(chat_id)
    except Exception as e:
        logger.warning(f"Failed to get chat info for group {chat_id}: {str(e)}")
        title = str(chat_id)
    text = (
        f"<b>🔁 Recurring Messages — {title}</b>\n"
        f"<code>{chat_id}</code>\n"
        "──────────────────────────\n"
        "What to post on a schedule:\n"
        "text, media, buttons, frequency, pin, auto-delete.\n"
        "──────────────────────────\n"
        "Choose a setting below:"
    )
    if edit and hasattr(event, "edit_message_text"):
        from wbb.core.ui import safe_edit_message_text

        await safe_edit_message_text(
            event, text, reply_markup=keyboard, parse_mode=enums.ParseMode.HTML
        )
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=keyboard, parse_mode=enums.ParseMode.HTML)
    else:
        await event.reply(text, reply_markup=keyboard, parse_mode=enums.ParseMode.HTML)


# --------------------------------------------------------------------------
# Startup
# --------------------------------------------------------------------------
def _startup():
    try:
        scheduler.start()
        asyncio.get_running_loop().create_task(load_all_jobs(app))
    except Exception as e:
        logger.error(f"Failed to start recurring scheduler: {e}")


register_handlers(app)
_startup()

__MODULE__ = "Recurring Messages"
__HELP__ = """
/connect - Link a group first (Connections module); it becomes your active chat.

/rconfig - Open the recurring-message settings menu (in PM).

/rviewconfig <group_id> - Show a group's current configuration.

**How it works:**
Connect a group with /connect (inside the group), then open /rconfig in PM.
You can set the message text, media (photo/video/document), inline buttons,
how often it is sent, whether to pin it, and whether to auto-delete the
previous message.
"""
