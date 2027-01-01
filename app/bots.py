"""Telegram and Discord bots. Both connect outward, so no public address or open port is needed.

Only direct messages from accounts that a MallardBot user linked are answered. Group and server
messages are ignored, because replies there would show one person's private conversation to others.
"""
import asyncio
import json
import math
import os
import random
import re
import secrets
import time
from datetime import timedelta
import httpx
import websockets
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from . import runner
from .db import SessionLocal, Audit, Bot, BotLink, InboundEvent, User, now
from .security import decrypt
from .tools import ToolError

TELEGRAM = os.getenv("MALLARDBOT_TELEGRAM_API", "").rstrip("/") or "https://api.telegram.org"
DISCORD = os.getenv("MALLARDBOT_DISCORD_API", "").rstrip("/") or "https://discord.com/api/v10"
KINDS = {"telegram": "Telegram", "discord": "Discord"}
TOKENS = {"telegram": re.compile(r"[0-9]{3,20}:[A-Za-z0-9_-]{10,100}"), "discord": re.compile(r"[A-Za-z0-9_-]{6,60}\.[A-Za-z0-9_-]{3,20}\.[A-Za-z0-9_-]{10,100}")}
MESSAGE_LIMIT = {"telegram": 4000, "discord": 1900}
DIRECT_MESSAGES = 1 << 12  # The only Discord intent requested; it is not a privileged one.
LONG_POLL = 25
MAX_WAITING = 5
CODE_SECONDS = 900
CODES: dict[str, tuple] = {}
STRANGERS: dict[tuple, float] = {}
HELP = "Send a message to talk to your agent.\n/new starts a new conversation.\n/stop stops the current answer.\nApprovals are given in MallardBot, not here."
PRIVATE = "This assistant is private. To use it, sign in to MallardBot and connect this chat under Settings, Your connected accounts."

MAX_WAIT = 3600

class Fatal(Exception):
    """Trying again will not help until an administrator changes something."""

class Undelivered(ToolError):
    """rest is the text still to send. wait is how long the service asked us to hold off, in seconds."""
    def __init__(self, message, rest="", wait=0):
        super().__init__(message)
        self.rest, self.wait = rest, wait

def asked_wait(response, data):
    """Seconds to wait after HTTP 429. Telegram puts them in parameters, Discord at the top level."""
    value = (data.get("parameters") or {}).get("retry_after", data.get("retry_after")) if isinstance(data, dict) else None
    try: return min(MAX_WAIT, max(1, math.ceil(float(value or response.headers.get("retry-after") or 5))))
    except (ValueError, TypeError, OverflowError): return 5

# --- Linking and incoming messages -----------------------------------------

def new_code(bot_id, user_id):
    for code in [c for c, (_, _, expires) in CODES.items() if expires < time.monotonic()]: del CODES[code]
    code = secrets.token_urlsafe(16)
    CODES[code] = (bot_id, user_id, time.monotonic() + CODE_SECONDS)
    return code

def redeem(db, bot, code, external_id, address, label):
    bot_id, user_id, expires = CODES.get(code, (0, 0, 0))
    if bot_id != bot.id or expires < time.monotonic(): return "That code is wrong or has expired. Get a new one in MallardBot under Settings, Your connected accounts."
    del CODES[code]
    user = db.get(User, user_id)
    if not user or not user.enabled: return PRIVATE
    db.execute(delete(BotLink).where(BotLink.bot_id == bot.id, (BotLink.external_id == external_id) | (BotLink.user_id == user_id)))
    db.add(BotLink(bot_id=bot.id, user_id=user_id, external_id=external_id, address=address, label=label[:100]))
    db.add(Audit(actor_id=user_id, action="bot.linked", details=f"bot={bot.id} account={external_id}"))
    db.commit()
    return f"Connected to the MallardBot account {user.username}.\n\n{HELP}"

