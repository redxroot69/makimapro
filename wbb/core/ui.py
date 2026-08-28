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
# Shared UI helpers — every settings menu in the bot uses the same visual
# language: emoji headers, status chips, dividers and Back/Close navigation,
# so admins always know where they are and what is on/off.

from pyrogram.errors.exceptions.bad_request_400 import MessageNotModified
from pyrogram.types import InlineKeyboardButton


def status(flag: bool) -> str:
    """'✅ ON' / '❌ OFF' — one chip used everywhere."""
    return "✅ ON" if flag else "❌ OFF"


def divider(char: str = "─", length: int = 26) -> str:
    return char * length


def feature_line(emoji: str, name: str, flag: bool) -> str:
    """A status line, e.g. '🔁 Recurring Messages — ❌ OFF'."""
    return f"{emoji} {name} — {status(flag)}"


def nav_row(back_data: str, close_data: str):
    """The standard bottom navigation row (a single row of two buttons)."""
    return [
        InlineKeyboardButton("🔙 Back", callback_data=back_data),
        InlineKeyboardButton("✖️ Close", callback_data=close_data),
    ]


async def chat_title(client, chat_id) -> str:
    """Friendly chat title (falls back to the raw id)."""
    try:
        chat = await client.get_chat(chat_id)
        return chat.title or str(chat_id)
    except Exception:
        return str(chat_id)


async def safe_edit_message_text(event, text: str, **kwargs):
    """event.edit_message_text() that ignores 'message not modified' errors.

    Editing a button message with identical content (e.g. double-tapping a
    button) raises MESSAGE_NOT_MODIFIED in Telegram — this swallows it so
    the user never sees an error for a no-op edit.
    """
    try:
        return await event.edit_message_text(text, **kwargs)
    except MessageNotModified:
        return None


async def safe_delete(message):
    """Delete a button message, ignoring errors (e.g. already deleted by a
    double-tap on a Close button)."""
    try:
        return await message.delete()
    except Exception:
        return None
