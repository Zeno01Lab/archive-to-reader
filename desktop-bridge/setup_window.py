"""First-run desktop assistant. No changes until the user chooses Save."""
import ipaddress
from pathlib import Path
import os
import sqlite3
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from mobile_access import TTL
import onboarding as setup
from server import load_config

FONT = "Microsoft YaHei UI"
PAPER, WHITE, INK, GREEN = "#f3f7f3", "#ffffff", "#15372f", "#105c49"
MUTED, EDGE, WASH, ALERT = "#516b62", "#d1e1da", "#e1f1e8", "#9b481e"


def label(parent, text, size=10, color=INK, bold=False, **options):
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    anchor="w", justify="left", fg=color, bg=parent["bg"], bd=0, **options)


def button(parent, text, action, primary=False, quiet=False):
    item = tk.Button(parent, text=text, command=action, font=(FONT, 10, "bold"),
                     bg=GREEN if primary else (parent["bg"] if quiet else WASH),
                     fg=WHITE if primary else GREEN, activebackground="#26735e", activeforeground=WHITE,
                     padx=13, pady=8, relief="flat", bd=0, cursor="hand2", highlightthickness=1,
                     highlightbackground=parent["bg"], highlightcolor=GREEN)
    item.bind("<Return>", lambda event: item.invoke())
    return item


def check(parent, text, value):
    return tk.Checkbutton(parent, text=text, variable=value, bg=parent["bg"], activebackground=parent["bg"],
                          fg=INK, font=(FONT, 10), anchor="w", cursor="hand2", padx=0, bd=0)


