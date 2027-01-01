"""Work items shared by all of one person's conversations and agents.

Items belong to one person and are never shown to others. What agents write here is untrusted
model input when another agent reads it, like any other tool result.
"""
from sqlalchemy import func, select
from .db import Agent, Audit, WorkItem, WorkNote, now
from .tools import ToolError

STATUSES = ("open", "in_progress", "blocked", "done")
MAX_ITEMS, MAX_NOTES = 300, 200
SHOWN_NOTES = 20

def own(db, user_id, item_id):
    item = db.get(WorkItem, item_id)
    if not item or item.user_id != user_id: raise ToolError(f"There is no work item {item_id}")
    return item

def add_note(db, item, content, agent_name="", chat_id=None):
    if db.scalar(select(func.count(WorkNote.id)).where(WorkNote.item_id == item.id)) >= MAX_NOTES:
        raise ToolError(f"This work item has {MAX_NOTES} notes. Finish it and add a new one.")
    db.add(WorkNote(item_id=item.id, chat_id=chat_id, agent_name=agent_name, content=content))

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
    """Unfinished first, most recently changed first."""
    return db.scalars(select(WorkItem).where(WorkItem.user_id == user_id).order_by(WorkItem.status == "done", WorkItem.updated_at.desc(), WorkItem.id.desc())).all()

def notes(db, item, limit):
    return list(reversed(db.scalars(select(WorkNote).where(WorkNote.item_id == item.id).order_by(WorkNote.id.desc()).limit(limit)).all()))

def line(item, agents):
    return f"#{item.id} [{item.status}] {item.title}" + (f" (for {agents[item.agent_id]})" if item.agent_id in agents else "")

def run_tool(db, user_id, chat_id, agent_name, tool, args):
    """Carry out one work tool. The caller commits."""
    agents = dict(db.execute(select(Agent.id, Agent.name)).all())
    def log(action, item): db.add(Audit(actor_id=user_id, action=action, details=f"item={item.id} status={item.status} chat={chat_id}"))
    if tool == "work_list":
        items = [i for i in ordered(db, user_id) if (i.status == args.status if args.status else i.status != "done")]
        return "\n".join(line(i, agents) for i in items[:100]) or "No matching work items."
    if tool == "work_read":
        item = own(db, user_id, args.id)
        history = "\n".join(f"- {n.created_at:%Y-%m-%d %H:%M} {n.agent_name or 'User'}: {n.content}" for n in notes(db, item, SHOWN_NOTES))
        return f"{line(item, agents)}\n\n{item.details or 'No details.'}\n\nHistory:\n{history or 'Nothing yet.'}"
    if tool == "work_add":
        agent_id = next((i for i, name in agents.items() if name.lower() == args.agent.strip().lower()), None)
        if args.agent.strip() and not agent_id: raise ToolError("There is no agent with that name. Leave agent empty if unsure.")
        item = create(db, user_id, args.title, args.details, agent_id)
        add_note(db, item, "Added this item.", agent_name, chat_id); log("work.added", item)
        return f"Added {line(item, agents)}"
    item = own(db, user_id, args.id)
    add_note(db, item, args.note.strip(), agent_name, chat_id)
    change(item, status=args.status or item.status); log("work.updated", item)
    return f"Updated {line(item, agents)}"