async def receive(bot_id, external_id, address, label, key, text):
    """Handle one direct message. Returns text to send back now, if any. The agent's answer comes later, from the queue."""
    text = (text or "").strip()
    command = re.fullmatch(r"[/!]([a-z]+)(?:@\w+)?(?:\s+(.*))?", text, re.S)
    name, argument = command.groups() if command else ("", None)
    with SessionLocal() as db:
        bot = db.get(Bot, bot_id)
        if name in ("start", "link") and argument: return redeem(db, bot, argument.strip(), external_id, address, label)
        link = db.scalar(select(BotLink).where(BotLink.bot_id == bot_id, BotLink.external_id == external_id))
        if not link or not db.get(User, link.user_id).enabled:
            for old in [k for k, at in STRANGERS.items() if at < time.monotonic() - 3600]: del STRANGERS[old]
            if (bot_id, external_id) in STRANGERS or len(STRANGERS) >= 1000: return None
            STRANGERS[bot_id, external_id] = time.monotonic()
            return PRIVATE
        link.address = address
        events = db.scalars(select(InboundEvent).where(InboundEvent.link_id == link.id, InboundEvent.status.in_(("queued", "running", "waiting")))).all()
        if name in ("start", "help"): reply = HELP
        elif name == "new": link.chat_id, reply = None, "Started a new conversation."
        elif name == "stop":
            active = [e.run_id for e in events if e.status != "queued" and e.run_id]
            for event in events:
                if event.status == "queued": event.status, event.finished_at = "cancelled", now()
            db.commit()
            for run_id in active: await runner.cancel(run_id)
            return None if active else "Nothing is in progress."  # A stopped run reports itself.
        elif not text: reply = "I can only read text messages."
        elif len(events) >= MAX_WAITING: reply = "Too many messages are waiting. Let me finish those first, or send /stop."
        else:
            waiting, reply = any(e.status == "waiting" for e in events), None
            try:
                db.add(InboundEvent(link_id=link.id, key=key, content=text[:20000])); db.flush()
            except IntegrityError:  # Delivered twice.
                db.rollback()
                return None
            if waiting: reply = "Your earlier request still needs approval in MallardBot. I will continue with this one after that. /stop cancels both."
        db.commit()
        return reply

def set_status(bot_id, **values):
    with SessionLocal() as db:
        db.execute(update(Bot).where(Bot.id == bot_id).values(**values))
        db.commit()

# --- Sending ---------------------------------------------------------------

def size(text):
    """Length as the chat services may count it: an emoji is two units."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2

def pieces(text, limit):
    while size(text) > limit:
        end = limit
        while size(text[:end]) > limit: end -= (size(text[:end]) - limit + 1) // 2
        cut = max(text.rfind("\n", end // 2, end), text.rfind(" ", end // 2, end))
        cut = cut if cut > 0 else end
        yield text[:cut]
        text = text[cut:].lstrip("\n ")
    if text.strip(): yield text

def web():
    return httpx.AsyncClient(timeout=httpx.Timeout(20, read=LONG_POLL + 15), trust_env=False, follow_redirects=False)

async def telegram_call(client, token, method, **params):
    response = await client.post(f"{TELEGRAM}/bot{token}/{method}", json=params)
    try: data = response.json()
    except ValueError: data = {}
    if response.status_code in (401, 404): raise Fatal("Telegram refused the bot token. Copy it again from @BotFather.")
    if response.status_code == 409 and "webhook" in str(data.get("description", "") if isinstance(data, dict) else "").lower():
        raise ToolError("This bot is set up to send its messages to a web address. Turn that webhook off where it was set, or use a separate bot.")
    if response.status_code == 429: raise Undelivered("Telegram asked to slow down", wait=asked_wait(response, data))
    if response.status_code == 409: raise ToolError("Another program is receiving this bot's messages. Stop it, or use a separate bot.")
    if response.status_code != 200 or not isinstance(data, dict) or not data.get("ok"): raise ToolError(f"Telegram answered HTTP {response.status_code}")
    return data.get("result")

async def discord_call(client, token, method, path, **options):
    response = await client.request(method, DISCORD + path, headers={"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (https://github.com/drakeg/mallardbot, 0.7)"}, **options)
    if response.status_code == 429:
        try: data = response.json()
        except ValueError: data = {}
        raise Undelivered("Discord asked to slow down", wait=asked_wait(response, data))
    if response.status_code == 401: raise Fatal("Discord refused the bot token. Copy it again from the Developer Portal.")
    if not response.is_success: raise ToolError(f"Discord answered HTTP {response.status_code}")
    return response.json()

async def send(kind, token, address, text):
    """Plain text only. Link previews are off: fetching one would send the link's contents to another server."""
    parts, sent = list(pieces(text, MESSAGE_LIMIT[kind])), 0
    def stopped(message, wait=0): return Undelivered(message, "\n".join(parts[sent:]), wait)
    try:
        async with web() as client:
            for piece in parts:
                if kind == "telegram": await telegram_call(client, token, "sendMessage", chat_id=address, text=piece, link_preview_options={"is_disabled": True})
                else: await discord_call(client, token, "POST", f"/channels/{address}/messages", json={"content": piece, "flags": 4, "allowed_mentions": {"parse": []}})
                sent += 1
    except (httpx.HTTPError, ValueError): raise stopped(f"Could not reach {KINDS[kind]}")
    except Undelivered as exc: raise stopped(str(exc), exc.wait)
    except (Fatal, ToolError) as exc: raise stopped(str(exc))

