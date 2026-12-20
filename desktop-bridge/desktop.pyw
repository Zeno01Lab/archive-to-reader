"""Local control panel. A QR is created only on demand and never written to disk."""
from pathlib import Path
import http.client
import json
import os
import queue
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import socket

import archive_proof
import short_store
from file_actions import ARCHIVE_EXTENSIONS, MAX_FILES, MAX_BYTES, archive_files, open_localsend
from mobile_access import MobileAccess, TTL
from server import load_config, canonical_id
from onboarding import Receiver, launch_state
from setup_window import Wizard, brand, draw_code

ROOT = (Path(sys.executable).resolve().parent / "desktop-bridge"
        if getattr(sys, "frozen", False) else Path(__file__).resolve().parent)
CONFIG = ROOT / ".private" / "config.json"
VAULT = ROOT / "知识库"
BG, WHITE, INK, GREEN, MUTED, LIGHT = "#f0f6f2", "#ffffff", "#17372f", "#105c49", "#506860", "#e2efe7"
F = "Microsoft YaHei UI"
MODES = {"short": "按批短对话", "original": "固定原对话"}
STATES = {
    "received": "已收件", "sending": "投递中", "queued": "已进入 Codex 队列",
    "held": "本地暂存", "linked": "已关联，等待投递", "grouped": "已随原单入队",
    "archived": "已归档", "partial": "部分读取 / 核验不足", "reused": "已复用归档",
    "archive_unverified": "归档证据待核对",
    "uncertain": "需核对原对话", "simulated": "模拟收件",
    "running": "整理中", "failed": "处理失败", "unknown": "结果待核对",
}


def address():
    cfg = load_config(CONFIG)
    if cfg.get("thread_id") is not None:
        canonical_id(cfg["thread_id"])
    return cfg["host"], cfg["port"], Path(cfg["db_path"])


def local_db():
    db = address()[2]
    if not db.is_file():
        raise ValueError("收件箱尚未建立。")
    return db


def note_file(row):
    """Only open an existing Markdown note inside the local vault. Recheck on click."""
    name = row.get("path")
    if (row["state"] not in {"archived", "partial", "reused", "archive_unverified"}
            or not isinstance(name, str) or not name or any(c in name for c in "?#=&%")
            or archive_proof._relative(name) != name):
        return None
    try:
        path = VAULT / name
        if (not any(Path(part).is_reserved() for part in name.split("/"))
                and archive_proof._local(VAULT) and archive_proof._inside(VAULT, name)
                and path.is_file()):
            return path
    except OSError:
        pass
    return None


def short_id(value):
    return value[:8] if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{8}[-a-fA-F0-9]{0,28}", value) else "—"


def history_values(row):
    # Never echo text, URLs, receipts or raw errors, including for older jobs.
    state = row["state"]
    pending = state in {"received", "held", "linked"}
    mode = "待领取" if pending else MODES.get(row["mode"], "—")
    path = note_file(row)
    status = STATES.get(state, "待核对")
    if state == "queued" and row.get("legacy_receipt"):
        status = "旧版回执 · 待核对"
        mode = "—"
    elif state in {"archived", "reused"} and not path:
        status = "归档路径待核对"
    return (time.strftime("%m/%d %H:%M", time.localtime(row["created_at"])),
            short_id(row["id"]), "—" if pending else short_id(row.get("batch_id")), mode,
            status, path.relative_to(VAULT).as_posix() if path else "—")


def can_retry(row):
    return (row["mode"] == "short" and row["state"] in {"unknown", "failed"}
            and not row.get("path") and not row.get("is_alias"))


