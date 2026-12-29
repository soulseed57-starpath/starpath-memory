"""Interactive Windows installer. All project writes go through the release packages."""
from pathlib import Path
import ctypes as ct
from ctypes import wintypes as wt
import tkinter as tk
from tkinter import filedialog, ttk
from threading import Thread, Event
from queue import SimpleQueue, Empty
import subprocess
import sys
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parent
PLUS = ROOT / "memory" / "plus"
PRODUCT = "星途·永续记忆插件"
HOSTS = ("Codex", "TRAE", "DSH")
ICON = PLUS / "codex/plugins/starpath-memory/assets/icon.png"


def package(host):
    return PLUS / ("TRAE" if host == "TRAE" else host.lower()) / "memory.pyz"


def project_path(value):
    path = Path(value.strip().strip('"')).expanduser().resolve()
    if not value.strip().strip('"') or not path.is_dir():
        raise ValueError("目录不存在，请选择已有的项目根目录。")
    return path


def check_packages(hosts):
    for host in hosts:
        path = package(host)
        if not path.is_file():
            raise ValueError(f"{host} 缺少安装包。请先运行根目录 build.cmd 或放入对应的 memory.pyz。")
        try:
            with ZipFile(path) as archive:
                if archive.read("client").decode() != host.lower() or "__main__.py" not in archive.namelist():
                    raise ValueError(f"{host} 安装包与客户端不匹配。")
        except (BadZipFile, KeyError, UnicodeError) as error:
            raise ValueError(f"{host} 安装包损坏，请重新构建。") from error


def install(target, hosts, report, stop):
    completed = []
    python = Path(sys.executable).with_name("python.exe")
    for host in hosts:
        if stop.is_set():
            return "已停止后续安装。已完成：" + ("、".join(completed) or "无")
        report(f"[{len(completed)+1}/{len(hosts)}] 正在为 {host} 安装{PRODUCT}…")
        args = [str(python), "-I", "-X", "utf8", str(package(host)), str(target)]
        if host == "TRAE":
            args.append("--takeover")
        result = subprocess.run(args, creationflags=subprocess.CREATE_NO_WINDOW,
                                capture_output=True, encoding="utf8", errors="replace")
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()[-350:]
            raise RuntimeError(f"为 {host} 安装{PRODUCT}失败，已完成：{'、'.join(completed) or '无'}。\n{detail}")
        completed.append(host)
    return PRODUCT + "已安装到：" + "、".join(completed) + "。请重新加载目标项目。"


BG = "#F3F6FB"
INK = "#17253D"
BLUE = "#2858DA"
USER = ct.windll.user32