async def deliver():
    with SessionLocal() as db:
        due = db.execute(select(InboundEvent, BotLink, Bot).join(BotLink, BotLink.id == InboundEvent.link_id).join(Bot, Bot.id == BotLink.bot_id)
            .where(InboundEvent.reply == "pending", InboundEvent.next_attempt_at <= now()).order_by(InboundEvent.id).limit(20)).all()
    for event, link, bot in due:
        values = {"reply": "sent"}
        try:
            if not bot.enabled: values = {"reply": "failed"}
            else: await send(bot.kind, secret(bot), link.address, event.answer)
        except ToolError as exc:
            attempts = event.reply_attempts + 1
            values = {"reply": "failed" if attempts >= 3 else "pending", "reply_attempts": attempts, "next_attempt_at": now() + timedelta(seconds=max(15 * attempts, getattr(exc, "wait", 0))), "error": event.error or str(exc)}
            if getattr(exc, "rest", ""): values["answer"] = exc.rest  # Parts that arrived are not sent again.
        with SessionLocal() as db:  # Not if a newer answer replaced this one meanwhile.
            db.execute(update(InboundEvent).where(InboundEvent.id == event.id, InboundEvent.answer == event.answer).values(**values))
            db.commit()

# --- Connections -----------------------------------------------------------

def secret(bot):
    return json.loads(decrypt(bot.encrypted_secret))["token"]

async def respond(kind, token, address, reply):
    if not reply: return
    try: await send(kind, token, address, reply)
    except ToolError as exc: print(f"bot reply failed: {exc}", flush=True)

async def run_telegram(bot_id, token):
    async with web() as client:
        me = await telegram_call(client, token, "getMe")
        set_status(bot_id, username=str(me.get("username", ""))[:100], status="connected", error="")
        while True:
            with SessionLocal() as db: cursor = db.get(Bot, bot_id).cursor
            updates = await telegram_call(client, token, "getUpdates", timeout=LONG_POLL, allowed_updates=["message"], **({"offset": int(cursor)} if cursor else {}))
            # An empty answer means everything older is confirmed. After a quiet week Telegram restarts its
            # numbering at random, so an old position could hide new messages.
            if cursor and not updates: set_status(bot_id, cursor="")
            for item in updates:
                message = item.get("message") or {}
                chat, sender = message.get("chat") or {}, message.get("from") or {}
                if chat.get("type") == "private" and sender.get("id") and not sender.get("is_bot"):
                    reply = await receive(bot_id, str(sender["id"]), str(chat["id"]), sender.get("username") or sender.get("first_name") or "", str(item["update_id"]), message.get("text"))
                    await respond("telegram", token, str(chat["id"]), reply)
                set_status(bot_id, cursor=str(item["update_id"] + 1))  # Only now does Telegram forget it.

def gateway(url):
    if not url.startswith("wss://") and DISCORD.startswith("https://"): raise ToolError("Discord named an insecure address")
    return url.rstrip("/") + "/?v=10&encoding=json"

