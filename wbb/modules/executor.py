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
# Executor — ported from the "AleenaHelp" codebase and adapted to
# WilliamButcherBot (wbb app + SUDOERS). ONLY SUDO USERS CAN USE THESE.
#
#   /eval <code>   - Run Python code (async aware) and show the output.
#   /exec <cmd>    - Run a shell command and show its output.
#   /term <cmd>    - Run a shell command with a live-updating output.

import asyncio
import io
import keyword
import re
import shlex
import sys
import threading
import traceback
from contextlib import contextmanager
from enum import Enum
from pyrogram import filters, types
from pyrogram import errors
from pyrogram.types import Message

from wbb import app, SUDOERS

__MODULE__ = "Executor"
__HELP__ = """
/eval <code> - Execute Python code (supports async/await) and show the result.

/exec <command> - Run a shell command and show its output.

/term <command> - Run a shell command with a live, updating output.

/cancel - Stop a running /eval (reply to its result message).

**Only sudo users can use these commands.**
"""


async def runcmd(cmd: str):
    """Run a shell command and return (stdout, stderr, returncode, pid)."""
    try:
        process = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as e:
        return str(e), "", -1, -1
    stdout, stderr = await process.communicate()
    return (
        stdout.decode("utf-8", "replace"),
        stderr.decode("utf-8", "replace"),
        process.returncode,
        process.pid,
    )


async def edit_or_file(text: str, msg: types.Message):
    try:
        await msg.edit(text)
    except errors.MessageTooLong:
        doc = io.BytesIO(text.encode())
        doc.name = "out.txt"
        await msg.delete()
        await msg.reply_document(doc)


# --------------------------------------------------------------------------
# /exec — run a shell command
# --------------------------------------------------------------------------
@app.on_message(filters.command("exec") & SUDOERS)
async def exec_(_, msg: Message):
    message = await msg.reply("`Executing exec ...`")
    try:
        cmd = msg.text.split(None, maxsplit=1)[1]
    except Exception:
        return await message.edit("no command found!")

    try:
        out, err, ret, pid = await runcmd(cmd)
    except Exception as t_e:
        await edit_or_file(str(t_e), message)
        return

    output = f"**EXEC**:\n\n\
__Command:__\n`{cmd}`\n__PID:__\n`{pid}`\n__RETURN:__\n`{ret}`\n\n\
**stderr:**\n`{err or 'no error'}`\n\n**stdout:**\n`{out or 'no output'}`"
    await edit_or_file(output, message)


# --------------------------------------------------------------------------
# /eval — run python code
# --------------------------------------------------------------------------
MSG_IDS_EVAL = {}
_KEY = "_OLD"
_EVAL_TASKS = {}


class _ContextType(Enum):
    GLOBAL = 0
    PRIVATE = 1
    NEW = 2


def _context(context_type: _ContextType, **kwargs):
    if context_type == _ContextType.NEW:
        try:
            del globals()[_KEY]
        except KeyError:
            pass
    if _KEY not in globals():
        globals()[_KEY] = globals().copy()
    _g = globals()[_KEY]
    if context_type == _ContextType.PRIVATE:
        _g = _g.copy()
    _l = _g.pop(_KEY, {})
    _l.update(kwargs)
    return _g, _l


def _wrap_code(code: str, args):
    head = "async def __aexec(" + ", ".join(args) + "):\n try:\n  "
    tail = "\n finally: globals()['" + _KEY + "'] = locals()"
    if "\n" in code:
        code = code.replace("\n", "\n  ")
    elif (
        any(
            True
            for k_ in keyword.kwlist
            if k_
            not in ("True", "False", "None", "lambda", "await")
            and code.startswith(f"{k_} ")
        )
        or ("=" in code and "==" not in code)
    ):
        code = f"\n  {code}"
    else:
        code = f"\n  return {code}"
    return head + code + tail


