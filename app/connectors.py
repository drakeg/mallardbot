"""Outbound destinations: webhooks, Slack, Discord and email.

An administrator fixes each destination. Agents and notifications choose a connector by name and
never supply an address, so a model cannot redirect data somewhere new.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import smtplib
import ssl
from email.message import EmailMessage
import httpx
from sqlalchemy import select
from .db import SessionLocal, Connector
from .security import decrypt
from . import tools
from .tools import ToolError

WEB_KINDS = ("webhook", "slack", "discord")
KINDS = (*WEB_KINDS, "email")
TIMEOUT = 20
DISCORD_LIMIT = 2000
ADDRESS = re.compile(r"[^\s@<>,;\"]+@[^\s@<>,;\"]+")

def parse_url(url):
    try:
        parsed = httpx.URL(url)
        host = parsed.raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError, ValueError):
        raise ToolError("Enter a full http(s) URL")
    if parsed.scheme not in ("http", "https") or not host or parsed.userinfo:
        raise ToolError("Enter a full http(s) URL without a user name in it")
    return parsed, host

async def target(url, what="connector"):
    """Resolve once and connect to exactly that address. Plain HTTP is only for the local network."""
    parsed, host = parse_url(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        found = [ipaddress.ip_address(a) for a in await tools.resolve(host, port)]
    except (OSError, UnicodeError, ValueError):
        raise ToolError(f"Could not resolve the {what}'s host")
    found = [getattr(ip, "ipv4_mapped", None) or ip for ip in found]
    if not found or any(ip.is_link_local or ip.is_multicast or ip.is_unspecified for ip in found):
        raise ToolError(f"The {what}'s address is not allowed")
    if parsed.scheme == "http" and not all(ip.is_private for ip in found):
        raise ToolError("Plain HTTP is only allowed on your local network. Use HTTPS.")
    return parsed, host, str(found[0])

def web_body(kind, subject, text, link):
    if kind == "webhook":
        return {"subject": subject, "text": text, "link": link}
    message = "\n".join(filter(None, (subject, text, link)))
    if kind == "slack":  # Escaping also disables <!channel> style mentions.
        return {"text": message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")}
    if len(message) > DISCORD_LIMIT:
        raise ToolError(f"Discord messages are limited to {DISCORD_LIMIT} characters")
    return {"content": message, "allowed_mentions": {"parse": []}}

async def send_web(kind, secret, subject, text, link):
    body = json.dumps(web_body(kind, subject, text, link)).encode()
    parsed, host, ip = await target(secret["url"])
    headers = {"Host": parsed.netloc.decode("ascii"), "Content-Type": "application/json", "User-Agent": "MallardBot/0.5"}
    if secret.get("signing_secret"):
        headers["X-MallardBot-Signature"] = "sha256=" + hmac.new(secret["signing_secret"].encode(), body, hashlib.sha256).hexdigest()
    try:
        async with asyncio.timeout(TIMEOUT), httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, follow_redirects=False) as client:
            request = client.build_request("POST", parsed.copy_with(host=ip), content=body, headers=headers, extensions={"sni_hostname": host})
            response = await client.send(request, stream=True)
            await response.aclose()
    except (httpx.HTTPError, TimeoutError, OSError):
        raise ToolError("Could not reach the connector")
    if not response.is_success:
        raise ToolError(f"The connector answered HTTP {response.status_code}")

def send_email(config, secret, subject, text, link):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = config["from_addr"], ", ".join(config["to_addrs"]), subject
    message.set_content("\n\n".join(filter(None, (text, link))))
    context = ssl.create_default_context()
    try:
        server = smtplib.SMTP_SSL(config["host"], config["port"], timeout=TIMEOUT, context=context) if config["security"] == "tls" \
            else smtplib.SMTP(config["host"], config["port"], timeout=TIMEOUT)
        with server:
            if config["security"] == "starttls": server.starttls(context=context)
            if config["username"]: server.login(config["username"], secret.get("password", ""))
            refused = server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise ToolError("The mail server refused the user name or password")
    except ssl.SSLError:
        raise ToolError("Could not make a secure connection to the mail server")
    except (smtplib.SMTPException, OSError):
        raise ToolError("The mail server did not accept the message")
    if refused:
        raise ToolError(f"The mail server refused {len(refused)} of the recipients; the others were sent the message")

async def send(connector, subject, text, link=""):
    subject = " ".join(subject.split())[:200]
    secret = json.loads(decrypt(connector.encrypted_secret) or "{}")
    if connector.kind == "email":
        await asyncio.to_thread(send_email, json.loads(connector.config), secret, subject, text, link)
    else:
        await send_web(connector.kind, secret, subject, text, link)

def names(db):
    return list(db.scalars(select(Connector.name).where(Connector.enabled == True).order_by(Connector.name)))

async def send_by_name(name, subject, text):
    with SessionLocal() as db:
        connector = db.scalar(select(Connector).where(Connector.name == name, Connector.enabled == True))
    if not connector:
        raise ToolError("That connector does not exist or is turned off")
    await send(connector, subject, text)
    return f"Sent to {connector.name}"
