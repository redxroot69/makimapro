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
# Control Panel — the one friendly place to run every group feature.
#
#   /settings            - pick a connected chat, then see its dashboard
#   cfg_* callbacks      - hub navigation (chat list / dashboard / sections)
#   qs:* callbacks       - Quick Setup: one-tap on/off toggles for every feature
#
# The bot also posts a short onboarding guide whenever it is added to a
# group, so new admins always know how to set things up.

from pyrogram import filters
from pyrogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wbb import BOT_ID, BOT_USERNAME, app, approved_chats
from wbb.core.ui import (
    divider,
    feature_line,
    nav_row,
    safe_edit_message_text,
)
from wbb.modules.connections import (
    get_active_chat,
    get_connections,
    set_active_chat,
)

__MODULE__ = "Settings"
__HELP__ = """
/settings - The control panel (in PM). Pick a connected chat, see every
feature's status at a glance, and configure them from one place.

**How it works:**
1. Link your groups/channels with /connect first.
2. Run /settings and pick a chat — you'll get a dashboard showing what's on.
3. Tap a feature to configure it, or use **Quick Setup** to toggle things
   on/off with one tap.
"""

# (section key, emoji, display name)
FEATURES = [
    ("recurring", "🔁", "Recurring Messages"),
    ("autodelete", "🗑️", "Auto-Delete"),
    ("autoaccept", "🤝", "Auto-Accept"),
    ("welcome", "👋", "Welcome"),
    ("goodbye", "👋", "Goodbye"),
    ("referral", "👥", "Referral Verify"),
]


def _btn(text, data):
    return InlineKeyboardButton(text, callback_data=data)


def _markup(rows):
    return InlineKeyboardMarkup(rows)


# --------------------------------------------------------------------------
# Feature status (read-only peeks, never create configs)
# --------------------------------------------------------------------------
async def _feature_statuses(chat_id: int) -> dict:
    out = {}

    try:
        from wbb.modules import recurring

        g = await recurring.get_group_peek(chat_id)
        out["recurring"] = bool(g.get("active", False))
    except Exception:
        out["recurring"] = False

    try:
        from wbb.modules import auto_delete

        out["autodelete"] = bool((await auto_delete.get_config(chat_id))["enabled"])
    except Exception:
        out["autodelete"] = False

    try:
        from wbb.modules import auto_accept

        out["autoaccept"] = bool((await auto_accept.get_config(chat_id))["enabled"])
    except Exception:
        out["autoaccept"] = False

    try:
        from wbb.modules import welcome_goodbye

        cfg = await welcome_goodbye.get_config(chat_id)
        out["welcome"] = bool(cfg["welcome"]["status"])
        out["goodbye"] = bool(cfg["goodbye"]["status"])
    except Exception:
        out["welcome"] = False
        out["goodbye"] = False

    try:
        from wbb.modules import referral

        out["referral"] = bool(await referral.get_connected_chat(chat_id))
    except Exception:
        out["referral"] = False

    return out


# --------------------------------------------------------------------------
# Screens
# --------------------------------------------------------------------------
async def _render_chat_list(client, event, edit: bool = True):
    chats = await get_connections(event.from_user.id)
    if not chats:
        text = (
            "⚙️ **Settings**\n\n"
            "You don't have any chats connected yet.\n\n"
            "1️⃣ Add the bot to your group and make it **admin**\n"
            "2️⃣ Run /connect inside the group (or /connect <chat_id> in PM)\n"
            "3️⃣ Come back here and pick the chat to configure"
        )
        if edit and hasattr(event, "edit_message_text"):
            return await event.edit_message_text(text)
        if hasattr(event, "message"):
            return await event.message.reply(text)
        return await event.reply(text)

    buttons = [
        [_btn(f"💬 {c['title']}", f"cfg_chat:{c['chat_id']}")] for c in chats
    ]
    buttons.append([_btn("✖️ Close", "cfg_close")])
    text = "⚙️ **Settings**\n\nPick a connected chat to open its control panel:"
    if edit and hasattr(event, "edit_message_text"):
        await safe_edit_message_text(event, text, reply_markup=_markup(buttons))
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=_markup(buttons))
    else:
        await event.reply(text, reply_markup=_markup(buttons))


