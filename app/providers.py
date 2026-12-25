"""Model provider checks: model lists in their common shapes, and a test of what agents really need."""
import asyncio
import json
import time
import httpx
from . import runner
from .security import decrypt

LIST_TIMEOUT = 12
CHECK_TIMEOUT = 120
NO_LIST = (404, 405, 501)
RETRY = (429, 502, 503, 504)

class ProviderError(Exception):
    """A message that is safe to show in the browser."""

def auth_headers(provider):
    return {"Authorization": f"Bearer {decrypt(provider.encrypted_key)}"} if provider.encrypted_key else {}

def parse_models(data):
    """Model names from OpenAI ({data}), Ollama and others ({models}), or a bare list. None if it is something else."""
    items = data if isinstance(data, list) and data else None
    if isinstance(data, dict):
        items = next((data[k] for k in ("data", "models") if isinstance(data.get(k), list)), None)
    if items is None: return None
    names = [m if isinstance(m, str) else next((m[k] for k in ("id", "name", "model") if isinstance(m.get(k), str)), "") for m in items if isinstance(m, (str, dict))]
    return sorted({n for n in names if n.strip()})

async def list_models(base_url, headers):
    """(models, note). Falls back to other well-known addresses when the usual one has no list."""
    root = base_url.removesuffix("/v1")
    async with httpx.AsyncClient(timeout=LIST_TIMEOUT, trust_env=False, follow_redirects=False) as client:
        async def fetch(url):
            for last in (False, True):
                try:
                    r = await client.get(url, headers=headers)
                    if r.status_code not in RETRY or last: return r
                except httpx.ConnectError:
                    if last: raise
                await asyncio.sleep(1)
        async def fallback(url):
            try:
                r = await fetch(url)
                return parse_models(r.json()) if r.status_code == 200 else None
            except (httpx.HTTPError, ValueError): return None
        try:
            r = await fetch(base_url + "/models")
            if r.status_code in (401, 403): raise ProviderError("Model server rejected credentials. Check the saved API key.")
            if r.status_code == 429: raise ProviderError("Model server is limiting requests (HTTP 429). Wait a minute, then retry.")
            supported = r.status_code not in NO_LIST
            if supported:
                if r.status_code != 200: raise ProviderError(f"Model server answered HTTP {r.status_code}. Confirm its address and that it is running.")
                try: models = parse_models(r.json())
                except ValueError: models = None
                if models is not None: return models, ""
        except httpx.TimeoutException:
            raise ProviderError("Model server timed out. Check its load and network connection, then retry.")
        except httpx.HTTPError:
            raise ProviderError("Model server unavailable. Confirm its address and that it is running.")
        if root == base_url and (models := await fallback(root + "/v1/models")):
            return models, f"This server answers at {root}/v1. Change the base URL to that address, or chats will fail."
        if models := await fallback(root + "/api/tags"):
            return models, "Listed through Ollama's own API, because the usual model list is missing. Update Ollama if chats fail."
    raise ProviderError("Model listing is not supported. Enter the model identifier manually." if not supported
        else "Model server returned an unsupported model list. Enter the model identifier manually.")

PROBE = {"type": "function", "function": {"name": "report_ready", "description": "Report that the system is ready.",
    "parameters": {"type": "object", "properties": {"status": {"type": "string", "description": "Short status word"}}, "required": ["status"]}}}

async def check(base_url, headers, model):
    """Run the requests an agent makes, using the same code. Up to four small requests to the provider."""
    steps = []
    async def step(name, action):
        start = time.monotonic()
        try:
            async with asyncio.timeout(CHECK_TIMEOUT): status, detail = await action()
        except TimeoutError: status, detail = "fail", f"No complete answer within {CHECK_TIMEOUT} seconds. A large model may still be loading: try again in a minute."
        except (ProviderError, runner.RunError) as exc: status, detail = "fail", str(exc)
        steps.append({"name": name, "status": status, "detail": detail, "ms": round((time.monotonic() - start) * 1000)})
        return status
    async def ask(messages, **extra):
        probe = runner.Handle(0, 0, 0)
        calls = await runner.stream_model(probe, base_url + "/chat/completions", headers, {"model": model, "messages": messages, "temperature": .7, "stream": True, **extra})
        return probe, calls
    listed = []
    async def listing():
        nonlocal listed
        try: listed, note = await list_models(base_url, headers)
        except ProviderError as exc: return "warn", str(exc)
        if note: return "warn", note
        if model and model not in listed and f"{model}:latest" not in listed: return "warn", f"{model} is not in the list of {len(listed)} models. Check its spelling, or install it."
        return "ok", f"{len(listed)} model{'' if len(listed) == 1 else 's'} listed"
    async def chat():
        probe, _ = await ask([{"role": "user", "content": "Reply with the single word: ready"}])
        if "reasoning_only" in probe.quirks: return "warn", "The model returned its reasoning but no answer. Raise its output or context limit on the model server."
        if not probe.text: return "fail", "The model returned an empty response."
        if "not_streamed" in probe.quirks: return "warn", "Works, but the server does not stream. Answers appear all at once."
        if "no_temperature" in probe.quirks: return "warn", "Works. This model does not accept a temperature, so that setting is ignored."
        return "ok", "Streams answers"
    question, called = {"role": "user", "content": "Call the report_ready tool with status \"ready\". Do not answer in text."}, None
    async def tool():
        nonlocal called
        probe, calls = await ask([question], tools=[PROBE])
        call = next((c for c in calls if c["name"] == "report_ready"), None)
        try: arguments = json.loads(call["args"] or "{}") if call else None
        except ValueError: return "warn", "The model asked for a tool with unreadable arguments. Try another model."
        if isinstance(arguments, dict) and "status" in arguments:
            called = json.dumps(arguments)
            return "ok", "Requests tools correctly"
        if call: return "warn", "The model asked for the tool but left out a required value. Expect mistakes: a larger model may do better."
        if "report_ready" in probe.text: return "warn", "The model wrote its tool request as plain text. Turn on tool-call parsing in the model server, or choose another model."
        return "warn", "The model answered without using the tool. Choose a model made for tool calling."
    async def result():
        entry = {"role": "assistant", "content": "", "tool_calls": [{"id": "call00001", "type": "function", "function": {"name": "report_ready", "arguments": called}}]}
        probe, calls = await ask([question, entry, {"role": "tool", "tool_call_id": "call00001", "content": "Recorded. Tell the user it is done."}], tools=[PROBE])
        return ("ok", "Continues after a tool result") if probe.text or calls else ("warn", "The model said nothing after the tool result.")
    await step("Model list", listing)
    if not model:
        steps.append({"name": "Chat", "status": "skip", "detail": "Enter a model identifier to test chat and tools.", "ms": 0})
        return steps
    if await step("Chat", chat) != "fail":
        await step("Tool calling", tool)
        if called: await step("Tool results", result)
    return steps
