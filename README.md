# MakimaPro 🤖

The merged "super bot": **WilliamButcherBot** as the base framework, with the
unique features of three other bots added as new modules.

## What was merged

| Source bot | Feature(s) | New module |
|---|---|---|
| `WilliamButcherBot` | **Base** — group manager, filters, notes, admin tools, flood control, blacklist, locks, greetings/captcha, karma, feds, RSS, music, chatbot, PM permit, stickers, userbot, etc. (~55 modules) | (existing `wbb/`) |
| `recurring-bot-main` | **Recurring messages** — post a text/media/button message to a group on a schedule, with pin + auto-delete options | `wbb/modules/recurring.py` |
| `refferalbot` | **Referral join-verification** — new members must refer friends before their membership is confirmed, otherwise they get banned after a deadline | `wbb/modules/referral.py` |
| `AleenaHelp` | **Executor** — `/eval`, `/exec`, `/term` (sudo-only code/shell execution) | `wbb/modules/executor.py` |
| `AleenaHelp` | **Bulk send** — `/send` (send one message to many chats) | `wbb/modules/bulk_send.py` |
| `AleenaHelp` | **Auto-Accept** — welcome + delayed auto-approve of join requests | `wbb/modules/auto_accept.py` |
| `AleenaHelp` | **Welcome / Goodbye** — per-chat welcome-on-join and goodbye-on-leave messages | `wbb/modules/welcome_goodbye.py` |
| — | **Connections hub** — one shared `/connect`, `/connections`, `/disconnect` used by Bulk Send and Recurring Messages | `wbb/modules/connections.py` |

## ⚠️ IMPORTANT — leaked credentials

The original `recurring-bot-main/config.py` had **real API_ID, API_HASH,
BOT_TOKEN and MONGO_URI hardcoded and visible in the code**. Those secrets
are exposed, so you should treat them as compromised:

1. Revoke the bot token at **@BotFather** → `/revoke`.
2. Regenerate the API ID/hash at **my.telegram.org**.
3. Rotate the MongoDB password.

