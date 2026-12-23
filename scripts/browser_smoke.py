"""End-to-end browser smoke test against isolated DB and real local Ollama."""
import os, secrets, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
PORT=18098
URL=f"http://127.0.0.1:{PORT}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
def main():
 with tempfile.TemporaryDirectory(prefix="mallardbot-browser-") as data:
  proc=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(PORT)],cwd=ROOT,env={**os.environ,"MALLARDBOT_DATA_DIR":data},stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  try:
   for _ in range(100):
    try: urllib.request.urlopen(URL+"/healthz",timeout=1);break
    except Exception: time.sleep(.1)
   else: raise RuntimeError("App failed to start")
   with sync_playwright() as p:
    b=p.chromium.launch(headless=True,executable_path=CHROME)
    page=b.new_page(viewport={"width":1366,"height":900})
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(URL,wait_until="domcontentloaded")
    expect(page.get_by_text("Make it yours.")).to_be_visible()
    page.locator("#username").fill("browserowner")
    page.locator("#password").fill(secrets.token_urlsafe(24))
    page.locator("#auth-form button").click()
    expect(page.get_by_text("Good to have you here.")).to_be_visible(timeout=12000)
    print("PASS first owner account and workspace",flush=True)
    page.locator('.rail button[data-screen="models"]').click()
    page.locator('button[data-action="test-provider"]').click()
    expect(page.get_by_text("Discovered models")).to_be_visible(timeout=15000)
    print("PASS Ollama model discovery",flush=True)
    page.locator('button[data-screen="agents"]').click()
    page.locator('button[data-action="create-agent"]').click()
    page.locator('#agent-form [name="name"]').fill("QA Assistant")
    page.locator('#agent-form [name="model"]').fill("qwen3:4b")
    page.locator('#agent-form button[type="submit"]').click()
    expect(page.get_by_text("QA Assistant")).to_be_visible(timeout=12000)
    print("PASS agent creation",flush=True)
    page.locator('button[data-action="start-agent"]').first.click()
    expect(page.locator("#message-form textarea")).to_be_visible(timeout=12000)
    page.locator("#message-form textarea").fill("Reply with BROWSER_MODEL_OK, no other text.")
    page.locator("#message-form button[type=submit]").click()
    expect(page.get_by_text("BROWSER_MODEL_OK",exact=True)).to_be_visible(timeout=120000)
    print("PASS browser-to-real-local-model chat",flush=True)
    page.locator('button[data-screen="settings"]').click()
    page.locator('[name="site_name"]').fill("Independent Workspace")
    page.locator('#settings-form button[type="submit"]').click()
    expect(page.locator(".brand").first).to_contain_text("Independent Workspace")
    print("PASS persisted branding",flush=True)
    page.locator('button[data-screen="users"]').click()
    page.locator('#user-form [name="username"]').fill("tester")
    page.locator('#user-form [name="password"]').fill("testing-safe-password-456")
    page.locator('#user-form button[type="submit"]').click()
    expect(page.get_by_text("tester",exact=True)).to_be_visible(timeout=12000)
    print("PASS team account creation",flush=True)
    page.set_viewport_size({"width":390,"height":844})
    page.locator('button[data-screen="home"]').click()
    expect(page.get_by_text("Good to have you here.")).to_be_visible()
    print("PASS mobile width",flush=True)
    page.set_viewport_size({"width":1366,"height":900})
    page.locator('button[data-action="logout"]').click()
    expect(page.get_by_text("Welcome back.")).to_be_visible()
    assert not errors,errors
    print("PASS logout; no uncaught JS errors. BROWSER_SMOKE_SUCCESS",flush=True)
    b.close()
  finally:
   proc.terminate()
   try:proc.wait(timeout=4)
   except subprocess.TimeoutExpired:proc.kill()
if __name__=="__main__":main()