class MonitorInfo(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


def center_window(handle, owner=None):
    """Center the outer frame, including the title bar, within the usable desktop."""
    frame, anchor = wt.RECT(), wt.RECT()
    if not USER.GetWindowRect(handle, ct.byref(frame)):
        return
    if owner:
        USER.GetWindowRect(owner, ct.byref(anchor))
    else:
        point = wt.POINT()
        USER.GetCursorPos(ct.byref(point))
        anchor = wt.RECT(point.x, point.y, point.x + 1, point.y + 1)
    USER.MonitorFromRect.restype = wt.HANDLE
    monitor = USER.MonitorFromRect(ct.byref(anchor), 2)
    info = MonitorInfo(ct.sizeof(MonitorInfo))
    if not USER.GetMonitorInfoW(wt.HANDLE(monitor), ct.byref(info)):
        return
    work = info.work
    if not owner:
        anchor = work
    width, height = frame.right - frame.left, frame.bottom - frame.top
    x = max(work.left, min(work.right - width, (anchor.left + anchor.right - width) // 2))
    y = max(work.top, min(work.bottom - height, (anchor.top + anchor.bottom - height) // 2))
    USER.SetWindowPos(handle, None, x, y, 0, 0, 0x0015)  # keep size, z-order and focus


def window_handle(root):
    USER.GetAncestor.restype = wt.HWND
    return wt.HWND(USER.GetAncestor(wt.HWND(root.winfo_id()), 2))


def align_picker(owner, finished):
    # The Windows modal dialog runs its own event loop and blocks Tk timers.
    USER.GetLastActivePopup.restype = wt.HWND
    name = ct.create_unicode_buffer(64)
    for _ in range(150):
        if finished.wait(.02):
            return
        popup = wt.HWND(USER.GetLastActivePopup(owner))
        if popup.value == owner.value or not USER.IsWindowVisible(popup):
            continue
        USER.GetClassNameW(popup, name, len(name))
        if name.value == "#32770":
            center_window(popup, owner)
            return


class PluginRow(tk.Canvas):
    def __init__(self, parent, app, host):
        self.app, self.host = app, host
        self.hover = self.disabled = False
        super().__init__(parent, bg=BG, highlightthickness=0, takefocus=True,
                         width=app.px(424), height=app.px(66), cursor="hand2")
        self.bind("<Configure>", self.paint)
        self.bind("<FocusIn>", self.paint)
        self.bind("<FocusOut>", self.paint)
        self.bind("<Enter>", lambda e: self.highlight(True))
        self.bind("<Leave>", lambda e: self.highlight(False))
        for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
            self.bind(event, lambda e: self.invoke())

    def highlight(self, value):
        self.hover = value
        self.paint()

    def invoke(self):
        if self.disabled:
            return
        if self.app.multi.get():
            choice = self.app.selection[self.host]
            choice.set(not choice.get())
            self.paint()
        else:
            self.app.choose([self.host])

    def paint(self, event=None):
        self.delete("all")
        px = self.app.px
        w = self.winfo_width()
        y = px(33)
        selected = self.app.multi.get() and self.app.selection[self.host].get()
        active = not self.disabled and (self.hover or self.focus_get() == self or selected)
        def box(x1, y1, x2, y2, r, fill, border):
            self.create_polygon(x1+r,y1,x2-r,y1,x2,y1,x2,y1+r,x2,y2-r,x2,y2,x2-r,y2,
                                x1+r,y2,x1,y2,x1,y2-r,x1,y1+r,x1,y1,
                                smooth=True, fill=fill, outline=border, width=px(1))
        box(1,1,w-1,2*y-1,px(12),"#EDF3FF" if active else "white", BLUE if active else "#DCE3EF")
        color = {"Codex": BLUE, "TRAE": "#087B68", "DSH": "#7042BA"}[self.host]
        box(px(16),px(14),px(54),px(52),px(10),color,color)
        glyph = {"Codex": ">_", "TRAE": "</>", "DSH": "{}"}[self.host]
        self.create_text(px(35),y,text=glyph,fill="white",font=("Consolas",-px(16),"bold"))
        label = "DeepSeek Harness (DSH)" if self.host == "DSH" else self.host
        self.create_text(px(69),y,text=label,anchor="w",fill="#8793A6" if self.disabled else INK,
                         font=("Segoe UI",-px(18),"bold"))
        x = w - px(28)
        if self.app.multi.get():
            box(x-px(9),y-px(9),x+px(9),y+px(9),px(4),BLUE if selected else "white",BLUE if selected else "#98A7BC")
            if selected:
                self.create_line(x-px(5),y,x-px(1),y+px(4),x+px(5),y-px(4),fill="white",width=px(2))
        else:
            self.create_line(x-px(3),y-px(5),x+px(2),y,x-px(3),y+px(5),
                             fill=BLUE if active else "#72849E",width=px(2))


class Installer:
    def __init__(self, root, initial=None):
        self.root = root
        self.folder = initial or Path.home()
        self.busy = False
        self.stop = Event()
        self.events = SimpleQueue()
        root.title(f"{PRODUCT} · 项目安装")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda event: self.close())
        self.scale = max(1, root.winfo_fpixels("1i") / 96)
        px = self.px
        root.configure(bg=BG)
        root.option_add("*Font", ("Microsoft YaHei UI", -px(14)))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Action.TButton", background=BLUE, foreground="white", borderwidth=0,
                        padding=px(9), font=("Microsoft YaHei UI",-px(14),"bold"))
        style.map("Action.TButton", background=[("active", "#2148BA")])
        style.configure("TProgressbar", background=BLUE, troughcolor="#DBE4F6", borderwidth=0)
        panel = tk.Frame(root, bg=BG, padx=px(28), pady=px(24))
        panel.pack()
        title = tk.Frame(panel, bg=BG)
        title.pack(fill="x")
        if ICON.is_file():
            logo = tk.PhotoImage(master=root, file=str(ICON))
            root.iconphoto(True, *(logo.subsample(n) for n in (32, 16, 8, 4, 2)))
            self.logo = logo.subsample(max(1, round(logo.width() / px(42))))
            tk.Label(title, image=self.logo, bg=BG, bd=0).pack(side="left", padx=(0, px(10)))
        tk.Label(title, text=PRODUCT, font=("Microsoft YaHei UI",-px(24),"bold"),
                 fg=INK, bg=BG).pack(side="left")
        tk.Label(panel, text="在固定的上下文窗口内实现无限记忆索引。\n"
                             "自动维护 AGENTS.md，按需检索知识库和历史问答。\n"
                             "记忆长期保存在本地，可跨 Harness 接续工作。",
                 fg="#455A78", bg=BG, justify="left", anchor="w", wraplength=px(424),
                 font=("Microsoft YaHei UI", -px(14))).pack(fill="x", pady=(px(10), px(18)))
        tk.Frame(panel, height=px(1), bg="#DCE3EF").pack(fill="x")
        heading = tk.Frame(panel, bg=BG)
        heading.pack(fill="x", pady=(px(14), px(4)))
        tk.Label(heading, text="选择目标 Harness", font=("Microsoft YaHei UI",-px(17),"bold"),
                 fg=INK, bg=BG).pack(side="left")
        self.multi = tk.BooleanVar(root)
        self.mode = tk.Checkbutton(heading, text="多选", variable=self.multi, command=self.refresh,
                                   indicatoron=False, relief="flat", offrelief="flat", bd=0,
                                   bg="#E1E9FB", fg=BLUE, selectcolor="#CEDDFE", activebackground="#D5E3FF",
                                   padx=px(14), pady=px(5), cursor="hand2")
        self.mode.pack(side="right")
        self.selection = {host: tk.BooleanVar(root) for host in HOSTS}
        def label(color, size):
            return tk.Label(panel, wraplength=px(420), justify="left", anchor="w", bg=BG,
                            fg=color, font=("Microsoft YaHei UI",-px(size)))
        self.note = label("#53647C", 14)
        self.note.pack(fill="x", pady=(px(6), px(14)))
        self.rows = tk.Frame(panel, bg=BG)
        self.rows.pack(fill="x")
        info = label("#52647D", 13)
        info.config(text="安装会写入项目配置并导入会话。\nTRAE 会归档并接管 AGENTS.md。")
        info.pack(fill="x", pady=(px(14), 0))
        self.progress = ttk.Progressbar(panel, mode="indeterminate", length=px(420))
        self.footer = tk.Frame(panel, bg=BG)
        self.status = tk.Label(self.footer, bg=BG, fg=BLUE, anchor="w", justify="left",
                               font=("Microsoft YaHei UI", -px(14)), wraplength=px(420))
        self.cancel = tk.Button(self.footer, text="停止后续安装", command=self.request_stop,
                                bg="#E1E9FB", fg=BLUE, activebackground="#D5E3FF",
                                activeforeground=BLUE, relief="flat", bd=0, cursor="hand2",
                                padx=px(14), pady=px(5))
        self.refresh()

    def px(self, n):
        return round(n * self.scale)

    def message(self, text):
        self.status.config(text=text)
        self.footer.pack(fill="x", pady=(self.px(12), 0))
        self.status.pack(side="left", fill="x", expand=True)

    def refresh(self):
        for widget in self.rows.winfo_children():
            widget.destroy()
        multi = self.multi.get()
        self.mode.config(text="退出多选" if multi else "多选")
        for host in HOSTS:
            PluginRow(self.rows, self, host).pack(fill="x", pady=self.px(4))
        if multi:
            ttk.Button(self.rows, text="选择项目文件夹", style="Action.TButton",
                       command=self.choose).pack(fill="x", pady=(self.px(10), 0))
        self.note.config(text=("勾选目标 Harness 后选择文件夹" if multi else "点击 Harness 名称选择文件夹") + "，选定后立即安装。")

    def choose(self, hosts=None):
        if self.busy:
            return
        if hosts is None:
            hosts = [h for h in HOSTS if self.selection[h].get()]
        if not hosts:
            self.message("请先勾选目标 Harness。")
            return
        try:
            check_packages(hosts)
            title = f"选择项目文件夹，将{PRODUCT}安装到 " + "、".join(hosts)
            if "TRAE" in hosts:
                title += "（将接管 AGENTS.md）"
            finished = Event()
            Thread(target=align_picker, args=(window_handle(self.root), finished), daemon=True).start()
            try:
                value = filedialog.askdirectory(parent=self.root, title=title,
                                                initialdir=str(self.folder), mustexist=True)
            finally:
                finished.set()
            if not value:
                return
            self.folder = project_path(value)
        except (OSError, ValueError, tk.TclError) as error:
            self.message(str(error))
            return
        self.busy = True
        self.stop.clear()
        self.mode.config(state="disabled")
        for widget in self.rows.winfo_children():
            if isinstance(widget, PluginRow):
                widget.disabled = True
                widget.paint()
            else:
                widget.state(["disabled"])
        self.status.pack_forget()
        self.status.config(wraplength=self.px(292))
        self.cancel.pack(side="right", padx=(self.px(8), 0))
        self.message(str(self.folder))
        self.progress.pack(fill="x", pady=(self.px(12), 0), before=self.footer)
        self.progress.start()
        Thread(target=self.run, args=(self.folder, hosts), daemon=True).start()
        self.root.after(80, self.poll)

    def run(self, target, hosts):
        try:
            result = install(target, hosts, lambda text: self.events.put((False, text)), self.stop)
        except Exception as error:
            result = str(error)
        self.events.put((True, result))

    def poll(self):
        try:
            while True:
                done, message = self.events.get_nowait()
                self.status.config(text=message)
                if done:
                    self.progress.stop()
                    self.cancel.pack_forget()
                    self.status.config(wraplength=self.px(420))
                    self.busy = False
                    self.progress.pack_forget()
                    self.mode.config(state="normal")
                    self.refresh()
                    return
        except Empty:
            self.root.after(80, self.poll)

    def request_stop(self):
        self.stop.set()
        self.note.config(text="当前安装完成后停止，请稍候。")

    def close(self):
        if self.busy:
            self.request_stop()
        else:
            self.root.destroy()


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 12):
        sys.exit("需要 Windows Python 3.12")
    USER.SetProcessDPIAware()
    root = tk.Tk()
    root.attributes("-alpha", 0)
    initial = Path(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else None
    Installer(root, initial if initial and initial.is_dir() else None)
    root.update_idletasks()
    center_window(window_handle(root))
    root.attributes("-alpha", 1)
    root.mainloop()