def check():
    host, port, db = address()
    if not db.is_file():
        raise ValueError("收件箱尚未建立。")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as test:
        test.bind((host, 0))
    client = http.client.HTTPConnection(host, port, timeout=3)
    try:
        client.request("GET", "/health")
        reply = client.getresponse()
        data = json.loads(reply.read(4096))
        if (reply.status != 200 or data.get("service") != "phone-to-codex-bridge"
                or data.get("dry_run") or data.get("worker_stopped")):
            raise ValueError("接收器尚未就绪。")
        cfg = load_config(CONFIG)
        if cfg.get("panel_receiver") and (
                (cfg.get("delivery") == "hold" and data.get("archive_mode") != "hold")
                or (cfg.get("delivery") != "hold" and data.get("archive_mode") not in MODES)):
            raise ValueError("处理方式不一致，请重新启动本目录的接收器。")
        route = "original" if cfg["xhs_chrome"] else "panel"
        if (data.get("routing_version") != 4 or
                any(data.get(key) != route for key in ("paired_xhs_route", "inbox_xhs_route"))):
            raise ValueError("小红书分流配置不一致，请重启本目录的接收器。")
        client.request("GET", "/mobile")
        response = client.getresponse()
        if response.status != 200 or b"/mobile.js" not in response.read(65536):
            raise ValueError("请先更新并重启电脑接收器。")
    finally:
        client.close()
    return f"http://{host}:{port}/mobile", db


def label(parent, text, size=10, color=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"], font=(F, size, "bold" if bold else "normal"),
                    anchor="w", justify="left", **kwargs)


def button(parent, text, action, primary=False):
    return tk.Button(parent, text=text, command=action, font=(F, 10, "bold"),
                     bg=GREEN if primary else LIGHT, fg=WHITE if primary else GREEN,
                     activebackground="#327561", activeforeground=WHITE,
                     padx=15, pady=8, relief="flat", bd=0, cursor="hand2")


