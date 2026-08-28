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
# Bulk send — ported from the "AleenaHelp" codebase and adapted to
# WilliamButcherBot. Connections (/connect, /connections) live in the
# shared Connections module.
#
#   /send - Pick connected chats, send one message, and it is delivered
#           to all of them (in PM).

from pyrogram import filters, types

from wbb import app
from wbb.modules.connections import get_connections

__MODULE__ = "Bulk Send"
__HELP__ = """
/send - Select your connected chats and send one message to all of them (in PM).

First link some chats with /connect (see the Connections module).
"""

pending_sends: dict = {}  # user_id -> {"chats": [...], "step": ..., "b_msg": ...}


# --------------------------------------------------------------------------
# /send
# --------------------------------------------------------------------------
@app.on_message(filters.command("send") & filters.private)
async def send_handler(client, message: types.Message):
    user_id = message.from_user.id
    chats = await get_connections(user_id)
    if not chats:
        return await message.reply(
            "You do not have any chats connected!\nUse /connect to connect a chat."
        )

    pending_sends[user_id] = {"chats": [], "step": "selecting"}

    async def build_markup(selected):
        buttons = []
        for chat in chats:
            mark = "✅ " if chat["chat_id"] in selected else ""
            buttons.append(
                [
                    types.InlineKeyboardButton(
                        f"{mark}{chat['title']}",
                        callback_data=f"send_toggle:{chat['chat_id']}",
                    )
                ]
            )
        buttons.append(
            [
                types.InlineKeyboardButton("Close", callback_data="send_close"),
                types.InlineKeyboardButton("Continue", callback_data="send_continue"),
            ]
        )
        return types.InlineKeyboardMarkup(buttons)

    await message.reply(
        "Please select the chats that you want to send the message to and click continue.",
        reply_markup=await build_markup([]),
    )


@app.on_callback_query(filters.regex(r"^send_(toggle|continue|close|mode|confirm)"))
async def send_callbacks(client, query: types.CallbackQuery):
    user_id = query.from_user.id
    state = pending_sends.get(user_id)
    if not state:
        return await query.answer("Start with /send first.", show_alert=True)

    data = query.data

    if data == "send_close":
        pending_sends.pop(user_id, None)
        await query.answer()
        return await query.message.delete()

    if data.startswith("send_toggle:"):
        chat_id = int(data.split(":", 1)[1])
        selected = state["chats"]
        if chat_id in selected:
            selected.remove(chat_id)
        else:
            selected.append(chat_id)
        chats = await get_connections(user_id)
        buttons = []
        for chat in chats:
            mark = "✅ " if chat["chat_id"] in selected else ""
            buttons.append(
                [
                    types.InlineKeyboardButton(
                        f"{mark}{chat['title']}",
                        callback_data=f"send_toggle:{chat['chat_id']}",
                    )
                ]
            )
        buttons.append(
            [
                types.InlineKeyboardButton("Close", callback_data="send_close"),
                types.InlineKeyboardButton("Continue", callback_data="send_continue"),
            ]
        )
        await query.message.edit_reply_markup(types.InlineKeyboardMarkup(buttons))
        return await query.answer()

    if data == "send_continue":
        if not state["chats"]:
            return await query.answer("Select at least one chat!", show_alert=True)
        state["step"] = "await_message"
        await query.answer()
        return await query.message.edit(
            f"Selected {len(state['chats'])} chats.\n\nNow send the message you want to deliver (text, photo, video, document...)."
        )

    if data == "send_mode:fwd" or data == "send_mode:copy":
        is_copy = data == "send_mode:copy"
        state["step"] = "done"
        b_msg = state.get("b_msg")
        if not b_msg:
            return await query.answer("No message captured.", show_alert=True)
        await query.answer()
        await query.message.edit("Delivering...")
        ok = 0
        fail = 0
        for chat_id in state["chats"]:
            try:
                if is_copy:
                    await b_msg.copy(chat_id)
                else:
                    await b_msg.forward(chat_id)
                ok += 1
            except Exception:
                fail += 1
        pending_sends.pop(user_id, None)
        mode = "copied" if is_copy else "forwarded"
        return await query.message.edit(
            f"Successfully {mode} to **{ok}** chat(s)"
            + (f" ({fail} failed)" if fail else "")
            + "."
        )

    if data == "send_confirm_no":
        pending_sends.pop(user_id, None)
        await query.answer()
        return await query.message.edit("Cancelled.")

    await query.answer()


@app.on_message(
    filters.private
    & (filters.text | filters.photo | filters.video | filters.document | filters.audio | filters.animation),
    group=6,
)
async def capture_send_message(client, message: types.Message):
    user_id = message.from_user.id
    state = pending_sends.get(user_id)
    if not state or state.get("step") != "await_message":
        return
    if message.text and message.text.strip() == "/cancel":
        pending_sends.pop(user_id, None)
        return await message.reply("Cancelled.")
    if message.text and message.text.startswith("/"):
        return

    state["b_msg"] = message
    state["step"] = "await_mode"
    await message.reply(
        "How do you want the message delivered?",
        reply_markup=types.InlineKeyboardMarkup(
            [
                [
                    types.InlineKeyboardButton("Forward", callback_data="send_mode:fwd"),
                    types.InlineKeyboardButton("Copy", callback_data="send_mode:copy"),
                ]
            ]
        ),
    )
