"""Run the actual mobile UI with in-memory HTTP responses, no bridge or live data."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest


BASE = Path(__file__).resolve().parents[1]


class MobileOptionsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "UI smoke test requires Node and Playwright")
    def test_archive_options(self):
        env = os.environ.copy()
        result = subprocess.run(["node", "-"], cwd=BASE, env=env, input=BROWSER_TEST.encode(),
                                capture_output=True, timeout=45)
        if result.returncode == 77:
            self.skipTest("UI smoke test requires Playwright with Chromium or CHROME_PATH")
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


BROWSER_TEST = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
let chromium;
try { ({chromium} = require("playwright")); }
catch (e) { if (e.code === "MODULE_NOT_FOUND") process.exit(77); throw e; }
const executablePath = [process.env.CHROME_PATH, chromium.executablePath(),
  process.env.ProgramFiles && process.env.ProgramFiles + "/Google/Chrome/Application/chrome.exe"].find(p => p && fs.existsSync(p));
if (!executablePath) process.exit(77);

(async () => {
  const browser = await chromium.launch({headless:true, executablePath});
  try {
    const page = await browser.newPage({viewport:{width:320,height:640}, serviceWorkers:"block"});
    page.setDefaultTimeout(4000);
    const origin = "http://bridge.invalid";
    const url = origin + "/mobile";
    const nonce = "n".repeat(43), token = "t".repeat(43);
    const errors = [], posts = [], releases = [], held = [], reads = [];
    let state = "queued", dropNext = false, expire = false, listReads = 0, rejectMode = 0;
    let holdRead = false, resumeRead, paused = false;
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", async route => {
      const req = route.request(), path = new URL(req.url()).pathname;
      const headers = req.headers();
      assert.equal(new URL(req.url()).origin, origin);
      if (["/mobile", "/mobile.js", "/mobile.css"].includes(path)) {
        return route.fulfill({path:"phone" + (path === "/mobile" ? "/mobile.html" : path)});
      }
      if (path === "/mobile/pair") {
        assert.equal(headers.authorization, "Pair " + nonce);
        return route.fulfill({json:{token}});
      }
      assert.equal(headers.authorization, "Bearer " + token);
      if (expire) return route.fulfill({status:401, json:{}});
      if (path === "/mobile/check") return route.fulfill({status:paused ? 503 : 200, json:{ready:!paused}});
      if (["/mobile/inbox", "/mobile/inbox/hold", "/mobile/inbox/force"].includes(path)) {
        assert.equal(req.method(), "POST");
        const id = headers["x-request-id"], mode = headers["x-archive-mode"];
        assert.equal(path, mode ? "/mobile/inbox/" + mode : "/mobile/inbox");
        posts.push({id, mode, data:req.postDataJSON()});
        if (rejectMode) return route.fulfill({status:rejectMode, json:{}});
        if (dropNext) { dropNext = false; return route.abort(); }
        if (mode === "hold") held.push({id, created:Date.UTC(2000, 5, 1) / 1000, preview:req.postDataJSON().text.slice(0,80)});
        return route.fulfill({status:202, json:mode ? {id,state} : {id,state,accepted:true,duplicate:false}});
      }
      if (path === "/mobile/held") {
        assert.equal(req.method(), "GET");
        listReads++;
        return route.fulfill({json:{items:held}});
      }
      const id = path.split("/").pop();
      if (path === "/mobile/release/" + id) {
        assert.equal(req.method(), "POST");
        assert.equal(req.postData(), null);
        assert.equal(headers["x-archive-mode"], undefined);
        assert.equal(held[0].id, id);
        held.shift();
        releases.push(id);
        if (dropNext) { dropNext = false; return route.abort(); }
        return route.fulfill({json:{id,state}});
      }
      assert.equal(path, "/mobile/status/" + id);
      assert.equal(req.method(), "GET");
      assert.equal(req.postData(), null);
      reads.push(id);
      const reply = {id,state,path:"never-display-this",error:"never-display-this"};
      if (holdRead) await new Promise(resolve => {resumeRead = resolve;});
      return route.fulfill({json:reply});
    });
    const see = value => page.getByText(value, {exact:true}).waitFor();
    const fits = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const submit = async (text, mode, status, label) => {
      state = status;
      await page.fill("#text", text);
      await page.selectOption("#archiveMode", mode);
      await page.click("#send");
      await see(label);
      assert.deepEqual(posts.at(-1).data, {text});
      assert.equal(posts.at(-1).mode, mode || undefined);
    };
    await page.goto(url + "#links");
    await page.waitForSelector("#links[open] .steps");
    assert.equal(await page.locator("a[download]").count(), 0);
    await see("待配对");
    assert.equal(await page.isVisible("#pairInfo"), true);
    assert.equal(await page.isEnabled("#copyAuth"), false);
    assert.equal(await page.isEnabled("#copySetup"), false);
    assert.equal(await page.isVisible("#held"), false);
    await page.goto("about:blank");
    await page.goto(url + "#pair=" + nonce);
    await see("电脑已连接");
    assert.equal(page.url(), url);
    assert.equal(await page.inputValue("#archiveMode"), "");
    await submit("https://example.org/?a=1&b=2\n原话", "", "queued", "已进入 Codex 队列");
    assert.match(await page.textContent("#statusDetail"), /原归档对话/);
    const clip = "<img src=x onerror=alert(1)>" + "x".repeat(90);
    await submit(clip, "hold", "held", "已暂存到电脑");
    const first = posts.at(-1).id;
    assert.equal(await page.inputValue("#archiveMode"), "");
    assert.equal(listReads, 0);
    assert.deepEqual(await page.evaluate(() => Object.values(localStorage)), [token]);
    await page.reload();
    await see("电脑已连接");
    await page.click("#held summary");
    await page.waitForSelector("#heldList button");
    assert.equal(await page.textContent("#heldList p"), clip.slice(0,80));
    assert.equal(await page.locator("#heldList img").count(), 0);
    assert.match(await page.textContent("#heldList small"), /2000/);
    await fits();
    await page.fill("#text", "保留草稿");
    state = "grouped";
    await page.click("#heldList button");
    await see("已合并投递");
    await see("暂存列表为空");
    assert.match(await page.textContent("#statusDetail"), /归档结果仍待核实/);
    assert.match(await page.textContent("#statusDetail"), /原归档对话/);
    assert.equal(await page.inputValue("#text"), "保留草稿");
    assert.deepEqual(releases, [first]);
    dropNext = true;
    await submit("再读", "force", "linked", "暂未确认收件");
    assert.equal(await page.inputValue("#archiveMode"), "force");
    await page.click("#send");
    await see("已关联同一材料");
    assert.deepEqual(posts.at(-1), posts.at(-2));
    assert.equal(await page.inputValue("#archiveMode"), "");
    for (const [next, label] of [["partial","已部分归档"],["archived","已核实归档"],["reused","已复用旧档"]]) {
      state = next;
      await page.click("#refresh");
      await see(label);
    }
    await submit("另存", "hold", "held", "已暂存到电脑");
    const second = posts.at(-1).id;
    dropNext = true;
    await page.click("#heldList button");
    await see("暂未确认投递");
    state = "uncertain";
    await page.click("#refresh");
    await see("投递结果待核实");
    assert.match(await page.textContent("#statusDetail"), /电脑.*前 8 位/);
    assert.equal(await page.textContent("#requestId"), second);
    assert.deepEqual(releases, [first, second]);
    assert.equal(posts.length, 5);

    // Shortcut receipt lookup uses only GET and the current pairing. Wait past a
    // full batching window without waiting five minutes in the test runner.
    await page.clock.install({time:new Date(Date.UTC(2000, 5, 1))});
    await page.clock.pauseAt(new Date(Date.UTC(2000, 5, 1, 0, 1)));
    const before = reads.length;
    await page.click("#lookup summary");
    await page.fill("#lookupId", "../held");
    await page.click("#lookupSubmit");
    await see("请粘贴完整的收件编号。");
    assert.equal(reads.length, before);
    const shortcutId = require("node:crypto").randomUUID();
    state = "received";
    await page.fill("#lookupId", " " + shortcutId.toUpperCase() + " ");
    await page.click("#lookupSubmit");
    await see("电脑已收件");
    await page.waitForSelector("#stopPolling:visible");
    await fits();
    assert.deepEqual(reads.slice(before), [shortcutId]);
    await page.clock.fastForward(19999);
    assert.equal(reads.length, before + 1);
    for (let i = 1; i <= 15; i++) {
      if (i === 3) state = "queued";
      if (i === 5) state = "grouped";
      if (i === 7) state = "sending";
      await page.clock.fastForward(i === 1 ? 1 : 20000);
      await page.waitForSelector("#refresh:enabled");
      assert.equal(reads.length, before + 1 + i);
      assert.equal(reads.at(-1), shortcutId);
    }
    await see("正在处理");
    assert.match(await page.textContent("#statusDetail"), /临时对话.*侧边栏/);
    assert.match(await page.textContent("#statusDetail"), /自动查询已结束.*无需重发/);
    assert.equal(await page.isVisible("#stopPolling"), false);
    await page.clock.fastForward(60000);
    assert.equal(reads.length, before + 16);
    state = "failed";
    await page.click("#refresh");
    await see("归档未成功");
    assert.match(await page.textContent("#statusDetail"), /电脑.*前 8 位/);
    assert.doesNotMatch(await page.textContent("#receipt"), /never-display-this/);
    assert.equal(await page.isVisible("#stopPolling"), false);
    assert.deepEqual(await page.evaluate(() => Object.values(localStorage)), [token]);
    assert.equal(posts.length, 5);

    // Stop a pending read. Its stale response must not overwrite a newer receipt.
    await submit("后台处理", "", "sending", "正在处理");
    holdRead = true;
    const started = page.waitForRequest("**/mobile/status/*");
    await page.clock.fastForward(20000);
    await started;
    assert.equal(await page.isEnabled("#refresh"), false);
    assert.equal(await page.isEnabled("#lookupSubmit"), false);
    await page.click("#stopPolling");
    await page.waitForSelector("#refresh:enabled");
    holdRead = false;
    await submit("另一个收件", "", "archived", "已核实归档");
    resumeRead();
    await page.clock.fastForward(60000);
    assert.equal(await page.textContent("#requestId"), posts.at(-1).id);
    await see("已核实归档");
    assert.equal(reads.length, before + 18);
    await submit("切到后台", "", "received", "电脑已收件");
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", {value:true, configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.clock.fastForward(60000);
    assert.equal(await page.isVisible("#stopPolling"), false);
    assert.equal(reads.length, before + 18);
    await page.clock.resume();
    const postsBeforeCheck = posts.length;
    for (const [code,label] of [["legacy_receipt","旧版投递回执"],
                                ["archive_unverified","归档证据待核对"]]) {
      state = code;
      await page.click("#refresh");
      await see(label);
      assert.equal(await page.isVisible("#stopPolling"), false);
      assert.doesNotMatch(await page.textContent("#receipt"), /never-display-this/);
    }
    assert.equal(posts.length, postsBeforeCheck);
    paused = true;
    await page.click("#check");
    await see("重新连接");
    state = "partial";
    await page.click("#lookupSubmit");
    await see("已部分归档");
    assert.equal(await page.textContent("#requestId"), shortcutId);
    assert.equal(await page.isEnabled("#send"), false);
    paused = false;
    await page.click("#check");
    await see("电脑已连接");
    await page.setViewportSize({width:1200,height:800});
    for (const [mode, status] of [["hold", 403], ["force", 404]]) {
      rejectMode = status;
      const before = posts.length;
      await page.fill("#text", "旧服务必须拒绝");
      await page.selectOption("#archiveMode", mode);
      await page.click("#send");
      await page.waitForSelector("#error:visible");
      assert.match(await page.textContent("#error"), /未改用默认归档/);
      assert.equal(await page.inputValue("#text"), "旧服务必须拒绝");
      assert.equal(posts.length, before + 1);
      assert.equal(posts.at(-1).mode, mode);
    }
    rejectMode = 0;
    await submit("撤销配对后不能显示", "hold", "held", "已暂存到电脑");
    await page.waitForSelector("#heldList button");
    await fits();
    expire = true;
    await page.click("#reloadHeld");
    await see("配对已失效，请重新扫码。");
    assert.equal(await page.isVisible("#held"), false);
    assert.equal(await page.textContent("#heldList"), "");
    assert.equal(await page.isVisible("#lookup"), false);
    assert.equal(await page.inputValue("#lookupId"), "");
    assert.equal(await page.textContent("#requestId"), "");
    assert.equal(await page.evaluate(() => localStorage.length), 0);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
