"""One GitHub token per person, for the Git tools in that person's own conversations.

The token is encrypted here, given to git through its environment for one command, and never
written into a repository, a command line or a tool result.
"""
import re
import httpx
from . import tools
from .db import SessionLocal, GitAccount
from .security import decrypt
from .tools import ToolError

API = "https://api.github.com"
FORMAT = re.compile(r"[A-Za-z0-9_]{20,255}")

async def check(token):
    """The account name a token belongs to."""
    if not FORMAT.fullmatch(token): raise ToolError("That does not look like a GitHub token")
    parsed, ip = await tools.public_target(API + "/user")
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
            response = await client.send(client.build_request("GET", parsed.copy_with(host=ip), extensions={"sni_hostname": parsed.host},
                headers={"Host": parsed.netloc.decode("ascii"), "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "MallardBot/0.6"}))
        login = response.json().get("login") if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        raise ToolError("Could not reach GitHub")
    if response.status_code in (401, 403): raise ToolError("GitHub refused this token. It may have expired or need approval from your organization.")
    if not isinstance(login, str): raise ToolError(f"GitHub answered HTTP {response.status_code}")
    return login[:100]

def token(user_id):
    with SessionLocal() as db:
        account = db.get(GitAccount, user_id)
        return decrypt(account.encrypted_secret) if account else ""
