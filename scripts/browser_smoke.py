"""End-to-end browser test on an isolated database.

Default: scripted model server (used in CI).
Real model: MALLARDBOT_E2E_URL=http://127.0.0.1:11434/v1 MALLARDBOT_E2E_MODEL=qwen3:4b python scripts/browser_smoke.py
Set MALLARDBOT_E2E_SHOTS=<directory> to save screenshots.
"""
import os, secrets, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from fake_model import serve
from receivers import webhook
PORT = 18098
URL = f"http://127.0.0.1:{PORT}"
REAL = os.getenv("MALLARDBOT_E2E_URL")
SHOTS = os.getenv("MALLARDBOT_E2E_SHOTS")

def ok(text): print("PASS", text, flush=True)

def scenario(page, base_url, model):
    def nav(name): page.locator(f'.rail button[data-screen="{name}"]').click()
    def shot(name):
        if SHOTS: page.screenshot(path=f"{SHOTS}/{name}.png")
    def send(text):
        page.locator("#message-form textarea").fill(text)
        page.locator("#message-form button[type=submit]").click()
    last = page.locator(".message.assistant .body").last
    page.goto(URL, wait_until="domcontentloaded")
    expect(page.get_by_text("Make it yours.")).to_be_visible()
    password = secrets.token_urlsafe(24)
    page.locator("#username").fill("browserowner"); page.locator("#password").fill(password)
    page.locator("#auth-form button").click()
    expect(page.get_by_text("Good to have you here.")).to_be_visible(timeout=12000)
    ok("first owner account and workspace")
    nav("models"); page.locator('button[data-action="edit-provider"]').click()
    page.locator('#provider-form [name="base_url"]').fill(base_url)
    page.locator('#provider-form button[type="submit"]').click()
    page.locator('button[data-action="test-provider"]').click()
    expect(page.get_by_text("Discovered models")).to_be_visible(timeout=15000)
    ok("provider setup and model discovery")
    nav("agents"); page.locator('button[data-action="create-agent"]').click()
    page.locator('#agent-form [name="name"]').fill("QA Assistant")
    page.locator('#agent-form [name="model"]').fill(model)
    assert page.locator("[data-tool]:checked").count() == 0
    if not REAL:
        for box in page.locator("[data-tool]").all(): box.check()
    shot("agent-tools")
    page.locator('#agent-form button[type="submit"]').click()
    expect(page.get_by_text("QA Assistant")).to_be_visible(timeout=12000)
    ok("agent creation, tools off by default")
    page.locator('button[data-action="start-agent"]').first.click()
    if REAL:
        send("Reply with BROWSER_MODEL_OK, no other text.")
        expect(last).to_contain_text("BROWSER_MODEL_OK", timeout=180000)
        ok("chat with real model")
    else:
        send("Hello")
        expect(last).to_have_text("Confirmed local model response")
        page.locator('button[data-action="retry"]').click()
        expect(page.locator(".message.assistant")).to_have_count(1)
        expect(last).to_have_text("Confirmed local model response")
        ok("streamed chat and regenerate")
        send("SLOW"); expect(page.locator("#live-body")).to_contain_text("tick3")
        nav("home"); page.locator(".chat-link").first.click()
        expect(page.locator("#live-body")).to_contain_text("tick6")
        page.locator('button[data-action="cancel-run"]').click()
        expect(page.get_by_text("Stopped.")).to_be_visible()
        expect(last).to_contain_text("tick0")
        ok("live stream survives navigation, stop keeps partial answer")
        page.locator("#message-form textarea").fill("FAIL"); page.keyboard.press("Enter")
        expect(page.locator(".run-note")).to_contain_text("HTTP 500")
        expect(page.locator('button[data-action="retry"]')).to_have_text("↻ Retry")
        ok("model error and retry option")
        send('TOOL write_file {"path":"notes.txt","content":"<b>duck</b>"}\nTOOL fetch_url {"url":"http://127.0.0.1/"}')
        expect(page.locator(".tool-card.pending")).to_have_count(2)
        expect(page.locator("#message-form textarea")).to_be_disabled()
        shot("approval")
        page.reload(); page.locator(".chat-link").first.click()
        page.locator('button[data-action="approve-call"]').first.click()
        expect(page.locator(".tool-card.pending")).to_have_count(1)
        page.locator('button[data-action="deny-call"]').click()
        expect(last).to_contain_text("Saved notes.txt")
        expect(last).to_contain_text("denied")
        ok("approval survives reload; approve and deny")
        nav("files"); expect(page.locator(".listrow strong", has_text="notes.txt")).to_be_visible()
        with page.expect_download() as d: page.get_by_role("link", name="Download").click()
        assert Path(d.value.path()).read_text() == "<b>duck</b>"
        page.locator("#file-upload").set_input_files({"name": "upload.csv", "mimeType": "text/csv", "buffer": b"a,b"})
        expect(page.get_by_text("upload.csv")).to_be_visible()
        page.once("dialog", lambda x: x.accept())
        page.locator('button[data-path="upload.csv"]').click()
        expect(page.get_by_text("upload.csv")).to_have_count(0)
        ok("file list, download, upload, delete")
        nav("schedules"); page.locator('button[data-action="create-schedule"]').click()
        page.locator('#schedule-form [name="name"]').fill("Morning report")
        page.locator('#schedule-form [name="prompt"]').fill('TOOL write_file {"path":"report.txt","content":"ready"}')
        shot("schedule-editor")
        page.locator('#schedule-form button[type="submit"]').click()
        expect(page.get_by_text("Weekdays at 08:00")).to_be_visible()
        page.locator('button[data-action="run-schedule"]').click()
        expect(page.get_by_text("Needs approval")).to_be_visible(timeout=20000)
        shot("schedules")
        page.get_by_role("button", name="Review").click()
        page.locator('button[data-action="approve-call"]').click()
        expect(last).to_contain_text("Saved report.txt")
        nav("schedules"); expect(page.locator(".pill", has_text="Done")).to_be_visible(timeout=20000)
        page.locator('button[data-action="toggle-schedule"]').click()
        expect(page.locator('button[data-action="toggle-schedule"]')).to_have_text("Resume")
        page.locator('button[data-action="edit-schedule"]').click()
        page.locator("#s-kind").select_option("interval"); expect(page.locator("#s-time")).to_be_hidden()
        page.locator('#schedule-form [name="every"]').fill("2")
        page.locator('#schedule-form button[type="submit"]').click()
        expect(page.get_by_text("Every 2 hour(s)")).to_be_visible()
        page.locator('button[data-action="edit-schedule"]').click()
        page.once("dialog", lambda x: x.accept())
        page.locator('button[data-action="delete-schedule"]').click()
        expect(page.get_by_text("No schedules yet")).to_be_visible()
        ok("schedule create, run, approve, pause, edit, delete")
        hook = webhook()
        nav("settings"); page.locator('button[data-action="create-connector"]').click()
        page.locator("#c-name").fill("Team hook"); page.locator("#c-kind").select_option("email")
        expect(page.locator("#c-url")).to_be_hidden(); expect(page.locator("#c-host")).to_be_visible()
        page.locator("#c-kind").select_option("webhook"); page.locator("#c-url").fill(hook.url)
        shot("connector-editor")
        page.locator('#connector-form button[type="submit"]').click()
        page.locator('button[data-action="test-connector"]').click()
        expect(page.get_by_text("Test message sent")).to_be_visible(); assert hook.seen[0]["body"]["subject"] == "MallardBot test"
        page.locator("#notify-connector").select_option(label="Team hook (Webhook)")
        expect(page.get_by_text("Notifications updated")).to_be_visible()
        page.reload(); nav("settings"); expect(page.locator("#notify-connector option:checked")).to_have_text("Team hook (Webhook)")
        shot("settings")
        page.locator("#inbox-button").click(); expect(page.get_by_text("Morning report: needs your approval")).to_be_visible()
        shot("notifications")
        page.locator('button[data-action="read-all"]').click(); expect(page.locator("#inbox-button .pill")).to_have_count(0)
        ok("connector, test message, notification settings and inbox")
        nav("agents"); page.locator('button[data-action="create-agent"]').click()
        page.locator('#agent-form [name="name"]').fill("Front desk"); page.locator('#agent-form [name="model"]').fill(model)
        page.locator("[data-handoff]").check(); shot("handoff-editor")
        page.locator('#agent-form button[type="submit"]').click()
        page.locator(".tile", has_text="Front desk").locator('button[data-action="start-agent"]').click()
        send('TOOL hand_off {"agent":"QA Assistant","task":"Finish this"}')
        expect(page.locator(".message.assistant .who")).to_have_text(["Front desk", "QA Assistant"])
        expect(page.locator(".chat-header strong")).to_have_text("QA Assistant"); shot("handoff")
        ok("agent handoff keeps attribution")
    nav("settings"); page.locator('[name="site_name"]').fill("Independent Workspace")
    page.locator('#settings-form button[type="submit"]').click()
    expect(page.locator(".brand").first).to_contain_text("Independent Workspace")
    ok("persisted branding")
    nav("users"); page.locator('#user-form [name="username"]').fill("tester")
    page.locator('#user-form [name="password"]').fill("testing-safe-password-456")
    page.locator('#user-form button[type="submit"]').click()
    expect(page.get_by_text("tester", exact=True)).to_be_visible(timeout=12000)
    ok("team account creation")
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#chat-picker").select_option(index=1)
    expect(page.locator(".chat-thread")).to_be_visible()
    shot("mobile-chat")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "page scrolls sideways on mobile"
    page.locator('.topbar button[data-action="logout"]').click()
    expect(page.get_by_text("Welcome back.")).to_be_visible()
    ok("mobile conversation picker and sign out")
    page.locator("#username").fill("tester"); page.locator("#password").fill("testing-safe-password-456")
    page.locator("#auth-form button").click()
    nav("settings"); expect(page.locator("#password-form")).to_be_visible()
    expect(page.locator("#settings-form")).to_have_count(0)
    expect(page.locator('.rail button[data-screen="users"]')).to_have_count(0)
    ok("member sees only their own settings")

def main():
    base_url, model = (REAL, os.getenv("MALLARDBOT_E2E_MODEL", "qwen3:4b")) if REAL else (serve().url, "fake-model")
    with tempfile.TemporaryDirectory(prefix="mallardbot-browser-") as data:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
            cwd=ROOT, env={**os.environ, "MALLARDBOT_DATA_DIR": data, "DATABASE_URL": ""})
        try:
            for _ in range(100):
                try: urllib.request.urlopen(URL + "/healthz", timeout=1); break
                except Exception: time.sleep(.1)
            else: raise RuntimeError("App failed to start")
            with sync_playwright() as p:
                browser = p.chromium.launch(channel=os.getenv("MALLARDBOT_E2E_CHANNEL") or None, executable_path=os.getenv("MALLARDBOT_E2E_CHROME") or None)
                page = browser.new_page(viewport={"width": 1366, "height": 900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                scenario(page, base_url, model)
                assert not errors, errors
                ok("no uncaught JS errors. BROWSER_SMOKE_SUCCESS")
                browser.close()
        finally:
            proc.terminate()
            try: proc.wait(timeout=8)
            except subprocess.TimeoutExpired: proc.kill()
if __name__ == "__main__": main()