def draw_code(parent, url, *, limit=None):
    import qrcode
    qr = qrcode.QRCode(border=4)
    qr.add_data(url)
    qr.make(fit=True)
    cells = qr.get_matrix()
    scale = max(4, min(8, (limit or parent.winfo_screenheight() // 3) // len(cells)))
    side = len(cells) * scale
    canvas = tk.Canvas(parent, width=side, height=side, bg=WHITE, highlightthickness=0)
    for y, row in enumerate(cells):
        for x, bit in enumerate(row):
            if bit:
                canvas.create_rectangle(x*scale, y*scale, (x+1)*scale, (y+1)*scale, outline="", fill="#0d211c")
    canvas.pack(pady=4)
    return canvas


def brand(parent):
    mark = tk.Canvas(parent, width=36, height=36, bg=parent["bg"], highlightthickness=0)
    mark.pack(side="left")
    mark.create_polygon(2, 4, 14, 4, 19, 9, 33, 9, 33, 31, 2, 31, fill=GREEN)
    mark.create_rectangle(9, 12, 27, 24, outline="", fill="#e3f6cc")
    mark.create_polygon(2, 17, 35, 17, 31, 31, 2, 31, fill="#258266")
    mark.create_line(13, 22, 24, 22, width=2, fill=WHITE)
    label(parent, "剪报夹", 15, GREEN, True).pack(side="left", padx=8)


class Wizard:
    def __init__(self, root, directory, complete, *, edit=None, cancel=None):
        self.root, self.directory, self.complete = root, Path(directory), complete
        self.config = self.directory / ".private" / "config.json"
        self.edit, self.cancel = edit, cancel
        self.trial = self.timer = self.frame = None
        self.port = tk.StringVar(root, "8765")
        self.host = tk.StringVar(root)
        self.trusted = tk.BooleanVar(root, False)
        self.mode = tk.StringVar(root, "short" if edit == "destination" else "hold")
        self.chrome = tk.BooleanVar(root, False)
        self.thread = tk.StringVar(root)
        self.exe = tk.StringVar(root)
        self.preference = tk.StringVar(root)
        self.msg = tk.StringVar(root)
        self.width = max(580, min(root.winfo_screenwidth() - 110, int(525 * root.winfo_fpixels("1p"))))
        root.title("剪报夹   /   " + ("接收设置" if edit else "首次设置"))
        root.configure(bg=PAPER, padx=0, pady=0)
        root.resizable(True, True)
        root.geometry("")
        if edit:
            cfg = load_config(self.config)
            self.host.set(cfg["host"])
            self.port.set(cfg["port"])
        self.previous = None
        if edit == "archive":
            self.previous = setup.read_destination(self.config)
            self.mode.set(self.previous.mode)
            self.chrome.set(self.previous.chrome)
            self.thread.set(self.previous.thread)
            self.exe.set(self.previous.executable)
            self.preference.set(self.previous.preferences)
        if edit in ("destination", "archive"):
            self.destination()
        else:
            self.network()

    def stop_trial(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.trial:
            self.trial.close()
            self.trial = None

    def close(self):
        self.stop_trial()
        if self.frame is not None:
            self.frame.destroy()
            self.frame = None
        # A timer or a pending background check may outlive the widgets. Release Tcl
        # state now, on Tk's thread, before any worker can collect a callback cycle.
        for key in ("host", "port", "trusted", "mode", "chrome", "thread", "exe", "preference", "msg"):
            setattr(self, key, None)

    def _page(self, step, title, subtitle):
        if self.frame:
            self.frame.destroy()
        self.msg.set("")
        root = self.root
        self.frame = wrap = tk.Frame(root, bg=PAPER, padx=24, pady=18)
        wrap.pack(fill="both", expand=True)
        top = tk.Frame(wrap, bg=PAPER)
        top.pack(fill="x", pady=(0, 14))
        brand(top)
        if self.edit:
            label(top, "接收设置", 10, MUTED, True).pack(side="right")
        else:
            steps = tk.Frame(top, bg=PAPER)
            steps.pack(side="right")
            for i, item in enumerate(("连接", "试收", "保存"), 1):
                if i > 1:
                    tk.Frame(steps, width=19, height=1, bg=EDGE).pack(side="left", padx=9)
                label(steps, f"0{i}  {item}", 10, GREEN if i <= step else MUTED, i == step).pack(side="left")
        foot = self.foot = tk.Frame(wrap, bg=PAPER)
        foot.pack(side="bottom", fill="x", pady=(4, 0))
        self.message = label(wrap, "", 9, ALERT, True, textvariable=self.msg, wraplength=self.width)
        self.message.pack(
            side="bottom", fill="x", pady=(6, 0))
        self.scroll = scroll = tk.Canvas(wrap, width=self.width, height=340, bd=0,
                                         highlightthickness=1, highlightbackground=EDGE, bg=WHITE)
        self.rail = ttk.Scrollbar(wrap, orient="vertical", command=scroll.yview)
        scroll.configure(yscrollcommand=self.rail.set)
        scroll.pack(side="left", fill="both", expand=True)
        body = self.body = tk.Frame(scroll, bg=WHITE, padx=25, pady=22)
        window = scroll.create_window(0, 0, anchor="nw", window=body, width=self.width)
        scroll.bind("<Configure>", lambda e: scroll.itemconfigure(window, width=max(e.width-2, self.width-8)))
        body.bind("<Configure>", lambda e: scroll.configure(scrollregion=scroll.bbox("all")))
        def wheel(event):
            if scroll.winfo_exists() and self.rail.winfo_manager():
                scroll.yview_scroll(-int(event.delta / 120), "units")
        self.wheel = root.bind("<MouseWheel>", wheel, add="+")
        wrap.bind("<Destroy>", lambda e: root.unbind("<MouseWheel>", self.wheel))
        label(body, title, 18, INK, True).pack(fill="x")
        label(body, subtitle, 10, MUTED, wraplength=self.width-60).pack(fill="x", pady=(6, 16))
        return body

    def _fit(self):
        self.root.update_idletasks()
        desired = self.body.winfo_reqheight()
        room = max(265, self.root.winfo_screenheight() - self.root.winfo_reqheight()
                   + self.scroll.winfo_reqheight() - 114)
        if room < desired:
            self.rail.pack(side="right", fill="y")
        else:
            self.rail.pack_forget()
        self.scroll.configure(height=min(desired, room))
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_reqwidth(), self.root.winfo_reqheight())

    def action(self, text, callback, primary=False):
        button(self.foot, text, callback, primary, quiet=not primary).pack(side="right" if primary else "left")

    def error(self, error):
        self.message.config(fg=ALERT)
        if isinstance(error, FileExistsError):
            text = "检测到已有文件，未覆盖。请保留原目录，使用全新解压的副本。"
        elif isinstance(error, PermissionError):
            text = "无法写入或端口不可用。请使用可写的独立文件夹，检查接收器是否已打开。"
        elif isinstance(error, FileNotFoundError):
            text = "找不到文件，请重新选择本机的 codex.exe 或检查解压是否完整。"
        elif isinstance(error, ValueError) and not str(error).isascii():
            text = str(error)
        else:
            text = "无法完成。请检查目录可写、网络和端口可用，并关闭重复运行的副本。"
        self.msg.set(text)
        self._fit()

    def network(self):
        self.stop_trial()
        network_only = self.edit == "network"
        body = self._page(1, "选择电脑的网络地址" if network_only else "先把手机和电脑连起来",
                          "地址变化后需重新扫码。旧网页和快捷指令将失效，已收内容保留。" if network_only
                          else "用手机相机扫码，试收一条信号。此时不需要安装或登录 Codex。")
        row = tk.Frame(body, bg=WHITE)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        label(row, "电脑的 IPv4 地址", 10, INK, True).grid(row=0, column=0, sticky="w")
        label(row, "端口", 10, INK, True).grid(row=0, column=2, sticky="w")
        self.address = ttk.Combobox(row, textvariable=self.host, width=17, font=(FONT, 11))
        self.address.grid(row=1, column=0, sticky="ew", ipady=4)
        self.address.bind("<<ComboboxSelected>>", lambda event: self.auto_port())
        button(row, "刷新", self.refresh).grid(row=1, column=1, padx=(7, 16))
        ttk.Entry(row, textvariable=self.port, font=(FONT, 11), width=7).grid(row=1, column=2, ipady=4)
        button(row, "自动选端口", self.auto_port).grid(row=1, column=3, padx=(7, 0))
        self.hint = label(body, "", 9, MUTED, wraplength=self.width-60)
        self.hint.pack(fill="x", pady=(8, 17))
        note = tk.Frame(body, bg="#edf6f0", padx=15, pady=12)
        note.pack(fill="x")
        label(note, "仅在可信的专用 Wi-Fi 使用", 10, GREEN, True).pack(fill="x")
        label(note, "手机和电脑需连同一网络。链接和授权值通过明文 HTTP 传输。请勿使用公共网络或开放公网端口。",
              10, MUTED, wraplength=self.width-96).pack(fill="x", pady=(5, 0))
        check(body, "我确认两台设备在同一个可信网络上", self.trusted).pack(fill="x", pady=(15, 0))
        if network_only:
            self.action("取消", self.cancel)
            self.action("保存网络并接收", self.save_network, True)
        else:
            self.action("先在电脑上使用", self.local_only)
            self.action("生成配对码", self.start, True)
        self.refresh()
        self._fit()

    def refresh(self):
        available = setup.interfaces()
        self.address.configure(values=available)
        if not self.host.get() or (not self.edit and self.host.get() not in available):
            self.host.set(available[0] if available else "")
        if not self.edit and self.host.get():
            self.auto_port()
        hint = "已找到本机私网地址。如有多个，请选择与手机同一 Wi-Fi 的网卡。"
        if not available:
            hint = "没有发现私网地址。请连接 Wi-Fi 后刷新，或填入电脑网络设置中的 IPv4。"
        self.hint.config(text=hint)
        self.msg.set("")

    def auto_port(self):
        try:
            self.port.set(setup.choose_port(self.host.get().strip()))
            self.msg.set("")
        except (ValueError, OSError):
            self.msg.set("请选择本机已连接的私网地址。")

    def local_only(self):
        self.host.set("127.0.0.1")
        self.trusted.set(False)
        self.auto_port()
        if not self.msg.get():
            self.destination()

    def start(self):
        try:
            host, port = setup.check_network(self.host.get(), self.port.get(), self.trusted.get())
            if ipaddress.IPv4Address(host).is_loopback:
                raise ValueError("手机无法连接本机回环地址。请选 Wi-Fi 网卡，或先在电脑上使用。")
            import qrcode  # noqa: F401
            self.trial = setup.Trial(host, port).__enter__()
            self.scan()
        except ImportError:
            self.msg.set("未找到二维码组件。请用便携版，或按说明安装 requirements.txt 后重开。")
        except (OSError, ValueError, sqlite3.Error) as error:
            self.stop_trial()
            self.error(error)

    def save_network(self):
        try:
            host, port = setup.check_network(self.host.get(), self.port.get(), self.trusted.get())
            setup.change_network(self.config, host, port)
        except (OSError, ValueError, sqlite3.Error) as error:
            return self.error(error)
        self.close()
        self.complete(self.config)

    def scan(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.trial is None:
            return self.start()
        url = self.trial.issue()
        start = time.monotonic()
        body = self._page(2, "用手机相机扫码", "二维码仅有效 5 分钟，可用一次。请不要截图或转发。")
        content = tk.Frame(body, bg=WHITE)
        content.pack(fill="x")
        code = tk.Frame(content, bg=WHITE, highlightbackground=EDGE, highlightthickness=1)
        code.pack(side="left")
        draw_code(code, url, limit=int(self.width * .43))
        info = tk.Frame(content, bg=WHITE)
        info.pack(side="left", padx=(24, 0), fill="both", expand=True)
        self.live = label(info, "", 11, GREEN, True)
        self.live.pack(fill="x", pady=(5, 10))
        for i, line in enumerate(("在 Safari 或 Chrome 中打开。", "在手机上点「发送测试信号」。", "核对两端显示的六位回执。"), 1):
            label(info, f"{i}.  {line}", 10, INK, wraplength=self.width*.44).pack(fill="x", pady=4)
        self.receipt = label(info, "", 23, GREEN, True)
        self.receipt.pack(fill="x", pady=4)
        label(body, "打不开？检查是否选了正确的网卡、两端能否互访，以及防火墙是否允许专用网络连接。",
              9, MUTED, wraplength=self.width-60).pack(fill="x", pady=(15, 0))
        self.action("返回", self.network)
        self.action("换一个码", self.scan)
        self.forward = button(self.foot, "回执一致，继续", self.destination, True)
        self.forward.config(state="disabled", bg=EDGE, disabledforeground=MUTED)
        self.forward.pack(side="right")
        self._fit()

        def monitor():
            self.timer = None
            left = max(0, TTL - int(time.monotonic() - start))
            try:
                paired = self.trial.paired
                if not paired and self.trial.slot.state(self.trial.code) != "waiting":
                    left = 0
                    paired = self.trial.paired
                if paired or not left:
                    if code.winfo_children() and isinstance(code.winfo_children()[0], tk.Canvas):
                        old = code.winfo_children()[0]
                        code.configure(width=old.winfo_reqwidth()+2, height=old.winfo_reqheight()+10, bg=WASH)
                        code.pack_propagate(False)
                        old.destroy()
                        label(code, "手机已连接" if paired else "配对码已过期", 13, GREEN, True).place(
                            relx=.5, rely=.5, anchor="center")
                if paired:
                    self.live.config(text="等待测试信号")
                    if self.trial.receipt:
                        self.live.config(text="已收到测试信号")
                        self.receipt.config(text=self.trial.receipt)
                        self.forward.config(state="normal", bg=GREEN)
                        self.message.config(fg=GREEN)
                        self.msg.set("仅验证了收发。测试没有进入归档队列。")
                        return
                elif left:
                    self.live.config(text=f"等待扫码    {left // 60}:{left % 60:02d}")
                else:
                    self.live.config(text="请点「换一个码」")
                    self.stop_trial()
                    return
            except (OSError, sqlite3.Error) as error:
                return self.error(error)
            self.timer = self.root.after(450, monitor)
        monitor()

    def destination(self):
        if self.trial and not self.trial.receipt:
            return
        title = {"destination": "启用 Codex 归档", "archive": "更改归档设置"}.get(
            self.edit, "收到资料后，怎么处理？")
        if self.trial:
            note = "试收成功，保存后不用再扫码。测试回执不会写入知识库。"
        elif self.edit:
            note = "已有的暂存内容会保留，只有你手动提交才会发送。"
        else:
            note = "仅本机模式。以后可以在面板点「网络设置」连接手机。"
        body = self._page(3, title, note)
        choices = tk.Frame(body, bg=WHITE)
        choices.pack(fill="x")
        for value, name in (("hold", "仅暂存到电脑"), ("short", "按批短对话"), ("original", "固定对话")):
            if self.edit == "destination" and value == "hold":
                continue
            tk.Radiobutton(choices, text=name, variable=self.mode, value=value, command=self.fields,
                           font=(FONT, 11, "bold"), fg=GREEN, bg=WHITE, activebackground=WASH,
                           anchor="w", cursor="hand2", padx=0, bd=0).pack(side="left", padx=(0, 22))
        self.options = tk.Frame(body, bg=WHITE)
        self.options.pack(fill="x", pady=(14, 0))
        self.action("取消" if self.edit else "返回", self.back)
        self.action("启用并开始接收" if self.edit == "destination" else "保存并开始接收", self.save, True)
        self.fields()

    def back(self):
        if self.edit:
            self.cancel()
        elif self.trial:
            self.scan()
        else:
            self.network()

    def fields(self):
        mode = self.mode.get()
        box = self.options
        for child in box.winfo_children():
            child.destroy()
        tip = tk.Frame(box, bg="#edf6f0", padx=15, pady=12)
        tip.pack(fill="x")
        details = {
            "hold": ("只在本机保存", "从电脑「暂存箱」查看。以后可以再接入 Codex，已暂存的材料不会自动发送。"),
            "short": ("生成本地 Markdown 笔记", "每批创建临时对话。请到「近期归档与状态」查结果，临时对话不会出现在聊天列表里。"),
            "original": ("继续已有对话", "送入你指定的 Codex 对话。请选能访问当前目录的对话，确保本机 CLI 支持 queue。")
        }
        heading, hint = details[mode]
        label(tip, heading, 10, GREEN, True).pack(fill="x")
        label(tip, hint, 10, MUTED, wraplength=self.width-96).pack(fill="x", pady=(4, 0))
        if mode != "hold":
            if not self.exe.get():
                self.exe.set(self.find_codex())
            label(box, "本机 Codex 程序   ·   请先用自己的账号登录 CLI", 10, INK, True).pack(
                fill="x", pady=(12, 2))
            row = tk.Frame(box, bg=WHITE)
            row.pack(fill="x")
            button(row, "选择文件", self.pick).pack(side="right", padx=(7, 0))
            ttk.Entry(row, textvariable=self.exe, font=(FONT, 10)).pack(side="left", fill="x", expand=True, ipady=4)
            optional = "（选填，供 Chrome 核读或切换模式）" if mode == "short" else "（必填）"
            label(box, "已有对话 UUID 或 codex://threads/ 链接" + optional, 10, INK, True).pack(
                fill="x", pady=(9, 4))
            fixed = tk.Frame(box, bg=WHITE)
            fixed.pack(fill="x")
            button(fixed, "如何填写", self.id_help).pack(side="right", padx=(7, 0))
            ttk.Entry(fixed, textvariable=self.thread, font=(FONT, 10)).pack(side="left", fill="x", expand=True, ipady=4)
            check(box, "小红书链接交给固定对话，用我已登录的 Chrome 只读核对", self.chrome).pack(
                fill="x", pady=(9, 0))
            if mode == "short":
                label(box, "归档偏好（选填）   例如，先列结论，再列原文证据", 9, MUTED).pack(fill="x", pady=(7, 3))
                ttk.Entry(box, textvariable=self.preference, font=(FONT, 10)).pack(fill="x", ipady=3)
            label(box, "正式归档会把材料和适用偏好发给 Codex，可能消耗额度。不要填密码、Cookie 或密钥。",
                  9, ALERT, wraplength=self.width-58).pack(fill="x", pady=(10, 0))
        else:
            label(box, "不需要账号、密码、Cookie 或 API 密钥。", 10, MUTED).pack(fill="x", pady=(15, 0))
        label(box, "收件箱和知识库保存在当前安装目录。关闭窗口即停止接收。", 9, MUTED).pack(fill="x", pady=(9, 0))
        if self.previous and mode != "short" and self.previous.preferences:
            label(box, "切换后将清除原先填写的短对话偏好。", 9, ALERT).pack(fill="x")
        self.msg.set("")
        self._fit()

    def find_codex(self):
        # Never suggest a namesake in the extracted project or the current directory.
        choices = [entry for entry in os.get_exec_path() if entry and Path(entry).is_absolute()
                   and not entry.startswith(("\\", "//")) and Path(entry) != Path.cwd()
                   and not Path(entry).is_relative_to(self.directory.parent)]
        for entry in choices:
            candidate = Path(entry) / "codex.exe"
            if candidate.is_file():
                return str(candidate)
        return ""

    def id_help(self):
        messagebox.showinfo("如何填写固定对话", "选一个你自己的 Codex 对话，确保它能在这个安装目录中归档。\n\n"
                            "如果对话菜单提供复制链接或 ID 的选项，请粘贴完整的 codex://threads/ 链接，"
                            "或粘贴其中的对话编号。编号为 8-4-4-4-12 格式的十六进制字符。\n\n"
                            "无需提供聊天正文、登录链接或分享网页。向导只检查编号格式。"
                            "找不到编号时，选「按批短对话」并关闭 Chrome 核读即可留空。", parent=self.root)

    def pick(self):
        path = filedialog.askopenfilename(parent=self.root, title="选择本机的 codex.exe",
                                          filetypes=[("Codex", "codex.exe")])
        if path:
            self.exe.set(path)

    def save(self):
        mode = self.mode.get()
        target = setup.Destination() if mode == "hold" else setup.Destination(
            mode, self.exe.get(), self.thread.get(), self.chrome.get(),
            self.preference.get().strip() if mode == "short" else "")
        try:
            if self.edit == "archive":
                setup.edit_destination(self.config, target)
            elif self.edit:
                setup.enable_codex(self.config, target)
            elif self.trial:
                self.trial.finish(self.directory, target)
            else:
                host, port = setup.check_network(self.host.get(), self.port.get(), False)
                setup.install(self.directory, target.settings(host, port), preferences=target.preferences)
        except (OSError, ValueError, sqlite3.Error) as error:
            return self.error(error)
        self.close()
        self.complete(self.config)
