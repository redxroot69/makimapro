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
import asyncio
import time
from functools import wraps
from inspect import getfullargspec
from os import path
from pathlib import Path

from aiohttp import ClientSession
from motor.motor_asyncio import AsyncIOMotorClient as MongoClient
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.errors.exceptions.bad_request_400 import MessageNotModified
from pyrogram.handlers import (
    CallbackQueryHandler,
    ChatJoinRequestHandler,
    ChatMemberUpdatedHandler,
    MessageHandler,
)
from pyrogram.types import CallbackQuery, ChatMemberUpdated, Message
from pyromod import listen
from Python_ARQ import ARQ
from telegraph import Telegraph

is_config = path.exists("config.py")

if is_config:
    from config import *
else:
    from sample_config import *

Path("sessions").mkdir(exist_ok=True)

USERBOT_PREFIX = USERBOT_PREFIX
GBAN_LOG_GROUP_ID = GBAN_LOG_GROUP_ID
WELCOME_DELAY_KICK_SEC = WELCOME_DELAY_KICK_SEC
LOG_GROUP_ID = LOG_GROUP_ID
MESSAGE_DUMP_CHAT = MESSAGE_DUMP_CHAT
MOD_LOAD = []
MOD_NOLOAD = []
SUDOERS = filters.user()
bot_start_time = time.time()

# Chat ids that are allowed to use the bot in whitelist mode
# (APPROVED_CHATS_ONLY). Loaded from MongoDB at startup and kept in sync
# by wbb/modules/approved_chats.py.
approved_chats: set = set()


class Log:
    def __init__(self, save_to_file=False, file_name="wbb.log"):
        self.save_to_file = save_to_file
        self.file_name = file_name

    def info(self, msg):
        print(f"[+]: {msg}")
        if self.save_to_file:
            with open(self.file_name, "a") as f:
                f.write(f"[INFO]({time.ctime(time.time())}): {msg}\n")

    def error(self, msg):
        print(f"[-]: {msg}")
        if self.save_to_file:
            with open(self.file_name, "a") as f:
                f.write(f"[ERROR]({time.ctime(time.time())}): {msg}\n")


log = Log(True, "bot.log")

# MongoDB client
log.info("Initializing MongoDB client")
mongo_client = MongoClient(MONGO_URL)
db = mongo_client.wbb


aiohttpsession = None


async def initialize():
    global aiohttpsession, SUDOERS, approved_chats
    aiohttpsession = ClientSession()

    log.info("Loading approved chats")
    approved_chats = {
        chat["chat_id"] async for chat in db.approved_chats.find({})
    }

    log.info("Loading sudoers")
    sudoersdb = db.sudoers
    sudoers = await sudoersdb.find_one({"sudo": "sudo"})
    sudoers = [] if not sudoers else sudoers["sudoers"]
    for user_id in SUDO_USERS_ID:
        SUDOERS.add(user_id)
        if user_id not in sudoers:
            sudoers.append(user_id)
            await sudoersdb.update_one(
                {"sudo": "sudo"},
                {"$set": {"sudoers": sudoers}},
                upsert=True,
            )
    if sudoers:
        for user_id in sudoers:
            SUDOERS.add(user_id)


loop = asyncio.get_event_loop()
loop.run_until_complete(initialize())


async def _is_allowed_chat(client, update) -> bool:
    """Return True when the update may be handled.

    In whitelist mode (APPROVED_CHATS_ONLY) every group/channel update is
    ignored unless the chat is approved, or the sender is a sudo user.
    Private chats are always allowed.
    """
    if not APPROVED_CHATS_ONLY:
        return True
    # Always let updates about the bot itself through (e.g. being added to a
    # group) so the onboarding guide can be sent even in non-approved chats.
    if isinstance(update, ChatMemberUpdated):
        new_user = update.new_chat_member.user if update.new_chat_member else None
        old_user = update.old_chat_member.user if update.old_chat_member else None
        if (new_user and new_user.id == BOT_ID) or (old_user and old_user.id == BOT_ID):
            return True
    if isinstance(update, CallbackQuery):
        chat = update.message.chat if update.message else None
        user = update.from_user
    else:
        chat = update.chat
        user = update.from_user
    if chat is None or chat.type == ChatType.PRIVATE:
        return True
    if chat.id in approved_chats:
        return True
    if user is not None and user.id in SUDOERS:
        return True
    return False


class ApprovedClient(Client):
    """Client that ignores non-approved groups in whitelist mode."""

    def add_handler(self, handler, group=0):
        if APPROVED_CHATS_ONLY and isinstance(
            handler,
            (
                MessageHandler,
                CallbackQueryHandler,
                ChatMemberUpdatedHandler,
                ChatJoinRequestHandler,
            ),
        ):
            original = handler.callback

            @wraps(original)
            async def guarded(client, update):
                if await _is_allowed_chat(client, update):
                    try:
                        return await original(client, update)
                    except MessageNotModified:
                        # Editing a message with identical content (e.g.
                        # double-tapping a button) is a harmless no-op —
                        # never surface it as an error.
                        return None

            handler.callback = guarded
        return super().add_handler(handler, group)


if not SESSION_STRING:
    app2 = ApprovedClient(
        name="sessions/userbot",
        api_id=API_ID,
        api_hash=API_HASH,
        phone_number=PHONE_NUMBER,
    )
else:
    app2 = ApprovedClient(
        name="sessions/userbot", api_id=API_ID, api_hash=API_HASH, session_string=SESSION_STRING
    )

arq = ARQ(ARQ_API_URL, ARQ_API_KEY, aiohttpsession)

app = ApprovedClient(
    "sessions/wbb", bot_token=BOT_TOKEN, api_id=API_ID, api_hash=API_HASH
)

log.info("Starting bot client")
app.start()

userbot_started = False
if SESSION_STRING or PHONE_NUMBER:
    try:
        log.info("Starting userbot client")
        app2.start()
        userbot_started = True
    except Exception as e:
        log.error(f"Userbot failed to start: {e}. Continuing without userbot.")

log.info("Gathering profile info")
x = app.get_me()

BOT_ID = x.id
BOT_NAME = x.first_name + (x.last_name or "")
BOT_USERNAME = x.username
BOT_MENTION = x.mention
BOT_DC_ID = x.dc_id

if userbot_started:
    try:
        y = app2.get_me()
        USERBOT_ID = y.id
        USERBOT_NAME = y.first_name + (y.last_name or "")
        USERBOT_USERNAME = y.username
        USERBOT_MENTION = y.mention
        USERBOT_DC_ID = y.dc_id
        if USERBOT_ID not in SUDOERS:
            SUDOERS.add(USERBOT_ID)
    except Exception as e:
        log.error(f"Failed to fetch userbot profile: {e}")
        USERBOT_ID = 0
        USERBOT_NAME = ""
        USERBOT_USERNAME = ""
        USERBOT_MENTION = ""
        USERBOT_DC_ID = 0
else:
    USERBOT_ID = 0
    USERBOT_NAME = ""
    USERBOT_USERNAME = ""
    USERBOT_MENTION = ""
    USERBOT_DC_ID = 0

log.info("Initializing Telegraph client")
telegraph = Telegraph(domain="graph.org")
telegraph.create_account(short_name=BOT_USERNAME)


async def eor(msg: Message, **kwargs):
    func = (
        (msg.edit_text if msg.from_user.is_self else msg.reply)
        if msg.from_user
        else msg.reply
    )
    spec = getfullargspec(func.__wrapped__).args
    return await func(**{k: v for k, v in kwargs.items() if k in spec})
