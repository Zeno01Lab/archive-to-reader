"""Two real server lifetimes and one clean browser profile. Never invoke Codex."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from onboarding import Trial, Receiver
from test_onboarding import free_port
from tempfile import TemporaryDirectory


class PhoneSetupTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Requires Node and Playwright")
    def test_live_page_changes_after_desktop_save_without_resending(self):
        import threading
        from queue import Queue
        with TemporaryDirectory() as folder:
            root = Path(folder)
            port = free_port()
            outcome = Queue()
            with Trial("127.0.0.1", port) as trial:
                url = trial.issue()
                def browser():
                    try:
                        self.browse(root, url, "live")
                        outcome.put(True)
                    except BaseException as err:
                        outcome.put(err)
                worker = threading.Thread(target=browser, daemon=True)
                worker.start()
                for _ in range(150):
                    if trial.receipt or not worker.is_alive():
                        break
                    worker.join(.06)
                if not worker.is_alive():
                    result = outcome.get(timeout=2)
                    if isinstance(result, BaseException):
                        raise result
                self.assertTrue(trial.receipt)
                config = trial.finish(root)
            with Receiver(config):
                worker.join(35)
                self.assertFalse(worker.is_alive())
                result = outcome.get(timeout=2)
                if isinstance(result, BaseException):
                    raise result
                self.assertIs(result, True)

    @unittest.skipUnless(shutil.which("node"), "Requires Node and Playwright")
    def test_scan_test_and_hold_across_restart(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            port = free_port()
            with Trial("127.0.0.1", port) as trial:
                self.browse(root, trial.issue(), "trial")
                self.assertRegex(trial.receipt, r"^\d{6}$")
                config = trial.finish(root)
            with Receiver(config):
                self.browse(root, f"http://127.0.0.1:{port}/mobile", "hold")

    def browse(self, root, link, phase):
        args = {"link": link, "phase": phase, "profile": str(root / "test-profile.json")}
        result = subprocess.run(["node", "-e", BROWSER], cwd=ROOT,
                                input=json.dumps(args).encode(), capture_output=True, timeout=35)
        if result.returncode == 77:
            self.skipTest("Requires Playwright with Chromium or CHROME_PATH")
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


BROWSER = r"""
const fs = require("node:fs"), assert = require("node:assert/strict");
let chromium;
try { ({chromium} = require("playwright")); }
catch (e) { if (e.code === "MODULE_NOT_FOUND") process.exit(77); throw e; }
const executablePath = [process.env.CHROME_PATH, chromium.executablePath(),
  process.env.ProgramFiles && process.env.ProgramFiles + "/Google/Chrome/Application/chrome.exe"].find(p => p && fs.existsSync(p));
if (!executablePath) process.exit(77);
const {link, phase, profile} = JSON.parse(fs.readFileSync(0, "utf8"));
(async () => {
  const browser = await chromium.launch({headless:true, executablePath});
  try {
    const page = await browser.newPage({viewport:{width:320,height:640}, isMobile:true,
      storageState: phase === "hold" ? profile : undefined, serviceWorkers:"block"});
    page.setDefaultTimeout(4000);
    const posts = [], errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", route => {
      const req = route.request(), url = new URL(req.url());
      assert.equal(url.origin, new URL(link).origin);
      assert.equal(url.search, "");
      if (req.method() === "POST") posts.push([url.pathname, req.postData()]);
      return route.continue();
    });
    await page.goto(link);
    await page.getByText("电脑已连接", {exact:true}).waitFor();
    assert.equal(new URL(page.url()).hash, "");
    if (phase !== "hold") {
      assert.equal(await page.locator("#text").isVisible(), false);
      await page.getByRole("button",{name:"发送测试信号"}).click();
      await page.locator("#trialCode").waitFor();
      assert.match(await page.textContent("#trialCode"), /^\d{6}$/);
      assert.equal(await page.locator("#send").isVisible(), false);
      assert.deepEqual(posts,[["/mobile/pair",null],["/mobile/trial",null]]);
      await page.context().storageState({path:profile});
    }
    if (phase === "live") {
      await page.locator("#text").waitFor({timeout:8000});
      assert.deepEqual(posts.map(p=>p[0]),["/mobile/pair","/mobile/trial"]);
      posts.length = 0;
    }
    if (phase !== "trial") {
      assert.equal(await page.isVisible("#trial"),false);
      assert.equal(await page.isVisible("#archiveMode"),false);
      assert.equal(await page.isVisible("#copySetup"),false);
      for (const message of ["example one", "example two"]) {
        await page.fill("#text",message);
        await page.getByRole("button",{name:"暂存到电脑"}).click();
        await page.waitForFunction(() => document.querySelector("#text").value === "");
      }
      await page.click("#held > summary");
      await page.locator("#heldList li").nth(1).waitFor();
      assert.equal(await page.locator("#heldList button").count(),0);
      assert.deepEqual(posts.map(p => p[0]), ["/mobile/inbox/hold","/mobile/inbox/hold"]);
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
