"""One GitHub token per person, for the Git tools in that person's own conversations.
Pull requests are opened through GitHub's API; everything else goes through git.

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

async def call(token, method, path, data=None):
    parsed, ip = await tools.public_target(API + path)
    async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
        return await client.send(client.build_request(method, parsed.copy_with(host=ip), json=data, extensions={"sni_hostname": parsed.host},
            headers={"Host": parsed.netloc.decode("ascii"), "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "MallardBot/0.7"}))

async def check(token):
    """The account name a token belongs to."""
    if not FORMAT.fullmatch(token): raise ToolError("That does not look like a GitHub token")
    try:
        response = await call(token, "GET", "/user")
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

def account(user_id):
    with SessionLocal() as db:
        found = db.get(GitAccount, user_id)
        return found.login if found else ""

async def open_pull_request(token, repo, head, base, title, body, draft):
    try:
        response = await call(token, "POST", f"/repos/{repo}/pulls", {"title": title, "head": head, "base": base, "body": body, "draft": draft})
        data = response.json()
        if response.status_code == 201: return f"Opened pull request #{int(data['number'])}: {str(data['html_url'])[:300]}"
        errors = [str(e.get("message") or f"{e.get('field')} is {e.get('code')}") if isinstance(e, dict) else str(e) for e in data.get("errors") or []]
    except httpx.ConnectError: raise ToolError("Could not reach GitHub. No pull request was opened.")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise ToolError("GitHub's answer did not arrive or could not be read. Check on GitHub whether the pull request exists before trying again.")
    if response.status_code in (401, 403, 404): raise ToolError("GitHub refused. Your token needs read and write Pull requests access to this repository.")
    raise ToolError(f"GitHub did not open the pull request: {'; '.join(errors)[:500] or f'HTTP {response.status_code}'}")