async def _render_dashboard(client, event, chat_id: int, edit: bool = True):
    """Per-chat control panel: every feature and its current status."""
    user_id = event.from_user.id
    chats = await get_connections(user_id)
    chat = next((c for c in chats if c["chat_id"] == chat_id), None)
    if not chat:
        if hasattr(event, "answer"):
            return await event.answer("That chat is no longer connected.", show_alert=True)
        return await event.reply("That chat is no longer connected.")
    title = chat.get("title") or str(chat_id)
    active = await get_active_chat(user_id)
    statuses = await _feature_statuses(chat_id)

    lines = [feature_line(emoji, name, statuses[key]) for key, emoji, name in FEATURES]
    text = (
        f"⚙️ **Control Panel** — {title}\n"
        f"`{chat_id}`\n"
        f"{divider()}\n"
        + "\n".join(lines)
        + f"\n{divider()}\n"
        "Tap a feature to configure it, or use ⚡ Quick Setup "
        "to toggle everything with one tap."
    )

    rows = [
        [_btn(feature_line(emoji, name, statuses[key]), f"cfg_section:{chat_id}:{key}")]
        for key, emoji, name in FEATURES
    ]
    quick_row = [_btn("⚡ Quick Setup", f"cfg_quick:{chat_id}")]
    if chat_id != active:
        quick_row.append(_btn("🔄 Set as Active", f"cfg_active:{chat_id}"))
    rows.append(quick_row)
    rows.append(nav_row("cfg_list", "cfg_close"))

    if edit and hasattr(event, "edit_message_text"):
        await safe_edit_message_text(event, text, reply_markup=_markup(rows))
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=_markup(rows))
    else:
        await event.reply(text, reply_markup=_markup(rows))


async def _render_quick_setup(client, event, chat_id: int, edit: bool = True):
    """One-tap toggles for every feature."""
    title = ""
    try:
        chat = await client.get_chat(chat_id)
        title = chat.title or str(chat_id)
    except Exception:
        title = str(chat_id)
    statuses = await _feature_statuses(chat_id)

    text = (
        f"⚡ **Quick Setup** — {title}\n"
        f"{divider()}\n"
        "Tap any button to turn that feature on/off right here, or use "
        "**⚡ Enable Essentials** to switch on the basics (Auto-Accept, "
        "Auto-Delete, Welcome, Goodbye) in one tap.\n"
        "When you're done, tap ✅ Done."
    )

    rows = [
        [
            _btn(
                feature_line(emoji, name, statuses[key]),
                f"qs:{key}:{chat_id}",
            )
        ]
        for key, emoji, name in FEATURES
    ]
    rows.append([_btn("⚡ Enable Essentials", f"qs_essentials:{chat_id}")])
    rows.append([_btn("✅ Done", f"cfg_dash:{chat_id}")])
    rows.append(nav_row(f"cfg_dash:{chat_id}", "cfg_close"))

    if edit and hasattr(event, "edit_message_text"):
        await safe_edit_message_text(event, text, reply_markup=_markup(rows))
    elif hasattr(event, "message"):
        await event.message.reply(text, reply_markup=_markup(rows))
    else:
        await event.reply(text, reply_markup=_markup(rows))


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------
@app.on_message(filters.command("settings") & filters.private)
async def settings_handler(client, message: Message):
    await _render_chat_list(client, message, edit=False)


@app.on_message(filters.command("settings") & filters.group)
async def settings_group(client, message: Message):
    await message.reply("Please use /settings in private messages.")


def _clear_user_states(user_id: int):
    """Drop any half-finished editing states when navigating away."""
    for mod, attr in (
        ("referral", "SETTINGS_STATE"),
        ("recurring", "pending_edits"),
        ("auto_delete", "AD_STATE"),
        ("auto_accept", "AA_STATE"),
        ("welcome_goodbye", "WG_STATE"),
    ):
        try:
            module = __import__(f"wbb.modules.{mod}", fromlist=[attr])
            getattr(module, attr).pop(user_id, None)
        except Exception:
            pass


