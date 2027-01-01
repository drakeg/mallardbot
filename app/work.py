"""Work items shared by all of one person's conversations and agents, and with people the owner chooses.

An item belongs to one person. Nobody else sees it unless the owner shares it, to view or to edit. Once an item is
shared, an agent can change it only after the person it works for approves that change. What agents write here is untrusted
model input when another agent reads it, like any other tool result.
"""
from sqlalchemy import func, or_, select
from .db import Agent, Audit, User, WorkItem, WorkNote, WorkShare, now
from .tools import ToolError

STATUSES = ("open", "in_progress", "blocked", "done")
MAX_ITEMS, MAX_NOTES = 300, 200
SHOWN_NOTES = 20
ROLES = ("view", "edit")

def access(db, user_id, item_id):
    """(item, role). Role is owner, edit or view. Someone without access cannot tell the item from a missing one."""
    item = db.get(WorkItem, item_id)
    share = db.get(WorkShare, (item_id, user_id)) if item and item.user_id != user_id else None
    if not item or (item.user_id != user_id and not share): raise ToolError(f"There is no work item {item_id}")
    return item, share.role if share else "owner"

def editable(db, user_id, item_id):
    item, role = access(db, user_id, item_id)
    if role == "view": raise ToolError("This work item was shared for viewing only. Its owner can change that.")
    return item

def shares(db, item):
    """[(user id, username, role)] of the other people who can see an item."""
    return [tuple(r) for r in db.execute(select(User.id, User.username, WorkShare.role).join(WorkShare, WorkShare.user_id == User.id).where(WorkShare.item_id == item.id).order_by(User.username))]

def username(db, user_id): return db.scalar(select(User.username).where(User.id == user_id)) or ""

def approval(db, user_id, args):
    """(binding, preview) when this agent change needs the user's approval, because other people see the item. None if it does not."""
    try: item = editable(db, user_id, args.id)
    except ToolError: return None  # Carrying it out reports the reason.
    people = shares(db, item)
    if not people: return None
    status = f"{item.status} → {args.status}" if args.status and args.status != item.status else f"{item.status} (no change)"
    names = [n for i, n, _ in [(item.user_id, username(db, item.user_id), ""), *people] if i != user_id]
    return f"shared:{item.version}", f"#{item.id} {item.title}\nStatus: {status}\nSeen by: you, {', '.join(names)}"

def add_note(db, item, content, agent_name="", chat_id=None, author=""):
    if db.scalar(select(func.count(WorkNote.id)).where(WorkNote.item_id == item.id)) >= MAX_NOTES:
        raise ToolError(f"This work item has {MAX_NOTES} notes. Finish it and add a new one.")
    db.add(WorkNote(item_id=item.id, chat_id=chat_id, agent_name=agent_name, author=author[:80], content=content))

def create(db, user_id, title, details, agent_id=None):
    if db.scalar(select(func.count(WorkItem.id)).where(WorkItem.user_id == user_id)) >= MAX_ITEMS:
        raise ToolError(f"There are already {MAX_ITEMS} work items. Delete finished ones under Work.")
    item = WorkItem(user_id=user_id, title=title.strip(), details=details.strip(), agent_id=agent_id)
    db.add(item); db.flush()
    return item

def change(item, **values):
    for name, value in values.items(): setattr(item, name, value)
    item.version, item.updated_at = item.version + 1, now()

def ordered(db, user_id):
    """Own items and ones shared with the person. Unfinished first, most recently changed first."""
    mine = or_(WorkItem.user_id == user_id, WorkItem.id.in_(select(WorkShare.item_id).where(WorkShare.user_id == user_id)))
    return db.scalars(select(WorkItem).where(mine).order_by(WorkItem.status == "done", WorkItem.updated_at.desc(), WorkItem.id.desc())).all()

def notes(db, item, limit):
    return list(reversed(db.scalars(select(WorkNote).where(WorkNote.item_id == item.id).order_by(WorkNote.id.desc()).limit(limit)).all()))

def line(item, agents):
    return f"#{item.id} [{item.status}] {item.title}" + (f" (for {agents[item.agent_id]})" if item.agent_id in agents else "")

def note_by(note, me):
    """Who wrote a note, as an agent sees it. Another person's agent is named with that person."""
    if note.agent_name: return note.agent_name + (f" (for {note.author})" if note.author not in ("", me) else "")
    return note.author if note.author not in ("", me) else "User"

def run_tool(db, user_id, chat_id, agent_name, tool, args, binding=""):
    """Carry out one work tool. The caller commits."""
    agents, me = dict(db.execute(select(Agent.id, Agent.name)).all()), username(db, user_id)
    def described(item): return line(item, agents) + (f" (shared by {username(db, item.user_id)})" if item.user_id != user_id else "")
    def log(action, item): db.add(Audit(actor_id=user_id, action=action, details=f"item={item.id} status={item.status} chat={chat_id}"))
    if tool == "work_list":
        items = [i for i in ordered(db, user_id) if (i.status == args.status if args.status else i.status != "done")]
        return "\n".join(map(described, items[:100])) or "No matching work items."
    if tool == "work_read":
        item, _ = access(db, user_id, args.id)
        history = "\n".join(f"- {n.created_at:%Y-%m-%d %H:%M} {note_by(n, me)}: {n.content}" for n in notes(db, item, SHOWN_NOTES))
        return f"{described(item)}\n\n{item.details or 'No details.'}\n\nHistory:\n{history or 'Nothing yet.'}"
    if tool == "work_add":
        agent_id = next((i for i, name in agents.items() if name.lower() == args.agent.strip().lower()), None)
        if args.agent.strip() and not agent_id: raise ToolError("There is no agent with that name. Leave agent empty if unsure.")
        item = create(db, user_id, args.title, args.details, agent_id)
        add_note(db, item, "Added this item.", agent_name, chat_id, me); log("work.added", item)
        return f"Added {line(item, agents)}"
    item = editable(db, user_id, args.id)
    needed = approval(db, user_id, args)
    if needed and needed[0] != binding: raise ToolError("Nothing was changed: other people can see this item, and it changed after the user was last asked. Request the change again.")
    add_note(db, item, args.note.strip(), agent_name, chat_id, me)
    change(item, status=args.status or item.status); log("work.updated", item)
    return f"Updated {line(item, agents)}"
