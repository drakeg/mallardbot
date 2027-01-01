"""Each person's own rules for what agents may do in one cloned repository.

Rules only decide between blocking, asking and not asking. An agent still needs the administrator's
tool grant, and commits, pushes, pull requests and commands can never skip approval.
"""
from sqlalchemy import select
from .db import RepoRule
from .tools import WORKSPACE_AUTO_TOOLS

ACTIONS = {"write_file": "write", "git_switch": "switch", "git_commit": "commit", "git_push": "push", "git_open_pr": "pull_request", "git_remove": "remove", "run_command": "command"}
# ask: the usual approval. always: ask even when the conversation allows file changes. allow: do not ask.
CHOICES = {"write": ("ask", "always", "allow", "block"), "switch": ("ask", "allow", "block"), "commit": ("ask", "block"),
    "push": ("ask", "block"), "pull_request": ("ask", "block"), "remove": ("ask", "block"), "command": ("ask", "block")}

def repo_of(path):
    """owner/name of the repository a workspace path is in. Lower case, as some disks ignore case."""
    parts = path.lower().split("/")
    return "/".join(parts[1:3]) if len(parts) >= 3 and parts[0] == "repositories" else ""

def rules(db, user_id, repo):
    saved = {r.action: r.rule for r in db.scalars(select(RepoRule).where(RepoRule.user_id == user_id, RepoRule.repo == repo))}
    return {action: saved.get(action, "ask") for action in CHOICES}

def decide(db, chat, tool, arguments):
    """block, auto or ask, for one call that normally needs approval."""
    action, repo = ACTIONS.get(tool), repo_of(str(arguments.get("path", "")))
    rule = rules(db, chat.user_id, repo)[action] if action and repo else "ask"
    if rule == "block": return "block"
    if rule == "allow": return "auto"
    chat_allows = tool in WORKSPACE_AUTO_TOOLS and tool in chat.workspace_auto_tools.split(",")
    return "auto" if chat_allows and rule != "always" else "ask"
