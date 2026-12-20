(() => {
  "use strict";
  const pair = new URLSearchParams(location.hash.slice(1)).get("pair");
  const setupRequested = location.hash === "#install";
  const linksRequested = location.hash === "#links" || location.hash === "#xhs";
  if (location.hash || location.search) history.replaceState(null, "", "/mobile");

  const $ = id => document.getElementById(id);
  const field = $("text");
  const mode = $("archiveMode");
  const intro = $("intro").textContent;
  let phase = "archive", trialTimer, pollsLeft = 0;
  if (pair !== null) $("compose").hidden = $("guide").hidden = true;
  const modes = {
    "": ["发送归档", "同类分享最多等约 2 分钟再一起投递。相同材料可复用已核实的归档。"],
    hold: ["暂存到电脑", "先保存在电脑，不调用 Codex。之后可从暂存列表发送。"],
    force: ["强制独立归档", "立即单独投递，不合并，也不复用旧档。"]
  };
  const storageKey = "clippings.mobile.v1";
  const limit = 64 * 1024;
  const uuidPattern = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
  const maxPolls = 15, pollDelay = 20000;
  let key = "", ready = false, sending = false, checking = false;
  let previous = null, latest = "", timer, hideTimer;
  let heldVersion = 0, statusRequest = null, releasing = "";
  const credentials = () => ({Authorization: "Bearer " + key});
  const serialize = text => JSON.stringify({text});
  const sameAttempt = () => previous?.text === field.value && previous.mode === mode.value;
  $("endpoint").value = location.origin + "/mobile/inbox";

  function notice(id, message) {
    $(id).textContent = message;
    $(id).hidden = !message;
  }

  function update() {
    if (phase === "hold") mode.value = "hold";
    $("testPhone").disabled = checking || sending || !ready || phase !== "trial";
    const text = field.value;
    const bytes = new TextEncoder().encode(serialize(text)).length;
    const over = bytes > limit;
    $("count").textContent = over ? "超出 " + (bytes - limit) + " 字节，请分段"
      : text ? (bytes / 1024).toFixed(1) + " / 64 KiB" : "最多 64 KiB";
    field.readOnly = sending;
    $("check").disabled = checking || sending || !key;
    $("clear").disabled = sending || !text;
    $("copyAuth").disabled = !key || !ready || checking;
    $("copySetup").disabled = !key || !ready || checking;
    $("forget").hidden = !key;
    $("forget").disabled = checking || sending;
    $("pairInfo").hidden = !!key || checking;
    $("send").disabled = phase === "trial" || !ready || checking || sending || over || !text.trim() || text.includes("\0");
    mode.disabled = sending || phase !== "archive";
    const [label, help] = modes[mode.value];
    const detail = phase === "hold" ? "只保存在电脑上。启用 Codex 后仍需手动提交。" : help;
    if ($("modeHelp").textContent !== detail) $("modeHelp").textContent = detail;
    $("sendLabel").textContent = sending && !releasing ? "正在发送…" : sameAttempt() ? "重试同一条" : label;
    // Read-only status is still available when the worker pauses new submissions.
    $("lookup").hidden = !key;
    $("lookupSubmit").disabled = !key || checking || sending || !!statusRequest;
    $("refresh").disabled = sending || !!statusRequest;
    $("held").hidden = !ready;
    $("reloadHeld").disabled = !ready || checking || sending;
    for (const button of $("heldList").querySelectorAll("button")) {
      button.disabled = !ready || checking || sending;
    }
  }

  function setPhase(next) {
    if (next && next !== "archive") hide();
    phase = next || "archive";
    document.title = "剪报夹 · " + (phase === "trial" ? "试收" : phase === "hold" ? "暂存到电脑" : "发给 Codex");
    $("trial").hidden = phase !== "trial";
    $("compose").hidden = phase === "trial";
    $("guide").hidden = phase !== "archive";
    $("modeRow").hidden = phase !== "archive";
    $("heading").textContent = phase === "hold" ? "暂存到电脑" : "发给 Codex";
    $("intro").textContent = phase === "hold" ? "粘贴链接或文字，在电脑「暂存箱」查看。当前未启用 AI 归档。" : intro;
    if (phase !== "trial") clearTimeout(trialTimer);
  }

  // After the desktop user saves, the same address switches to a permanent receiver.
  // A readiness GET cannot submit content, even if the phone was left open.
  async function waitForSave() {
    if (!key || phase !== "trial" || pollsLeft-- <= 0 || document.hidden) return;
    try {
      const result = await request("check", {headers:credentials()});
      if (key && result.ready === true && result.setup !== "trial") {
        setPhase(result.setup);
        return connection(true, "电脑已连接");
      }
    } catch { /* The port closes briefly while switching receivers. */ }
    if (phase === "trial") trialTimer = setTimeout(waitForSave, 2400);
  }
  $("testPhone").onclick = async () => {
    if ($("testPhone").disabled) return;
    sending = true;
    update();
    try {
      const {receipt} = await request("trial", {method:"POST",headers:credentials()});
      if (!/^\d{6}$/.test(receipt)) throw new Error("Invalid receipt");
      $("trialCode").textContent = receipt;
      $("trialCode").hidden = false;
      $("testPhone").hidden = true;
      $("trialTitle").textContent = "电脑已收到测试信号";
      $("trialHint").textContent = "请核对电脑上的六位回执，再到电脑选择保存方式。";
      $("trialStatus").textContent = "保存后会自动切换。如果没变化，点右上角重新连接。";
      pollsLeft = 100;
      trialTimer = setTimeout(waitForSave, 1200);
    } catch (e) {
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      $("trialStatus").textContent = "未收到回执。请检查电脑和 Wi-Fi，再点右上角重新连接。";
    } finally {
      sending = false;
      update();
    }
  };

  function connection(online, label, message = "") {
    ready = online;
    $("connection").textContent = label;
    $("check").classList.toggle("online", online);
    notice("warning", message);
    update();
    if (!online) clearHeld();
    else if ($("held").open) loadHeld();
  }

  function hide() {
    clearTimeout(hideTimer);
    $("setupValue").value = "";
    $("setupReveal").hidden = true;
    $("setupStatus").textContent = "";
    $("authValue").value = "";
    $("reveal").hidden = true;
    $("copyStatus").textContent = "";
  }

  function forget(message) {
    setPhase("archive");
    hide();
    key = "";
    previous = null;
    mode.value = "";
    $("held").open = false;
    stopPolling();
    latest = "";
    $("requestId").textContent = "";
    $("lookupId").value = "";
    $("lookup").open = false;
    notice("lookupError", "");
    $("receipt").hidden = true;
    try { localStorage.removeItem(storageKey); } catch {}
    connection(false, "待配对", message);
  }

  function uuid() {
    const random = crypto.getRandomValues(new Uint8Array(16));
    random[6] = (random[6] & 15) | 64;
    random[8] = (random[8] & 63) | 128;
    return Array.from(random, (byte, i) =>
      ([4, 6, 8, 10].includes(i) ? "-" : "") + byte.toString(16).padStart(2, "0")
    ).join("");
  }

  async function request(path, options, ctrl = new AbortController()) {
    const timeout = setTimeout(() => ctrl.abort(), 12000);
    try {
      const response = await fetch("/mobile/" + path, {
        cache: "no-store", credentials: "omit", redirect: "error", mode: "same-origin",
        referrerPolicy: "same-origin", signal: ctrl.signal, ...options
      });
      if (!response.ok) throw Object.assign(new Error("request failed"), {status: response.status});
      return await response.json();
    } finally {
      clearTimeout(timeout);
    }
  }

  async function connect(nonce) {
    if (checking || sending) return;
    checking = true;
    connection(false, nonce ? "正在配对" : "正在连接");
    let note = "";
    try {
      if (nonce !== null) {
        try {
          if (!/^[\w-]{43}$/.test(nonce)) throw new Error("invalid code");
          const result = await request("pair", {method: "POST", headers: {Authorization: "Pair " + nonce}});
          if (!result.token || typeof result.token !== "string") throw new Error("invalid result");
          key = result.token;
          try { localStorage.setItem(storageKey, key); }
          catch { note = "浏览器未能保存配对，关闭页面后需重新扫码。"; }
        } catch {
          note = "配对未成功。请检查同一 Wi-Fi，并在电脑生成新的二维码。";
          if (key) note += "正在沿用原有配对。";
        }
      }
      if (!key) return connection(false, "待配对", note);
      const result = await request("check", {headers: credentials()});
      if (result.ready !== true) throw new Error("not ready");
      setPhase(result.setup);
      connection(true, "电脑已连接", note);
    } catch (e) {
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      connection(false, "重新连接", e.status === 503 ? "电脑暂停接收，请检查归档服务。" :
        "暂时连不上电脑。请确认电脑在线、两端在同一 Wi-Fi，再点右上角重新连接。");
    } finally {
      checking = false;
      update();
    }
  }

  const states = {
    received: ["电脑已收件", "正在等待处理。可保留编号，稍后查状态。"],
    sending: ["正在处理", "路由由电脑端配置。临时对话不显示在侧边栏，请在电脑的「近期归档与状态」核对结果。"],
    queued: ["已进入 Codex 队列", "这条发到了原归档对话。入队后还需核实归档结果。"],
    legacy_receipt: ["旧版投递回执", "旧版只记录了投递，请在电脑知识库搜索编号前 8 位，核对笔记。"],
    archive_unverified: ["归档证据待核对", "暂时无法核实原笔记或索引。请在电脑按编号核对，避免重复发送。"],
    held: ["已暂存到电脑", "尚未发给 Codex。需要归档时，从下方暂存列表发送。"],
    linked: ["已关联同一材料", "正在等同一材料的处理结果。稍后可查状态。"],
    reused: ["已复用旧档", "电脑已核实已有归档，本次无需重复处理。"],
    grouped: ["已合并投递", "同一材料已合并发到原归档对话，归档结果仍待核实。"],
    archived: ["已核实归档", "已查到对应的归档记录。可在电脑的知识库查看。"],
    partial: ["已部分归档", "可能只记录了链接。请在电脑「近期归档与状态」双击笔记，查看实读范围和缺项。"],
    uncertain: ["投递结果待核实", "请在电脑「近期归档与状态」核对编号前 8 位，避免重复发送。"],
    failed: ["归档未成功", "请在电脑「近期归档与状态」核对编号前 8 位，再决定是否重试。"],
    simulated: ["模拟收件", "当前为测试模式，内容未发给 Codex。"],
    pending: ["暂未确认收件", "请先查状态。留在本页，原文和处理方式不变时可用同一编号重试。"],
    releasePending: ["暂未确认投递", "请先查状态或刷新暂存列表，避免重复发送。"],
    unavailable: ["暂时查不到状态", "请确认编号来自本次配对，稍后再查，或在电脑的剪报夹核查。"]
  };
  function stopPolling() {
    clearTimeout(timer);
    statusRequest?.abort();
    statusRequest = null;
    $("stopPolling").hidden = true;
    update();
  }

  function receipt(id, state, polls = 0) {
    clearTimeout(timer);
    latest = id;
    $("receipt").hidden = false;
    $("requestId").textContent = id;
    const info = Object.hasOwnProperty.call(states, state) ? states[state] : states.unavailable;
    $("state").textContent = info[0];
    $("statusDetail").textContent = state === "held" && phase === "hold"
      ? "可在电脑暂存箱查看。以后启用 Codex 也不会自动发送。" : info[1];
    const waiting = ["received", "sending", "linked", "queued", "grouped"].includes(state);
    const more = polls > 0 && !document.hidden && waiting;
    if (waiting && polls === 0) {
      $("statusDetail").textContent += " 自动查询已结束，稍后可刷新状态，无需重发。";
    }
    $("stopPolling").hidden = !more;
    if (more) {
      // Schedule only after the previous response. Polling never resubmits a clip.
      timer = setTimeout(() => refresh(polls - 1, id), pollDelay);
    }
  }

  async function refresh(polls, id = latest) {
    if (!id || !key || statusRequest || sending || document.hidden) return;
    clearTimeout(timer);
    const ctrl = new AbortController();
    statusRequest = ctrl;
    update();
    try {
      const result = await request("status/" + id, {headers: credentials()}, ctrl);
      if (ctrl !== statusRequest) return;
      if (result.id !== id || typeof result.state !== "string") throw new Error("invalid status");
      if (previous?.id === id) {
        if (sameAttempt()) {
          field.value = "";
          mode.value = "";
        }
        previous = null;
        notice("error", "");
        update();
      }
      receipt(id, result.state, polls);
      if (result.state === "held" && $("held").open) loadHeld();
    } catch (e) {
      if (ctrl !== statusRequest) return;
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      receipt(id, previous?.id === id ? "pending" : "unavailable");
    } finally {
      if (ctrl === statusRequest) {
        statusRequest = null;
        update();
      }
    }
  }

  $("composer").addEventListener("submit", async event => {
    event.preventDefault();
    update();
    if ($("send").disabled) return;
    stopPolling();
    const text = field.value;
    const id = sameAttempt() ? previous.id : uuid();
    previous = {text, id, mode: mode.value};
    sending = true;
    notice("error", "");
    update();
    try {
      const headers = {...credentials(), "Content-Type": "application/json", "X-Request-ID": id};
      if (mode.value) headers["X-Archive-Mode"] = mode.value;
      // Older receivers ignore new headers. A dedicated path prevents a hold from being delivered.
      const path = mode.value ? "inbox/" + mode.value : "inbox";
      const result = await request(path, {method: "POST", headers, body: serialize(text)});
      if (result.id !== id || result.accepted === false || typeof result.state !== "string") {
        throw new Error("invalid receipt");
      }
      previous = null;
      field.value = "";
      mode.value = "";
      receipt(id, result.state, maxPolls);
      if (result.state === "held" && $("held").open) loadHeld();
    } catch (e) {
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      if (mode.value && [403, 404, 405].includes(e.status)) {
        return notice("error", "电脑拒绝了本次操作。请核对页面地址和接收服务版本，未改用默认归档。");
      }
      const reason = {
        400: "请检查文字格式。", 403: "电脑拒绝此次请求，请核对页面地址。若电脑设置已更改，请点右上角重新连接。",
        409: "编号冲突，请先在电脑的剪报夹核查。", 413: "内容过长，请分段。",
        503: "电脑暂停接收，请稍后重试。"
      }[e.status];
      if (reason) notice("error", reason);
      else receipt(id, "pending");
    } finally {
      sending = false;
      update();
    }
  });

  function clearHeld() {
    heldVersion++;
    $("heldList").textContent = "";
    $("heldStatus").textContent = "";
  }

  function heldRow({id, preview, created}) {
    const item = document.createElement("li");
    const text = document.createElement("p");
    text.textContent = preview;
    const row = document.createElement("div");
    row.className = "row";
    const date = document.createElement("small");
    date.textContent = new Date(created * 1000).toLocaleString("zh-CN");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "发送归档";
    button.disabled = sending || checking;
    button.onclick = () => release(id, button);
    row.append(date);
    if (phase === "archive") row.append(button);
    item.append(text, row);
    return item;
  }

  async function loadHeld() {
    clearHeld();
    if (!key || !ready || !$("held").open) return;
    const version = heldVersion;
    $("heldStatus").textContent = "正在读取暂存列表…";
    try {
      const {items} = await request("held", {headers: credentials()});
      if (version !== heldVersion) return;
      if (!Array.isArray(items) || !items.every(item => item && typeof item.id === "string" && uuidPattern.test(item.id)
          && Number.isFinite(item.created) && typeof item.preview === "string")) {
        throw new Error("invalid list");
      }
      $("heldStatus").textContent = items.length ? "本次配对共暂存 " + items.length + " 条" : "暂存列表为空";
      for (const item of items) $("heldList").append(heldRow(item));
    } catch (e) {
      if (version !== heldVersion) return;
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      $("heldStatus").textContent = "暂时无法读取，请刷新列表。";
    }
  }

  async function release(id, button) {
    if (!key || !ready || sending || checking || !button.isConnected) return;
    stopPolling();
    sending = true;
    releasing = id;
    button.textContent = "正在发送…";
    update();
    try {
      const result = await request("release/" + id, {method: "POST", headers: credentials()});
      if (result.id !== id || typeof result.state !== "string") throw new Error("invalid receipt");
      receipt(id, result.state, maxPolls);
      loadHeld();
    } catch (e) {
      if (e.status === 401) return forget("配对已失效，请重新扫码。");
      receipt(id, "releasePending");
      clearHeld();
      $("heldStatus").textContent = "请刷新列表，确认暂存状态。";
    } finally {
      releasing = "";
      sending = false;
      update();
      if (!$("receipt").hidden) $("receipt").scrollIntoView({block: "nearest"});
    }
  }

  async function copy(secret, setup = false) {
    if (secret && (!key || !ready || checking)) return;
    if (secret) hide();
    const node = $(setup ? "setupValue" : secret ? "authValue" : "endpoint");
    const status = $(setup ? "setupStatus" : secret ? "copyStatus" : "urlStatus");
    const value = setup ? JSON.stringify({endpoint: location.origin + "/mobile/inbox",
      authorization: credentials().Authorization}) : secret ? credentials().Authorization : node.value;
    let copied = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
        copied = true;
      }
    } catch {}
    if (!copied) {
      if (secret) {
        hide();
        $(setup ? "setupReveal" : "reveal").hidden = false;
        node.value = value;
        hideTimer = setTimeout(hide, 45000);
      }
      node.focus();
      node.select();
      node.setSelectionRange(0, value.length);
      try { copied = document.execCommand("copy"); } catch {}
      if (secret && copied) hide();
    }
    status.textContent = copied ? (setup ? "已复制，请粘贴到你自己的空白模板。" : "已复制。")
      : "请长按配置框，选择 Select All → Copy。";
  }

  $("copyUrl").onclick = () => copy(false);
  $("copyAuth").onclick = () => copy(true);
  $("copySetup").onclick = () => copy(true, true);
  $("hideSetup").onclick = hide;
  $("templateSetup").ontoggle = () => { if (!$("templateSetup").open) hide(); };
  $("hideAuth").onclick = hide;
  $("shortcut").ontoggle = () => { if (!$("shortcut").open) hide(); };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      hide();
      stopPolling();
      clearTimeout(trialTimer);
    } else if (phase === "trial" && !$("trialCode").hidden) {
      clearTimeout(trialTimer);
      waitForSave();
    }
  });
  $("stopPolling").onclick = stopPolling;
  $("refresh").onclick = () => refresh(maxPolls);
  $("lookupForm").onsubmit = async event => {
    event.preventDefault();
    if ($("lookupSubmit").disabled) return;
    const id = $("lookupId").value.trim().toLowerCase();
    if (!uuidPattern.test(id)) return notice("lookupError", "请粘贴完整的收件编号。");
    notice("lookupError", "");
    await refresh(maxPolls, id);
    if (id === latest) $("receipt").scrollIntoView({block: "nearest"});
  };
  $("check").onclick = () => connect(null);
  mode.onchange = update;
  $("held").ontoggle = loadHeld;
  $("reloadHeld").onclick = loadHeld;
  $("clear").onclick = () => {
    field.value = "";
    mode.value = "";
    notice("error", "");
    update();
    field.focus();
  };
  field.oninput = () => { notice("error", ""); update(); };
  $("forget").onclick = () => {
    if (confirm("清除此浏览器保存的配对？之后将无法查看这次配对的暂存。已设置的快捷指令仍可使用。")) forget("");
  };
  try { key = localStorage.getItem(storageKey) || ""; } catch {}
  if (setupRequested || linksRequested) {
    const guide = $(linksRequested ? "links" : "shortcut");
    guide.open = true;
    requestAnimationFrame(() => guide.scrollIntoView({block: "start"}));
  }
  connect(pair);
})();