def _run_coro(future, coro, callback, worker_loop, main_loop):
    """Run user eval code in a worker loop/thread; report back on the
    main bot loop (pyrogram calls must not run on a foreign loop)."""
    task = worker_loop.create_task(coro)

    def _done(f):
        if future.cancelled() and worker_loop.is_running():
            worker_loop.call_soon_threadsafe(task.cancel)

    future.add_done_callback(_done)

    async def _finish(output, errored):
        try:
            await callback(output, errored)
        finally:
            if not future.done():
                future.set_result(None)

    cancelled = False
    ret, output, exc = None, None, None
    try:
        with redirect() as out:
            try:
                ret = worker_loop.run_until_complete(task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                exc = traceback.format_exc().strip()
            if not cancelled:
                output = exc or out.getvalue()
                if ret is not None:
                    output += str(ret)
    finally:
        worker_loop.run_until_complete(worker_loop.shutdown_asyncgens())
        worker_loop.close()
        if cancelled:
            main_loop.call_soon_threadsafe(
                lambda: future.done() or future.set_result(None)
            )
        else:
            main_loop.call_soon_threadsafe(
                lambda: main_loop.create_task(_finish(output, exc is not None))
            )


_PROXIES = {}


class _Wrapper:
    def __init__(self, original):
        self._original = original

    def __getattr__(self, name: str):
        return getattr(_PROXIES.get(threading.current_thread().ident, self._original), name)


sys.stdout = _Wrapper(sys.stdout)
sys.__stdout__ = _Wrapper(sys.__stdout__)
sys.stderr = _Wrapper(sys.stderr)
sys.__stderr__ = _Wrapper(sys.__stderr__)


@contextmanager
def redirect():
    ident = threading.current_thread().ident
    source = io.StringIO()
    _PROXIES[ident] = source
    try:
        yield source
    finally:
        del _PROXIES[ident]
        source.close()


@app.on_message(filters.command("eval") & SUDOERS)
async def eval_(_, message: types.Message):
    for t in tuple(_EVAL_TASKS):
        msg_id = _EVAL_TASKS[t]["msg_id"]
        if t.done():
            del MSG_IDS_EVAL[msg_id]
            del _EVAL_TASKS[t]
    try:
        content = message.text.split(None, maxsplit=1)[1]
    except Exception:
        return await message.reply("no command!")

    if content == "-l":
        if _EVAL_TASKS:
            out = "**Eval Tasks**\n\n"
            i = 0
            for c in _EVAL_TASKS.values():
                out += f"**{i}** - `{c['cmd']}`\n"
                i += 1
            out += f"\nuse `/eval -c [id]` to Cancel"
            await message.reply(out)
        else:
            await message.reply("No running eval tasks !")
        return

    size = len(_EVAL_TASKS)

    if (content == "-c" or content == "-ca") and size == 0:
        await message.reply("No running eval tasks !")
        return

    if content == "-ca":
        for t in _EVAL_TASKS:
            t.cancel()
        await message.reply(f"Canceled all running eval tasks [{size}] !")
        return

    if content.startswith("-c"):
        t_id = content.split(None, maxsplit=1)[1]
        try:
            t_id = int(t_id)
        except Exception:
            return await message.reply("Invalid ID")
        if t_id < 0 or t_id >= size:
            await message.reply(f"Invalid eval task id [{t_id}] !")
            return
        tuple(_EVAL_TASKS)[t_id].cancel()
        await message.reply(f"Canceled eval task [{t_id}] !")
        return

    cmd = content
    if not cmd:
        await message.reply("Unable to Parse Input!")
        return

    msg = message
    replied = message.reply_to_message
    if replied and replied.from_user and replied.from_user.is_self and replied.text:
        msg = replied

    sts = await msg.reply("`Executing eval ...`")

    try:
        flag = content.split(None, maxsplit=1)[0]
        if flag in ("-n", "-p"):
            cmd = content.split(None, maxsplit=1)[1]
        else:
            flag = ""
            cmd = content
    except Exception:
        flag, cmd = "", content
    if flag == "-n":
        context_type = _ContextType.NEW
    elif flag == "-p":
        context_type = _ContextType.PRIVATE
    else:
        context_type = _ContextType.GLOBAL

    async def _callback(output, errored):
        final = ""
        final += f"```python\n{cmd}```\n\n"
        if isinstance(output, str):
            output = output.strip()
            if output == "":
                output = None
        if output is not None:
            if errored:
                final += "**ERROR**: \n\n"
            final += f"**>>** ```python\n{output}```"
        if final:
            await edit_or_file(final, sts)
        else:
            await sts.edit("!no return")

    _g, _l = _context(
        context_type,
        bot=app,
        message=message,
        replied=message.reply_to_message,
        chat=message.chat,
    )
    l_d = {}
    try:
        exec(_wrap_code(cmd, _l.keys()), _g, l_d)
    except Exception:
        _g[_KEY] = _l
        await _callback(traceback.format_exc(), True)
        return

    main_loop = asyncio.get_running_loop()
    future = main_loop.create_future()

    def _submit():
        new_loop = asyncio.new_event_loop()
        _run_coro(
            future,
            l_d["__aexec"](*_l.values()),
            _callback,
            new_loop,
            main_loop,
        )

    threading.Thread(target=_submit, daemon=True).start()

    hint = cmd.split("\n")[0]
    _EVAL_TASKS[future] = {
        "cmd": hint[:25] + "..." if len(hint) > 25 else hint,
        "msg_id": sts.id,
    }
    MSG_IDS_EVAL[sts.id] = future

    try:
        await future
    except asyncio.CancelledError:
        await message.reply(f"**EVAL Process Canceled!**\n\n```python\n{cmd}```")
    finally:
        _EVAL_TASKS.pop(future, None)
        MSG_IDS_EVAL.pop(sts.id, None)


@app.on_message(filters.command("cancel") & SUDOERS)
async def cancel_eval_tasks(_, msg: Message):
    # Stay silent when there is nothing to cancel so the same command can
    # still be used as an escape hatch by other modules (bulk send, referral).
    if not msg.reply_to_message:
        return

    msg_id = msg.reply_to_message_id
    futu = MSG_IDS_EVAL.get(msg_id)
    if not futu:
        return await msg.reply("Nothing to cancel")
    futu.cancel()


# --------------------------------------------------------------------------
# /term — shell with live output
# --------------------------------------------------------------------------
def parse_py_template(cmd: str, msg: Message):
    glo, loc = _context(_ContextType.PRIVATE, message=msg, replied=msg.reply_to_message)

    def replacer(mobj):
        return shlex.quote(str(eval(mobj.expand(r"\1"), glo, loc)))  # nosec

    return re.sub(r"{{(.+?)}}", replacer, cmd)


class Term:
    """Live-updating terminal output."""

    def __init__(self, process):
        self._process = process
        self._line = b""
        self._output = b""
        self._init = asyncio.Event()
        self._is_init = False
        self._cancelled = False
        self._finished = False
        self._loop = asyncio.get_running_loop()
        self._listener = self._loop.create_future()

    @property
    def line(self) -> str:
        return self._by_to_str(self._line)

    @property
    def output(self) -> str:
        return self._by_to_str(self._output)

    @staticmethod
    def _by_to_str(data: bytes) -> str:
        return data.decode("utf-8", "replace").strip()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def finished(self) -> bool:
        return self._finished

    async def init(self):
        await self._init.wait()

    async def wait(self, timeout: int):
        self._check_listener()
        try:
            await asyncio.wait_for(self._listener, timeout)
        except asyncio.TimeoutError:
            pass

    def _check_listener(self):
        if self._listener.done():
            self._listener = self._loop.create_future()

    def cancel(self):
        if self._cancelled or self._finished:
            return
        try:
            self._process.kill()
        except Exception:
            pass
        self._cancelled = True

    @classmethod
    async def execute(cls, cmd: str) -> "Term":
        process = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        t_obj = cls(process)
        t_obj._start()
        return t_obj

    def _start(self):
        self._loop.create_task(self._worker())

    async def _worker(self):
        if self._cancelled or self._finished:
            return
        await asyncio.wait([self._read_stdout(), self._read_stderr()])
        await self._process.wait()
        self._finish()

    async def _read_stdout(self):
        await self._read(self._process.stdout)

    async def _read_stderr(self):
        await self._read(self._process.stderr)

    async def _read(self, reader):
        while True:
            line = await reader.readline()
            if not line:
                break
            self._append(line)

    def _append(self, line: bytes):
        self._line = line
        self._output += line
        self._check_init()

    def _check_init(self):
        if self._is_init:
            return
        self._loop.call_later(1, self._init.set)
        self._is_init = True

    def _finish(self):
        if self._finished:
            return
        self._init.set()
        self._finished = True
        if not self._listener.done():
            self._listener.set_result(None)


@app.on_message(filters.command("term") & SUDOERS)
async def term_(_, message: Message):
    try:
        cmd = message.text.split(None, maxsplit=1)[1]
    except Exception:
        return await message.reply("NO CMD")
    sts = await message.reply("`Executing terminal ...`")

    try:
        parsed_cmd = parse_py_template(cmd, message)
    except Exception as e:
        await edit_or_file(f"**Exception**: {type(e).__name__}\n**Message**: " + str(e), sts)
        return
    try:
        t_obj = await Term.execute(parsed_cmd)
    except Exception as t_e:
        await edit_or_file(str(t_e), sts)
        return

    prefix = "`$`"
    output = f"{prefix} <pre>{cmd}</pre>\n"

    await t_obj.init()
    last = None
    while not t_obj.finished:
        new_text = f"{output}<pre>{t_obj.line}</pre>"
        if new_text != last:
            await edit_or_file(new_text, sts)
            last = new_text
        await t_obj.wait(10)
    if t_obj.cancelled:
        await message.reply("Cancelled")
        return

    out_data = f"{output}<pre>{t_obj.output}</pre>\n{prefix}"
    if out_data != last:
        await edit_or_file(out_data, sts)