None of those real secrets were copied into this merged project. The merged
bot reads everything from environment variables / `config.py` like the base
bot does. (Also note: the recurring bot originally hardcoded a specific
group's ID as its target — that behavior was not carried over.)

## Setup

Follow the WilliamButcherBot setup, unchanged:

```console
pip install -U -r requirements.txt   # or: uv sync
cp sample_config.py config.py        # then edit config.py with YOUR values
python3 -m wbb
```

(Or use Docker / the `sample_config.env` route — see the base README below.)

You need:
- `BOT_TOKEN` — from @BotFather
- `API_ID` / `API_HASH` — from my.telegram.org
- `SESSION_STRING` — optional userbot session (generate with `python3 str_gen.py`)
- `MONGO_URL` — a MongoDB connection string
- `LOG_GROUP_ID`, `GBAN_LOG_GROUP_ID`, `MESSAGE_DUMP_CHAT`, `SUDO_USERS_ID`

## Whitelist mode (ignore every group by default)

Set `APPROVED_CHATS_ONLY=1` (default) and the bot **ignores all commands
in every group/channel** unless that chat is explicitly approved — handy
when you run the bot for yourself. Private chats always work, and sudo
users are never blocked. Set `APPROVED_CHATS_ONLY=0` to go back to the
normal "respond everywhere" behavior.

- `/approvechat [CHAT_ID]` — allow a group to use the bot. Run it inside
the group, or pass the chat id in PM.
- `/disapprovechat [CHAT_ID]` — revoke access.
- `/approvedchats` — list approved chats.

The approved list is stored in MongoDB, so it survives restarts.

## New commands

### Control Panel (`/settings`)
- `/settings` — one friendly place in the bot's DM to control every group feature. Pick a connected chat and you get a **dashboard** showing each feature's status at a glance:

  ```
  ⚙️ Control Panel — My Group
  ──────────────────────────
  🔁 Recurring Messages — ❌ OFF
  🗑️ Auto-Delete — ❌ OFF
  🤝 Auto-Accept — ✅ ON
  👋 Welcome — ❌ OFF
  👋 Goodbye — ❌ OFF
  👥 Referral Verify — ❌ OFF
  ──────────────────────────
  ```

  Tap any feature to open its own menu (with status toggles, config buttons
  and help text), or hit **⚡ Quick Setup** to turn features on/off with one
  tap. Every menu shares the same Back / Close buttons, so you never get lost.

- **⚡ Quick Setup** — one-tap toggles for every feature, right from the
  dashboard. **⚡ Enable Essentials** turns on the safe basics for a new group
  (Auto-Accept, Auto-Delete, Welcome, Goodbye) in a single tap.
- **👁 Previews** — every feature that sends a message (Recurring, Auto-Delete,
  Auto-Accept, Welcome, Goodbye, Referral) has a Preview button that sends you
  a real sample message (with your name and the group title filled in) so you
  can see exactly what members will get before enabling it.
- **Onboarding:** when the bot is added to a group it posts a short setup
  guide (make it admin → open /settings → /help), and warns if whitelist
  mode requires approving the group first.

Double-tapping buttons and re-editing the same text are handled gracefully
(no-op edits and double deletes are silently ignored), so the menus never
throw errors.

### Connections hub (shared)
- `/connect` — link a group/channel to your account (run inside it as admin, or `/connect <id>` in PM). The linked chat becomes your **active** chat.
- `/connections` — list your chats and pick the active one (PM)
- `/disconnect <id>` — unlink a chat (PM)

Used by Recurring Messages, Bulk Send, Referral Verify and Auto Delete — there is only **one** `/connect` and one connection list.

### Recurring messages (`/r...`)
- `/rconfig` — open the settings menu for the active chat: text, media, buttons, frequency, pin, auto-delete, preview, activate/deactivate (PM)
- `/rviewconfig <id>` — show current config

### Referral verify (`/ref...`)
- `/refconnect` — enable referral verification for one of your connected chats (link the group with `/connect` first, then `/refconnect` or `/refconnect <id>` in PM)
- `/refsettings` — configure: ban on/off, ban time, referrals needed, welcome message/media/buttons (PM)

When someone joins a connected group they get a welcome with a **Verify Access**
button. They must share their personal referral link until enough friends click
it (each click is a referral). If they don't finish before the deadline they are
banned. Referral links use the bot's deep links (`start=ref_...`, `start=join_...`).

### Executor (sudo users only)
- `/eval <code>` — run Python code (supports `await`)
- `/exec <command>` — run a shell command
- `/term <command>` — run a shell command with live output

### Bulk send
- `/send` — pick chats, send one message, delivered to all of them (PM)

(Connections come from the shared Connections hub — `/connect` first.)

### Auto delete
- `/adconfig` — configure auto-delete for your active chat (PM): on/off, delay in seconds (0 = immediate), and which messages to delete (all / text / media)

Every message posted in the configured chat is deleted after the delay. Ported from AleenaHelp. (Also reachable from `/settings`.)

### Welcome / Goodbye (join & leave)
- `/welcomeconfig` — configure the welcome posted when someone joins your active chat (PM)
- `/goodbyeconfig` — configure the goodbye posted when someone leaves (PM)

Each has: on/off, the message (text or photo/video/gif with caption, fillings `{first}` `{last}` `{fullname}` `{username}` `{mention}` `{id}` `{chatname}`, `%%%` random picks, `button=[Text, url]` buttons) and **clean** mode, which deletes the previous message before sending a new one. Based on AleenaHelp's `welcome_settings`/`goodbye_settings` data model (AleenaHelp defined it but never implemented it — this module does). Off by default so it doesn't clash with the captcha; enable per chat in `/settings`. (Also reachable from `/settings`.)

### Auto accept (join requests)
- `/aaconfig` — configure auto-accept for your active chat (PM): on/off, accept delay in seconds (0 = immediately), and the welcome message

When someone sends a **join request** to your group/channel (invite-link approval mode), the bot PMs them a welcome and then accepts the request — right away or after the delay. The welcome can be text or a photo/video/gif with caption, with fillings `{first}` `{last}` `{fullname}` `{username}` `{mention}` `{id}` `{chatname}`, `%%%` random-message picks, and `button=[Text, url]` buttons. If auto-accept is OFF the requester only gets a "will be approved soon" note. ON by default, like the original AleenaHelp bot. Ported from AleenaHelp. (Also reachable from `/settings`.)

## Writing new modules

Same as the base bot: drop a `.py` file into `wbb/modules/` and restart.
Every module is loaded automatically and shows up in `/help` if it defines
`__MODULE__` and `__HELP__`.

```py
from wbb import app

__MODULE__ = "My Module"
__HELP__ = "help text"

@app.on_message(filters.command("hello"))
async def hello(_, message):
    await message.reply("Hello!")
```

## Credits / licenses

- Base: [WilliamButcherBot](https://github.com/thehamkercat/WilliamButcherBot) (MIT)
- Recurring messages: `recurring-bot-main` (private)
- Referral verify: `refferalbot` (private)
- Executor + bulk send: `AleenaHelp` (private)