async def run_discord(bot_id, token):
    async with web() as client:
        me = await discord_call(client, token, "GET", "/users/@me")
        first = (await discord_call(client, token, "GET", "/gateway/bot"))["url"]
    set_status(bot_id, username=str(me.get("username", ""))[:100])
    session, sequence, resume = None, None, None
    while True:
        connected = time.monotonic()
        async with websockets.connect(gateway(resume or first), proxy=None, max_size=4_000_000, open_timeout=20) as socket:
            async def say(op, data): await socket.send(json.dumps({"op": op, "d": data}))
            hello = json.loads(await asyncio.wait_for(socket.recv(), 20))
            interval, answered = hello["d"]["heartbeat_interval"] / 1000, True
            if session: await say(6, {"token": token, "session_id": session, "seq": sequence})
            else: await say(2, {"token": token, "intents": DIRECT_MESSAGES, "properties": {"os": "linux", "browser": "mallardbot", "device": "mallardbot"}})
            async def heartbeat():
                nonlocal answered
                await asyncio.sleep(interval * random.random())
                while answered:
                    answered = False
                    await say(1, sequence)
                    await asyncio.sleep(interval)
                await socket.close(4000)  # Not 1000, which would end the session instead of resuming it.
            beat = asyncio.create_task(heartbeat())
            try:
                async for raw in socket:
                    event = json.loads(raw)
                    op, data = event.get("op"), event.get("d")
                    if event.get("s") is not None: sequence = event["s"]
                    if op == 11: answered = True
                    elif op == 1: await say(1, sequence)
                    elif op == 7: break
                    elif op == 9:
                        if not data: session, sequence, resume = None, None, None
                        await asyncio.sleep(1 + 4 * random.random())
                        break
                    elif op == 0 and event["t"] in ("READY", "RESUMED"):
                        if event["t"] == "READY":
                            session, resume = data["session_id"], data.get("resume_gateway_url")
                            set_status(bot_id, cursor=str((data.get("application") or {}).get("id", ""))[:40])  # For the invitation link.
                        set_status(bot_id, status="connected", error="")
                    elif op == 0 and event["t"] == "MESSAGE_CREATE" and not data.get("guild_id") and not data["author"].get("bot"):
                        reply = await receive(bot_id, data["author"]["id"], data["channel_id"], data["author"].get("username") or "", data["id"], data.get("content"))
                        await respond("discord", token, data["channel_id"], reply)
            except websockets.ConnectionClosed: pass
            finally:
                beat.cancel()
                if socket.close_code is None: await socket.close(4000)
            if socket.close_code == 4004: raise Fatal("Discord refused the bot token. Copy it again from the Developer Portal.")
            if socket.close_code in (4007, 4009): session, sequence, resume = None, None, None
            if (socket.close_code or 0) in (4010, 4011, 4012, 4013, 4014): raise Fatal(f"Discord refused this bot (code {socket.close_code}).")
        if time.monotonic() - connected < 30: await asyncio.sleep(5)  # New sessions are limited per day.

async def keep(bot_id, kind, token):
    delay = 5
    while True:
        began, wait = time.monotonic(), 0
        try:
            await (run_telegram if kind == "telegram" else run_discord)(bot_id, token)
        except Fatal as exc:
            return set_status(bot_id, status="error", error=str(exc))
        except ToolError as exc: problem, wait = str(exc), getattr(exc, "wait", 0)
        except (httpx.HTTPError, OSError, websockets.WebSocketException, TimeoutError): problem = f"Could not reach {KINDS[kind]}"
        except Exception as exc:  # Class name only: the text could contain the token.
            print(f"bot {bot_id} failed: {type(exc).__name__}", flush=True)
            problem = f"Unexpected answer from {KINDS[kind]}"
        set_status(bot_id, status="error", error=f"{problem.rstrip('.')}. Trying again.")
        delay = 5 if time.monotonic() - began > 60 else min(delay * 2, 120)
        await asyncio.sleep(max(delay, wait))

async def loop():
    """Keep one connection per active bot, following changes made in Settings."""
    tasks = {}
    try:
        while True:
            try:
                with SessionLocal() as db: wanted = {b.id: b for b in db.scalars(select(Bot).where(Bot.enabled == True))}
                for bot_id, (saved, task) in list(tasks.items()):
                    if bot_id not in wanted or wanted[bot_id].encrypted_secret != saved:
                        task.cancel()
                        await asyncio.wait([task])
                        del tasks[bot_id]
                for bot_id, bot in wanted.items():
                    if bot_id not in tasks: tasks[bot_id] = (bot.encrypted_secret, asyncio.create_task(keep(bot_id, bot.kind, secret(bot))))
            except Exception as exc: print(f"bot supervisor failed: {type(exc).__name__}", flush=True)
            await asyncio.sleep(1)
    finally:
        for _, task in tasks.values(): task.cancel()
        if tasks: await asyncio.wait([task for _, task in tasks.values()])