class Panel:
    def __init__(self, root, controller=None):
        self.root = root
        self.controller = controller
        self.hold = load_config(CONFIG).get("delivery") == "hold"
        self.active = True
        self.events = queue.Queue()
        self.pending = set()
        self.url = self.db = None
        self.dialog = None
        self.results = None
        root.title("剪报夹   /   手机与电脑")
        root.configure(bg=BG, padx=22, pady=18)
        root.resizable(False, False)
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x")
        label(head, "剪报夹", 18, GREEN, True).pack(side="left")
        self.badge = button(head, "检查归档服务", self.health)
        self.badge.pack(side="right")
        if controller:
            button(head, "网络设置", lambda: controller.edit("network")).pack(side="right", padx=7)
            button(head, "打开知识库", self.open_vault).pack(side="right", padx=5)
            if not self.hold:
                button(head, "归档设置", lambda: controller.edit("archive")).pack(side="right")
        self.description = label(root, "正在连接本机接收器…", 9, MUTED)
        self.description.pack(fill="x", pady=(5, 4))
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", pady=(0, 12))
        self.mode_label = label(bar, "正在读取归档模式…", 10, GREEN, True)
        self.mode_label.pack(side="left")
        self.switches = {}
        if self.hold and controller:
            button(bar, "启用 Codex", lambda: controller.edit("destination")).pack(side="right")
        switches = () if self.hold else (("original", "切回固定原对话"), ("short", "切到按批短对话"))
        for mode, action in switches:
            switch = button(bar, action, lambda m=mode: self.refresh_mode(m))
            switch.pack(side="right", padx=(8, 0))
            self.switches[mode] = switch
        self.row("01    手机发链接", "已配对的手机直接打开原网页。新手机请扫码。" if self.hold else
                 "相机扫码后粘贴发送。页面里也能设置 iPhone 分享菜单。",
                 ("显示配对码", self.pair), ("撤销网页配对", self.revoke))
        self.row("02    LocalSend 互传文件", "两端打开 LocalSend，核对清单和收件设备。普通互传不会提交归档。",
                 ("打开 LocalSend", lambda: self.transfer(False)), ("选文件发到手机", lambda: self.transfer(True)))
        if self.hold:
            self.row("03    本机暂存箱", "查看收到的链接和文字。启用 Codex 后也需要手动选择要发送的内容。",
                     ("暂存箱", self.held), ("近期收件记录", self.history))
        else:
            self.row("03    交给 Codex 整理", "已启用 Chrome 核读时，小红书走固定对话。切换模式不会重发旧任务。",
                     ("选择文件归档", self.archive), ("近期归档与状态", self.history),
                     ("节省统计", self.savings), ("暂存箱", self.held))
        self.status = label(root, "明文 HTTP，仅限可信专用网络。" +
                            ("关闭窗口即停止接收。" if controller else ""), 9, MUTED)
        self.status.pack(fill="x", pady=(4, 0))
        self.timer = self.root.after(80, self.drain)
        self.health()

    def open_vault(self):
        try:
            if not VAULT.is_dir() or not archive_proof._local(VAULT):
                raise OSError
            os.startfile(VAULT)
        except OSError:
            messagebox.showinfo("剪报夹", "请检查当前安装目录下的知识库文件夹。")

    def refresh_mode(self, target=None):
        # Local setting and history remain accessible if the receiver is offline.
        if getattr(self, "hold", False):
            self.mode_label.config(text="仅暂存到电脑    ·    未启用 Codex")
            return
        try:
            db = local_db()
            if target == "original" and not load_config(CONFIG).get("thread_id"):
                self.status.config(text="请先在本机配置固定对话编号，并重启接收器。")
                return
            if target is not None:
                short_store.set_mode(db, target)
            mode = short_store.get_mode(db)
            extra = "    ·    小红书固定核读" if load_config(CONFIG)["xhs_chrome"] else ""
            self.mode_label.config(text="默认模式    " + MODES[mode] + extra)
            if target is not None:
                self.status.config(text=f"已选择{MODES[mode]}。下一批生效，已投递的材料不受影响。")
        except (OSError, ValueError, KeyError, sqlite3.Error, RuntimeError):
            mode = None
            self.mode_label.config(text="归档模式暂不可用")
            if target is not None:
                self.status.config(text="切换结果未确认，请检查接收器版本并点右上角重新检查。")
        for key, switch in self.switches.items():
            switch.config(state="normal" if mode and key != mode else "disabled")

    def row(self, title, desc, *actions):
        card = tk.Frame(self.root, bg=WHITE, padx=17, pady=12)
        card.pack(fill="x", pady=(0, 10))
        label(card, title, 12, INK, True).pack(fill="x")
        label(card, desc, 10, MUTED).pack(fill="x", pady=(4, 10))
        for i, (name, fn) in enumerate(actions):
            button(card, name, fn, not i).pack(side="left", padx=(0, 10))

    def drain(self):
        if not self.active:
            return
        try:
            while True:
                key, callback, value = self.events.get_nowait()
                self.pending.discard(key)
                callback(value)
        except queue.Empty:
            pass
        finally:
            if self.active:
                self.timer = self.root.after(80, self.drain)

    def run(self, key, work, callback):
        if key in self.pending:
            return
        self.pending.add(key)
        def worker():
            try:
                result = work()
            except Exception as exc:
                result = exc
            self.events.put((key, callback, result))
        threading.Thread(target=worker, daemon=True).start()

    def health(self, then=None):
        if not self.active:
            return
        if "check" in self.pending:
            if then:
                self.root.after(350, lambda: self.health(then))
            return
        self.refresh_mode()
        self.badge.config(text="检查中…")
        def done(result):
            if isinstance(result, Exception):
                self.description.config(text="服务或配置未就绪。检查网络，修改配置后重启本目录的接收器。")
                self.badge.config(text="重新连接")
                if then:
                    messagebox.showwarning("无法连接接收器", str(result))
                return
            self.url, self.db = result
            self.description.config(text="接收器在线    ·    " + self.url)
            self.badge.config(text="接收在线  ↻" if self.hold else "归档在线  ↻")
            if then:
                then()
        self.run("check", check, done)

    def pair(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        self.health(self.show_pair)

    def show_pair(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        if self.url.startswith("http://127."):
            messagebox.showinfo("仅本机模式", "手机无法访问回环地址。请点「网络设置」选择电脑的 Wi-Fi 地址，再生成配对码。"
                                if getattr(self, "controller", None) else
                                "手机无法访问本机回环地址。请先将本地配置的 host 改为电脑的私有局域网 IPv4 地址并重启接收器。")
            return
        slot = MobileAccess(self.db)
        existing = slot.state() == "paired"
        if existing and not messagebox.askokcancel("重新配对",
                "已配对过一台设备。新设备扫码成功后，原网页和 iPhone 快捷指令的授权将失效。继续生成吗？"):
            return
        window = self.dialog = tk.Toplevel(self.root, bg=WHITE, padx=20, pady=18)
        window.title("用手机相机扫码")
        window.transient(self.root)
        window.resizable(False, False)
        label(window, "用手机相机扫码", 15, GREEN, True).pack()
        label(window, "两端连接同一可信 Wi-Fi，在手机浏览器中打开。", 10, MUTED).pack(pady=5)
        nonce = slot.issue()
        canvas = draw_code(window, self.url + "#pair=" + nonce)
        started = time.monotonic()
        clock = label(window, "", 10, GREEN, True)
        clock.pack(pady=4)
        label(window, "请勿分享二维码。安卓 HTTP Shortcuts 不受影响。", 9, MUTED).pack()
        button(window, "关闭", window.destroy).pack(pady=(12, 0))
        def tick():
            seconds = TTL - int(time.monotonic() - started)
            state = slot.state(nonce)
            if seconds <= 0 or state != "waiting":
                canvas.destroy()
                clock.config(text="已过期，请关闭并重新生成。" if seconds <= 0 or state == "empty"
                             else "配对码已使用或更换，请在手机上确认连接。")
                return
            clock.config(text=f"仅用一次    ·    剩余 {seconds//60}:{seconds%60:02d}")
            window.after(1000, tick)
        tick()

    def revoke(self):
        if messagebox.askyesno("撤销网页配对", "让当前二维码、网页和 iPhone 快捷指令立即失效？安卓 HTTP Shortcuts 不受影响。"):
            db = address()[2]
            if db.is_file():
                MobileAccess(db).revoke()
                self.status.config(text="已撤销网页与 iPhone 配对。")

    def transfer(self, select):
        paths = filedialog.askopenfilenames(title="选择要发到手机的文件") if select else ()
        if select and not paths:
            return
        open_localsend(paths)
        self.status.config(text="请在 LocalSend 核对全部待发项和设备，再确认传输。" if select
                           else "请让两端打开 LocalSend，并核对设备名称。")

    def archive(self):
        if not load_config(CONFIG).get("thread_id"):
            messagebox.showwarning("未配置固定对话", "桌面文件需要固定对话。请在本机配置后重启接收器。")
            return
        if "files" in self.pending:
            return
        self.health(self.pick)

    def pick(self):
        paths = filedialog.askopenfilenames(title="选择要交给 Codex 的文件", initialdir=str(Path.home() / "Downloads"),
                    filetypes=[("可归档文件", " ".join("*"+s for s in sorted(ARCHIVE_EXTENSIONS)))])
        if not paths or "files" in self.pending:
            return
        size = sum(Path(p).stat().st_size for p in paths)
        if len(paths) > MAX_FILES or size > MAX_BYTES:
            messagebox.showwarning("请分批选择", "一次最多 12 个文件，合计 200 MiB。")
            return
        names = "\n".join(Path(p).name for p in paths)
        if not messagebox.askokcancel("确认交给 Codex 归档",
                f"共 {len(paths)} 个文件，合计 {size/1048576:.2f} MiB\n\n{names}\n\n"
                "将在电脑保留副本，桌面选取的文件仍交给固定原对话做阅读和 OCR。请确认允许分享原文件名和材料。", default="cancel"):
            return
        self.status.config(text="正在保存副本并提交，请勿关闭…")
        def done(result):
            if isinstance(result, Exception):
                self.status.config(text="未确认收件，请先核对近期归档与状态。")
                messagebox.showwarning("归档提示", str(result))
            else:
                self.status.config(text="电脑已收件    ·    " + result["id"][:8] + "    ·    可在近期归档与状态核对投递。")
        self.run("files", lambda: archive_files(paths, CONFIG), done)

    def savings(self):
        from economy_report import report
        result = report(address()[2])
        data = result.get("dispatch")
        if not data:
            messagebox.showinfo("节省统计", "接收器尚未升级。")
            return
        states = result["new"]
        short = result.get("short", {})
        usage = ""
        if short:
            usage = (f"临时归档已计量 {short['measured']} 批，缺计数 {short['unmeasured']} 批\n"
                     f"输入 {short['tokens_in']:,}（含缓存 {short['cached']:,}），输出 {short['tokens_out']:,}\n"
                     f"同批少发 {short['group_savings']} 次，重复并入 {short['aliases']} 条\n\n")
        messagebox.showinfo("剪报夹 · 升级以来",
            usage +
            f"新收件 {data['routed']} 条    暂存 {states.get('held',0)} 条\n"
            f"固定对话入队 {data['confirmed_messages']} 次，合批少发 {data['batched_savings']} 次\n"
            f"固定对话重复并入 {data['joined_with_receipt']} 条\n"
            f"核对版本后直接复用 {data['checked_reuses']} 条\n\n"
            f"投递不确定 {data['uncertain_groups']} 组\n"
            f"超过一天未匹配落盘证据 {data['pending_over_24h']} 条\n\n"
            f"处理失败 {states.get('failed',0)} 条，部分读取 {states.get('partial',0)} 条\n"
            "计数不等于套餐扣费。请在近期归档与状态核对结果。")

    def held(self):
        # Desktop owner can recover held items even after revoking an old phone.
        db = address()[2]
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            rows = conn.execute("SELECT id,created,substr(text,1,60) FROM jobs "
                                "WHERE state='held' ORDER BY created").fetchall()
        finally:
            conn.close()
        if not rows:
            messagebox.showinfo("暂存箱", "还没有暂存材料。用配对后的手机网页选择「仅暂存」即可。")
            return
        win = tk.Toplevel(self.root)
        win.title("本机暂存箱 · 包含过往配对")
        box = tk.Listbox(win, width=78, height=12)
        box.pack(fill="both", expand=True, padx=12, pady=12)
        for item, stamp, preview in rows:
            box.insert("end", time.strftime("%m/%d %H:%M",time.localtime(stamp)) +
                       "   " + item[:8] + "   " + " ".join(preview.split()))
        def send():
            if not box.curselection():
                return
            item, _, preview = rows[box.curselection()[0]]
            if not messagebox.askokcancel("提交归档", "按领取时的模式发送所选暂存材料？\n"+preview,
                                          parent=win, default="cancel"):
                return
            from economy import release_local
            state = release_local(db, item)
            win.destroy()
            messagebox.showinfo("暂存箱", "已交给电脑接收器，请查看近期归档与状态。" if state else "此项已处理。")
        if self.hold:
            tk.Label(win, text="仅在电脑上保存。需要提交时，请先在主面板启用 Codex。", font=(F, 10)).pack(pady=10)
        else:
            button(win, "将选中项提交归档", send, True).pack(pady=10)

    def history(self):
        if self.results and self.results.win.winfo_exists():
            self.results.win.lift()
            self.results.refresh()
        else:
            self.results = RecentNotes(self)


class RecentNotes:
    def __init__(self, panel):
        self.panel = panel
        self.rows = {}
        win = self.win = tk.Toplevel(panel.root, bg=WHITE, padx=16, pady=14)
        win.title("剪报夹 · 近期归档与状态")
        win.transient(panel.root)
        top = tk.Frame(win, bg=WHITE)
        top.pack(fill="x", pady=(0, 12))
        self.offset = 0
        self.query = ""
        self.position = label(top, "收件记录", 12, GREEN, True)
        self.position.pack(side="left")
        button(top, "刷新", self.refresh).pack(side="right")
        self.next_page = button(top, "下一页", lambda: self.page(40))
        self.next_page.pack(side="right", padx=5)
        self.prev_page = button(top, "上一页", lambda: self.page(-40))
        self.prev_page.pack(side="right")
        search = tk.Frame(win, bg=WHITE)
        search.pack(fill="x", pady=(0,10))
        label(search, "收件编号、批次或笔记名", 10, MUTED).pack(side="left")
        self.search = ttk.Entry(search)
        self.search.pack(side="left",expand=True,fill="x",padx=10)
        self.search.bind("<Return>",lambda event:self.page(0))
        button(search, "搜索", lambda: self.page(0), True).pack(side="left")
        button(search, "全部", self.clear_search).pack(side="left",padx=(5,0))
        box = tk.Frame(win, bg=WHITE)
        box.pack(fill="both", expand=True)
        columns = (("收件时间", 102), ("编号", 82), ("批次", 82), ("处理模式", 96),
                   ("状态", 145), ("笔记", 280))
        table = self.table = ttk.Treeview(box, columns=[k for k, _ in columns],
                                        show="headings", selectmode="browse", height=12)
        for name, width in columns:
            table.heading(name, text=name, anchor="w")
            table.column(name, width=width, stretch=name == "笔记")
        scroll = ttk.Scrollbar(box, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        self.detail = label(win, "", 10, MUTED, wraplength=770)
        self.detail.pack(fill="x", pady=12)
        self.open_button = button(win, "打开本地笔记", self.open_note, True)
        self.open_button.pack(side="left", padx=(0, 10))
        self.retry_button = button(win, "核对后重试", self.retry)
        self.retry_button.pack(side="left")
        label(win, "入队不代表已归档。部分读取的笔记请核对阅读范围。", 9, MUTED).pack(side="right")
        table.bind("<<TreeviewSelect>>", self.show_selection)
        table.bind("<Return>", self.open_note)
        table.bind("<Double-1>", lambda e: self.open_note() if table.identify_row(e.y) else None)
        self.refresh()

    def selection(self):
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None

    def clear_search(self):
        self.search.delete(0,"end")
        self.page(0)

    def page(self, delta):
        self.offset = max(0,self.offset+delta) if delta else 0
        self.refresh()

    def refresh(self):
        previous = self.selection()
        self.panel.refresh_mode()
        try:
            self.db = local_db()
            term=self.search.get().strip()
            if term!=self.query:
                self.query=term
                self.offset=0
            rows=short_store.recent(self.db,limit=41,query=self.query,offset=self.offset,
                                    vault=VAULT,xhs_chrome=load_config(CONFIG)["xhs_chrome"])
            self.empty = "没有找到匹配的记录。" if self.query else "尚无收件。"
        except (OSError, ValueError, KeyError, sqlite3.Error):
            rows = []
            self.empty = "无法读取本机记录，请稍后刷新。"
        self.next_page.config(state="normal" if len(rows)>40 else "disabled")
        self.prev_page.config(state="normal" if self.offset else "disabled")
        rows=rows[:40]
        self.position.config(text=f"收件记录   ·   第 {self.offset//40+1} 页")
        self.table.delete(*self.table.get_children())
        self.rows = {}
        current = None
        for row in rows:
            values = history_values(row)
            key = self.table.insert("", "end", values=values[:-1] + (Path(values[-1]).name,))
            self.rows[key] = row
            if previous and row["id"] == previous["id"]:
                current = key
        if rows:
            current = current or next(iter(self.rows))
            self.table.selection_set(current)
            self.table.see(current)
        self.show_selection()

    def show_selection(self, event=None):
        row = self.selection()
        note = note_file(row) if row else None
        retry = row and can_retry(row) and not getattr(getattr(self, "panel", None), "hold", False)
        self.open_button.config(state="normal" if note else "disabled")
        self.retry_button.config(state="normal" if retry else "disabled")
        if not row:
            detail = self.empty if not self.rows else "请选择一条收件。"
        elif row["state"] == "archive_unverified":
            detail = "暂时无法核实原笔记或索引，请按编号检查知识库，避免重复投递。"
            if note:
                detail += "  知识库 / " + note.relative_to(VAULT).as_posix()
        elif note:
            detail = "知识库 / " + note.relative_to(VAULT).as_posix()
        elif row.get("legacy_receipt"):
            detail = "旧版只记录了投递。请用编号前 8 位搜索知识库核对，不会自动重发。"
        elif retry:
            detail = "请先按编号核对知识库及投递记录。只有确认缺少笔记时才重试。"
        elif row["state"] in {"unknown", "failed"}:
            detail = ("请在固定原对话按编号核对投递结果。" if row["mode"] == "original"
                      else "请核对同批的原单及知识库记录。")
        else:
            detail = "暂无可打开的本地笔记。请稍后刷新。" if not row.get("path") else "笔记已移动或路径不可用。"
        self.detail.config(text=detail)

    def open_note(self, event=None):
        row = self.selection()
        path = note_file(row) if row else None
        if not path:
            self.show_selection()
            return
        try:
            os.startfile(path)
        except OSError:
            messagebox.showwarning("无法打开笔记", "请检查笔记位置和 Markdown 默认打开方式。", parent=self.win)

    def retry(self):
        row = self.selection()
        if not row or not can_retry(row) or getattr(getattr(self, "panel", None), "hold", False):
            return
        if not messagebox.askokcancel("确认重新投递",
                f"编号 {short_id(row['id'])} 可能已处理或写入知识库。\n"
                "请先按编号查找归档，重试可能重复处理并消耗额度。\n\n"
                "已核对仍缺少结果，保留原编号并按下一次领取时的模式重试？",
                parent=self.win, default="cancel"):
            return
        try:
            changed = short_store.retry(self.db, row["id"])
        except (OSError, ValueError, sqlite3.Error):
            messagebox.showwarning("重试结果未确认", "请刷新核对后再操作。", parent=self.win)
            return
        self.refresh()
        messagebox.showinfo("剪报夹", "已重新排队，等待领取。" if changed else "当前记录无法重试，未重新排队。",
                            parent=self.win)


class Desktop:
    """Choose a fresh setup, an owned receiver, or an existing externally managed panel."""
    def __init__(self, root, directory):
        global ROOT, VAULT, CONFIG
        ROOT = Path(directory).resolve()
        VAULT, CONFIG = ROOT / "知识库", ROOT / ".private" / "config.json"
        self.root = root
        self.wizard = self.receiver = self.panel = None
        self.root.protocol("WM_DELETE_WINDOW", self.exit)
        self.home()

    def dispose(self):
        if self.panel:
            self.panel.active = False
            self.root.after_cancel(self.panel.timer)
            self.panel = None
        if self.wizard:
            self.wizard.close()
            self.wizard = None
        if self.receiver:
            self.receiver.close()
            self.receiver = None
        for item in self.root.winfo_children():
            item.destroy()
        self.root.minsize(1, 1)
        self.root.geometry("")

    def safe_to_stop(self):
        if self.panel and "files" in self.panel.pending:
            messagebox.showinfo("剪报夹", "请等文件提交结束后再关闭。")
            return False
        if self.receiver and not self.receiver.can_stop():
            messagebox.showinfo("剪报夹", "正在向 Codex 提交或处理材料。请稍后再试，避免中断任务。")
            return False
        return True

    def exit(self):
        if self.safe_to_stop():
            self.dispose()
            self.root.destroy()

    def home(self, issue=""):
        self.dispose()
        state = launch_state(ROOT)
        if state == "new":
            self.wizard = Wizard(self.root, ROOT, self.start)
            return
        if state == "legacy":
            self.panel = Panel(self.root)
            return
        root = self.root
        root.configure(bg=BG, padx=26, pady=22)
        root.resizable(False, False)
        root.title("剪报夹   /   手机与电脑")
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", pady=(0, 16))
        brand(header)
        card = tk.Frame(root, bg=WHITE, padx=24, pady=22)
        card.pack(fill="x")
        if state == "incomplete":
            label(card, "已保留原有文件", 15, INK, True).pack(fill="x")
            label(card, "发现未完成的配置或已有知识库。为避免覆盖，请恢复完整的原目录，或将下载包解压到新的空文件夹。",
                  10, MUTED, wraplength=450).pack(fill="x", pady=12)
            button(card, "重新检查", self.home, True).pack(side="right")
            return
        cfg = load_config(CONFIG)
        local = cfg.get("delivery") == "hold"
        label(card, "继续接收手机内容", 16, INK, True).pack(fill="x")
        address = f"{cfg['host']}   /   {cfg['port']}"
        label(card, ("仅暂存到电脑" if local else "已启用 Codex") + "     ·     " + address,
              10, GREEN, True).pack(fill="x", pady=(9, 4))
        text = "仅在可信专用网络开启。关闭窗口即停止接收。"
        if not local:
            text += "开始后将继续处理待投递材料，可能消耗额度。"
        if cfg["host"].startswith("127."):
            text += "当前仅本机可用。要连接手机，请点「网络设置」。"
        label(card, text, 10, MUTED, wraplength=455).pack(fill="x", pady=(5, 14))
        if issue:
            label(card, issue, 10, "#9b481e", True, wraplength=455).pack(fill="x", pady=(0, 12))
        button(card, "网络设置", lambda: self.edit("network")).pack(side="left")
        if not local:
            button(card, "归档设置", lambda: self.edit("archive")).pack(side="left", padx=(8, 0))
        button(card, "开始接收", self.start, True).pack(side="right", padx=(14, 0))

    def start(self, _config=None):
        self.dispose()
        if launch_state(ROOT) != "panel":
            return self.home()
        try:
            self.receiver = Receiver(CONFIG).__enter__()
            self.panel = Panel(self.root, self)
        except (OSError, sqlite3.Error, KeyError, ValueError, RuntimeError):
            self.home("未能启动。请检查本目录是否已打开、地址是否变化或端口是否被占用。配置已保留。")

    def edit(self, kind):
        if not self.safe_to_stop():
            return
        resume = self.start if self.receiver else self.home
        if kind == "network" and self.receiver:
            if not messagebox.askokcancel("更改接收地址", "设置期间会暂停接收。更改地址或端口后，"
                    "需要重新扫码，并更新已有的快捷指令。原收件记录保留。", default="cancel"):
                return
        self.dispose()
        try:
            self.wizard = Wizard(self.root, ROOT, self.start, edit=kind, cancel=resume)
        except (OSError, ValueError, KeyError, sqlite3.Error):
            self.home("配置暂不可编辑。请检查已有配置和本机目录，原设置继续保留。")


def self_check(root, directory):
    """Offline packaging smoke check. No personal settings, listener or subprocess."""
    import tempfile
    import short_session
    import short_notes
    import register_notes
    from onboarding import Destination
    if not (directory / "ARCHIVE_RULES.md").is_file():
        return False
    if not all(MobileAccess.asset(route)[0] for route in ("/mobile", "/mobile.js", "/mobile.css")):
        return False
    code = draw_code(root, "local preview")
    code.destroy()
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder).resolve(strict=True)
        setup = Wizard(root, directory, lambda _: None)
        try:
            setup.destination()
            return (Destination().settings("127.0.0.1", 8765)["delivery"] == "hold"
                    and launch_state(directory) == "new")
        finally:
            setup.close()


def loopback_check(root):
    """Exercise a full temporary pairing and a held clip inside the distributed runtime."""
    import tempfile
    from onboarding import Trial, choose_port

    port = choose_port("127.0.0.1")

    def request(path, authorization, body=b"", **extra):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        try:
            headers = {"Authorization": authorization, **extra}
            conn.request("GET" if body is None else "POST", "/mobile/" + path, body, headers)
            reply = conn.getresponse()
            if reply.status not in (200, 202):
                raise ValueError("Test receiver unavailable")
            return json.loads(reply.read())
        finally:
            conn.close()

    with tempfile.TemporaryDirectory() as folder:
        # TEMP can be an 8.3 alias. Use the same canonical root as the real app
        # before installing the probe, keeping all link checks in launch_state.
        directory = Path(folder).resolve(strict=True)
        with Trial("127.0.0.1", port) as trial:
            link = trial.issue()
            draw_code(root, link).destroy()
            auth = "Bearer " + request("pair", "Pair " + trial.code)["token"]
            result = request("trial", auth)["receipt"]
            if not trial.receipt or result != trial.receipt:
                return False
            config = trial.finish(directory)
        with Receiver(config):
            if request("check", auth, None).get("setup") != "hold":
                return False
            held = request("inbox/hold", auth, b'{"text":"local self check"}',
                           **{"X-Archive-Mode": "hold", "Content-Type": "application/json"})
        with Receiver(config):
            items = request("held", auth, None)["items"]
            return (held["state"] == "held" and len(items) == 1 and items[0]["id"] == held["id"]
                    and launch_state(directory) == "panel")


if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    if sys.argv[1:] in (["--check"], ["--check-loopback"]):
        try:
            ok = self_check(root, ROOT) and (sys.argv[1] == "--check" or loopback_check(root))
        except Exception:
            ok = False
        root.destroy()
        raise SystemExit(0 if ok else 1)
    root.report_callback_exception = lambda *_: messagebox.showerror(
        "剪报夹", "操作未完成。请检查解压目录、网络状态和接收设置。")
    desktop = Desktop(root, ROOT)
    root.deiconify()
    try:
        root.mainloop()
    finally:
        if desktop.receiver:
            desktop.receiver.close()
        if desktop.wizard:
            desktop.wizard.stop_trial()