@app.on_callback_query(filters.regex(r"^cfg_"))
async def settings_callbacks(client, query: CallbackQuery):
    data = query.data
    user_id = query.from_user.id

    if data == "cfg_close":
        _clear_user_states(user_id)
        await query.answer()
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    if data == "cfg_list":
        _clear_user_states(user_id)
        await query.answer()
        await _render_chat_list(client, query, edit=True)
        return

    parts = data.split(":")
    action = parts[0]

    if action == "cfg_chat":
        chat_id = int(parts[1])
        await query.answer()
        await _render_dashboard(client, query, chat_id, edit=True)
        return

    if action == "cfg_dash":
        chat_id = int(parts[1])
        _clear_user_states(user_id)
        await query.answer()
        await _render_dashboard(client, query, chat_id, edit=True)
        return

    if action == "cfg_quick":
        chat_id = int(parts[1])
        _clear_user_states(user_id)
        await query.answer()
        await _render_quick_setup(client, query, chat_id, edit=True)
        return

    if action == "cfg_back":
        _clear_user_states(user_id)
        chat_id = int(parts[1])
        await query.answer()
        await _render_dashboard(client, query, chat_id, edit=True)
        return

    if action == "cfg_active":
        chat_id = int(parts[1])
        await set_active_chat(user_id, chat_id)
        await query.answer("Active chat set!")
        await _render_dashboard(client, query, chat_id, edit=True)
        return

    if action == "cfg_section":
        chat_id = int(parts[1])
        section = parts[2]
        await query.answer()
        if section == "recurring":
            from wbb.modules import recurring

            await recurring.render_config(client, query, chat_id, edit=True)
        elif section == "autodelete":
            from wbb.modules import auto_delete

            await auto_delete.render_config(client, query, chat_id, edit=True)
        elif section == "autoaccept":
            from wbb.modules import auto_accept

            await auto_accept.render_config(client, query, chat_id, edit=True)
        elif section in ("welcome", "goodbye"):
            from wbb.modules import welcome_goodbye

            await welcome_goodbye.render_config(
                client, query, chat_id, section, edit=True
            )
        elif section == "referral":
            from wbb.modules import referral

            await referral.render_settings(client, query, chat_id, edit=True)
        return

    await query.answer()


# --------------------------------------------------------------------------
# Quick Setup toggles
# --------------------------------------------------------------------------
async def _set_feature(client, user_id: int, chat_id: int, feature: str, value: bool):
    """Set a feature on/off. Returns (ok, message)."""
    if feature == "recurring":
        from wbb.modules import recurring

        g = await recurring.get_group(chat_id)
        if value == bool(g.get("active")):
            return True, f"🔁 Recurring Messages: already {'ON' if value else 'OFF'}"
        if value:
            await recurring.set_status(chat_id, True)
            await recurring.schedule_group_job(
                client, await recurring.get_group(chat_id)
            )
        else:
            await recurring.deactivate_chat(chat_id)
        return True, f"🔁 Recurring Messages: {'ON' if value else 'OFF'}"

    if feature == "autodelete":
        from wbb.modules import auto_delete

        c = await auto_delete.get_config(chat_id)
        if value == bool(c["enabled"]):
            return True, f"🗑️ Auto-Delete: already {'ON' if value else 'OFF'}"
        await auto_delete.set_config(chat_id, enabled=value)
        return True, f"🗑️ Auto-Delete: {'ON' if value else 'OFF'}"

    if feature == "autoaccept":
        from wbb.modules import auto_accept

        c = await auto_accept.get_config(chat_id)
        if value == bool(c["enabled"]):
            return True, f"🤝 Auto-Accept: already {'ON' if value else 'OFF'}"
        await auto_accept.set_config(chat_id, enabled=value)
        return True, f"🤝 Auto-Accept: {'ON' if value else 'OFF'}"

    if feature in ("welcome", "goodbye"):
        from wbb.modules import welcome_goodbye

        cfg = await welcome_goodbye.get_config(chat_id)
        section = cfg[feature]
        if value == bool(section["status"]):
            return True, f"👋 {feature.capitalize()}: already {'ON' if value else 'OFF'}"
        section["status"] = value
        await welcome_goodbye.set_config(chat_id, feature, section)
        return True, f"👋 {feature.capitalize()}: {'ON' if value else 'OFF'}"

    if feature == "referral":
        from wbb.modules import referral

        if not value:
            await referral.disable_chat(chat_id)
            return True, "👥 Referral Verify: OFF"
        chats = await get_connections(user_id)
        chat = next((c for c in chats if c["chat_id"] == chat_id), None)
        if not chat:
            return False, "Chat is not connected."
        result = await referral._enable_refchat(client, user_id, chat)
        if result.startswith("❌"):
            return False, result
        return True, "👥 Referral Verify: ON"

    return False, "Unknown feature."


