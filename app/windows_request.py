"""Standalone Windows client for the assistant's existing edition.json protocol."""
import sys
import tempfile
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from vps import developer_request as grants


INK, MUTED, PURPLE = "#24213d", "#67627b", "#6437c5"
BG, BORDER, GREEN, ERROR = "#f5f4fb", "#dfddeb", "#096850", "#a32d42"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=10, color=MUTED, bold=False):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"], justify="left",
                    font=(FONT, size, "bold" if bold else "normal"))


def row(parent, pady=(0, 0)):
    box = tk.Frame(parent, bg=parent["bg"])
    box.pack(fill="x", pady=pady)
    return box


class RequestWindow:
    def __init__(self, root, targets=None):
        self.root, self.targets = root, []
        self.current = None
        root.title("中育 AI · 开发版申请")
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TButton", font=(FONT, 10), foreground=PURPLE, background="white",
                        bordercolor=BORDER, lightcolor="white", darkcolor="white", padding=(9, 5))
        style.map("TButton", background=[("active", "#efeaff")],
                  foreground=[("disabled", "#928ea4")])
        style.configure("Main.TButton", background=PURPLE, foreground="white", bordercolor=PURPLE,
                        lightcolor=PURPLE, darkcolor=PURPLE, font=(FONT, 10, "bold"), padding=(16, 8))
        style.map("Main.TButton", background=[("disabled", "#e6e3ef"), ("active", "#5225af")],
                  foreground=[("disabled", MUTED), ("!disabled", "white")])
        style.configure("TCombobox", padding=6, bordercolor=BORDER)
        style.map("TCombobox", fieldbackground=[("readonly", "white")],
                  selectbackground=[("readonly", "white")], selectforeground=[("readonly", INK)])
        frame = tk.Frame(root, bg=BG, padx=22, pady=15)
        frame.pack(fill="both", expand=True)
        head = row(frame, (0, 12))
        label(head, "开发版申请", 18, INK, True).pack(side="left")
        self.badge = label(head, "中育 AI", 10, PURPLE, True)
        self.badge.pack(side="right")
        card = tk.Frame(frame, bg="white", padx=18, pady=15, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="x")
        label(card, "1   选择本机助手", 11, INK, True).pack(anchor="w")
        choose = row(card, (6, 3))
        ttk.Button(choose, text="选择目录", command=self.browse).pack(side="right")
        ttk.Button(choose, text="刷新", command=self.refresh).pack(side="right", padx=7)
        self.pick = ttk.Combobox(choose, state="readonly", width=32, font=(FONT, 10))
        self.pick.pack(side="left", fill="x", expand=True)
        self.pick.bind("<<ComboboxSelected>>", self.load)
        self.location = tk.StringVar()
        tk.Entry(card, textvariable=self.location, state="readonly", relief="flat", readonlybackground="white",
                 fg=MUTED, font=(FONT, 9)).pack(fill="x")
        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", pady=11)
        label(card, "2   将申请码发给分发者", 11, INK, True).pack(anchor="w")
        request = row(card, (6, 3))
        self.action = ttk.Button(request, text="生成申请码", command=self.generate_or_copy)
        self.action.pack(side="right", padx=(8, 0))
        self.code = tk.StringVar()
        tk.Entry(request, textvariable=self.code, state="readonly", font=("Consolas", 12),
                 readonlybackground="#f4f1fe", fg=PURPLE, width=39, relief="flat").pack(
                     side="left", fill="both", expand=True)
        label(card, "只需发送申请码。请保留本机申请，等待分发者回复。", 9).pack(anchor="w")
        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", pady=11)
        unlock = row(card, (0, 5))
        label(unlock, "3   导入解锁码", 11, INK, True).pack(side="left")
        self.file = ttk.Button(unlock, text="从文本文件读取", command=self.from_file)
        self.file.pack(side="right")
        self.paste = ttk.Button(unlock, text="粘贴", command=self.from_clipboard)
        self.paste.pack(side="right", padx=7)
        self.entry = tk.Text(card, width=66, height=3, wrap="char", font=("Consolas", 11),
                             padx=8, pady=7, bg="#f9f9fd", fg=INK, relief="flat",
                             highlightbackground=BORDER, highlightcolor=PURPLE, highlightthickness=1)
        self.entry.pack(fill="x")
        footer = row(card, (12, 0))
        self.submit = ttk.Button(footer, text="验证并导入", style="Main.TButton", command=self.activate)
        self.submit.pack(side="right")
        self.notice = label(footer, "", 10)
        self.notice.configure(anchor="w", wraplength=int(root.winfo_fpixels("1i") * 4), height=2)
        self.notice.pack(side="left", fill="x", expand=True)
        self.help = label(frame, "本机校验，无需密码或 API Key。联网账号以管理员设置为准。", 9)
        self.help.pack(anchor="w", pady=(9, 0))
        if targets is None:
            self.refresh()
        else:
            self.populate(targets)
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
        root.resizable(True, False)

    def error(self, exc):
        msg = str(exc) if isinstance(exc, ValueError) else "无法读写该目录，请检查文件权限或联系设备管理员。"
        self.notice.configure(text=msg, fg=ERROR)

    def populate(self, targets, previous=None):
        self.targets = targets
        self.pick.configure(values=[t.label for t in targets])
        self.pick.set("")
        if targets:
            self.pick.current(targets.index(previous) if previous in targets else 0)
        self.load()

    def refresh(self):
        targets, warning = grants.discover()
        if self.current and self.current not in targets and self.current.folder.is_dir():
            try:
                targets.extend(t for t in grants.manual_targets(self.current.folder) if t not in targets)
            except (OSError, ValueError):
                pass
        self.populate(targets, self.current)
        self.help.configure(text=warning or "本机校验，无需密码或 API Key。联网账号以管理员设置为准。")

    def browse(self):
        path = filedialog.askdirectory(title="选择助手数据目录", mustexist=True)
        if path:
            try:
                rows = grants.manual_targets(path)
                self.populate(self.targets + [t for t in rows if t not in self.targets], rows[0])
            except (OSError, ValueError) as exc:
                self.error(exc)

    def load(self, event=None):
        index = self.pick.current()
        self.current = self.targets[index] if index >= 0 else None
        self.location.set(str(self.current.folder) if self.current else "")
        self.code.set("")
        self.entry.configure(state="normal")
        self.entry.delete("1.0", "end")
        self.entry.configure(state="disabled")
        for button in (self.action, self.file, self.paste, self.submit):
            button.configure(state="disabled")
        self.badge.configure(text="中育 AI")
        if self.current is None:
            self.notice.configure(text="请选择助手数据目录。", fg=MUTED)
            return
        try:
            state = grants.status(self.current)
        except (ValueError, OSError) as exc:
            self.error(exc)
            return
        self.code.set(state.code)
        self.badge.configure(text="中育 AI   /   " + ("开发版" if state.enabled else "分发版"))
        self.notice.configure(text=state.hint, fg=GREEN if state.enabled else MUTED)
        self.action.configure(text="复制申请码" if state.code else "生成申请码",
                              state="disabled" if state.enabled and not state.code else "normal")
        if state.code and not state.signed and not state.enabled:
            self.entry.configure(state="normal")
            for button in (self.file, self.paste, self.submit):
                button.configure(state="normal")

    def generate_or_copy(self):
        try:
            if not self.code.get():
                grants.apply(self.current)
                self.load()
                return
            if grants.status(self.current).code != self.code.get():
                self.load()
                raise ValueError("本机申请码已变化，请重新复制。")
            self.root.clipboard_clear()
            self.root.clipboard_append(self.code.get())
            self.notice.configure(text="申请码已复制，请发给分发者。", fg=GREEN)
        except tk.TclError:
            self.error(ValueError("剪贴板不可用，请选中申请码手动复制。"))
        except (ValueError, OSError) as exc:
            self.error(exc)

    def fill(self, text):
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", "".join(text.split()))
        self.notice.configure(text="请核对上方账号，再点「验证并导入」。", fg=MUTED)

    def from_clipboard(self):
        try:
            self.fill(self.root.clipboard_get())
        except tk.TclError:
            self.error(ValueError("剪贴板中没有可用文本。"))

    def from_file(self):
        path = filedialog.askopenfilename(title="选择解锁码", filetypes=[("文本文件", "*.txt"), ("全部文件", "*.*")])
        if path:
            try:
                with open(path, encoding="utf-8-sig") as stream:
                    self.fill(stream.read(1024))
            except (OSError, ValueError):
                self.error(ValueError("请使用只包含解锁码的 UTF-8 文本文件。"))

    def activate(self):
        try:
            grants.apply(self.current, self.code.get(), self.entry.get("1.0", "end-1c"))
            self.load()
        except (ValueError, OSError) as exc:
            self.error(exc)


def main():
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    root.withdraw()
    if "--check" in sys.argv:
        with tempfile.TemporaryDirectory() as directory:
            target = grants.Target("测试", Path(directory))
            window = RequestWindow(root, [target])
            window.generate_or_copy()
            window.fill("0" * 128)
            window.activate()
            state = grants.status(target)
            ok = state.code.startswith("ZY1-") and not state.signed and not state.enabled
            root.destroy()
            return 0 if ok else 1
    window = RequestWindow(root)
    root.deiconify()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