@app.on_callback_query(
    filters.regex(r"^qs:(recurring|autodelete|autoaccept|welcome|goodbye|referral):-?\d+$")
)
async def quick_toggle(client, query: CallbackQuery):
    _, feature, chat_id = query.data.split(":")
    chat_id = int(chat_id)
    user_id = query.from_user.id

    statuses = await _feature_statuses(chat_id)
    current = statuses.get(feature, False)
    ok, msg = await _set_feature(client, user_id, chat_id, feature, not current)
    if not ok:
        return await query.answer(msg, show_alert=True)

    await query.answer(msg)
    await _render_quick_setup(client, query, chat_id, edit=True)


@app.on_callback_query(filters.regex(r"^qs_essentials:-?\d+$"))
async def quick_essentials(client, query: CallbackQuery):
    """One-tap: switch on the safe basics (Auto-Accept, Welcome, Goodbye)."""
    chat_id = int(query.data.split(":", 1)[1])
    user_id = query.from_user.id

    ESSENTIALS = ("autoaccept", "autodelete", "welcome", "goodbye")
    for feature in ESSENTIALS:
        try:
            await _set_feature(client, user_id, chat_id, feature, True)
        except Exception as e:
            from wbb import log

            log.error(f"Enable Essentials failed for {feature} in {chat_id}: {e}")

    await query.answer("✅ Essentials enabled: Auto-Accept, Auto-Delete, Welcome, Goodbye")
    await _render_quick_setup(client, query, chat_id, edit=True)


# --------------------------------------------------------------------------
# Onboarding guide — posted when the bot is added to a group
# --------------------------------------------------------------------------
@app.on_chat_member_updated(filters.group | filters.channel, group=10)
async def bot_added_guide(client, update: ChatMemberUpdated):
    new = update.new_chat_member
    if not new or update.old_chat_member:
        return
    if new.user.id != BOT_ID:
        return

    chat = update.chat
    is_approved = chat.id in approved_chats

    text = (
        f"👋 **Thanks for adding me to {chat.title or 'this chat'}!**\n\n"
        "I'm a group management bot — greetings, filters, notes, auto-delete, "
        "auto-accept, referral verification and lots more.\n\n"
        "**Quick start:**\n"
        "1️⃣ Make me an **admin** of this group\n"
        "2️⃣ Open my PM and send /settings — your control panel\n"
        "3️⃣ Or send /help to see every command\n"
    )
    if is_approved:
        text += "\n✅ This group is **approved** — I'm fully active here."
    else:
        text += (
            "\n⚠️ **Whitelist mode is ON** — I only work in approved groups.\n"
            "If you're the owner, run /approvechat here to unlock me."
        )

    buttons = None
    if BOT_USERNAME:
        buttons = _markup(
            [
                [
                    InlineKeyboardButton(
                        "⚙️ Open Control Panel", url=f"t.me/{BOT_USERNAME}"
                    ),
                    InlineKeyboardButton(
                        "📖 Commands", url=f"t.me/{BOT_USERNAME}?start=help"
                    ),
                ]
            ]
        )
    try:
        await client.send_message(chat.id, text, reply_markup=buttons)
    except Exception as e:
        from wbb import log

        log.error(f"Onboarding guide failed in {chat.id}: {e}")
