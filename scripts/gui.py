#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双服务器目录同步 — 图形界面。

用法:
  python scripts/gui.py
  python scripts/sync.py --gui

左侧/右侧分别列出服务器 A / B 的 sync 目录，可选：
  - 双向同步 / 单向镜像 / 复制 / 移动
  - 配置服务器地址与认证
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional, Tuple

# 与 sync.py 同目录，保证可直接 import
_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import sync as sync_core  # noqa: E402

# 开源主题：ttkbootstrap（https://github.com/israel-dryer/ttkbootstrap）
try:
    import ttkbootstrap as tb

    HAS_TTKBOOTSTRAP = True
except ImportError:
    tb = None  # type: ignore
    HAS_TTKBOOTSTRAP = False


CONFLICT_CHOICES = ("newer", "a-wins", "b-wins", "keep-both")

OPS = [
    ("bisync", "双向同步"),
    ("mirror-a-to-b", "镜像 A→B（B 变成 A）"),
    ("mirror-b-to-a", "镜像 B→A（A 变成 B）"),
    ("copy-a-to-b", "复制 A→B（不删 B 多余）"),
    ("copy-b-to-a", "复制 B→A（不删 A 多余）"),
    ("move-a-to-b", "移动 A→B（删源）"),
    ("move-b-to-a", "移动 B→A（删源）"),
]

# 精选主题（ttkbootstrap 2.x 命名）；未安装库时忽略
THEME_PRESETS = [
    ("nord-light", "Nord 浅色"),
    ("nord-dark", "Nord 深色"),
    ("catppuccin-light", "Catppuccin 浅色"),
    ("catppuccin-dark", "Catppuccin 深色"),
    ("solarized-light", "Solarized 浅色"),
    ("solarized-dark", "Solarized 深色"),
    ("tokyo-night-light", "Tokyo Night 浅色"),
    ("tokyo-night-dark", "Tokyo Night 深色"),
    ("everforest-light", "Everforest 浅色"),
    ("everforest-dark", "Everforest 深色"),
    ("bootstrap-light", "Bootstrap 浅色"),
    ("bootstrap-dark", "Bootstrap 深色"),
    ("minty-light", "Minty 浅色"),
    ("minty-dark", "Minty 深色"),
    ("dracula-dark", "Dracula"),
    ("gruvbox-dark", "Gruvbox 深色"),
]
DEFAULT_THEME = "nord-light"
GUI_PREFS_PATH = sync_core.PROJECT_ROOT / "gui_prefs.json"


def _fmt_size(n: int) -> str:
    if n <= 0:
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
    x = float(n)
    for u in units:
        if x < 1024 or u == units[-1]:
            if u == "B":
                return f"{int(x)} {u}"
            return f"{x:.1f} {u}"
        x /= 1024
    return str(n)


def load_gui_prefs() -> Dict[str, Any]:
    if not GUI_PREFS_PATH.exists():
        return {}
    try:
        return json.loads(GUI_PREFS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_gui_prefs(prefs: Dict[str, Any]) -> None:
    try:
        GUI_PREFS_PATH.write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def available_themes(root=None) -> List[Tuple[str, str]]:
    """返回 [(theme_id, 显示名)]。勿在创建 Window 前调用 Style()。"""
    if not HAS_TTKBOOTSTRAP:
        return []
    names: set = set()
    if root is not None:
        try:
            names = set(root.style.theme_names())
        except Exception:
            names = set()
    if not names:
        names = {k for k, _ in THEME_PRESETS}
    out = [(k, label) for k, label in THEME_PRESETS if k in names]
    known = {k for k, _ in out}
    for name in sorted(names):
        if name not in known:
            out.append((name, name))
    return out


def make_button(parent, text: str, command=None, bootstyle: str = "secondary", **kw):
    """优先用 ttkbootstrap 彩色按钮，否则退回 ttk。"""
    if HAS_TTKBOOTSTRAP:
        return tb.Button(parent, text=text, command=command, bootstyle=bootstyle, **kw)
    return ttk.Button(parent, text=text, command=command, **kw)


def theme_colors(root) -> Dict[str, str]:
    """从当前主题取颜色；无主题时给一组安全默认值。"""
    defaults = {
        "bg": "#f5f6f8",
        "fg": "#1f2933",
        "inputbg": "#ffffff",
        "inputfg": "#1f2933",
        "primary": "#3b82f6",
        "success": "#16a34a",
        "warning": "#ca8a04",
        "danger": "#dc2626",
        "secondary": "#64748b",
        "border": "#d0d5dd",
    }
    if not HAS_TTKBOOTSTRAP:
        return defaults
    try:
        colors = getattr(root, "style", None)
        colors = getattr(colors, "colors", None) if colors else None
        if colors is None:
            return defaults
        out = dict(defaults)
        for key in out:
            try:
                out[key] = colors.get(key) or out[key]
            except Exception:
                pass
        return out
    except Exception:
        return defaults


def _center_toplevel(win: tk.Toplevel, master, width: int, height: int) -> None:
    """把弹窗居中叠在主窗口之上（多屏时不会跑到别的显示器默认角）。"""
    win.update_idletasks()
    try:
        mx = int(master.winfo_rootx())
        my = int(master.winfo_rooty())
        mw = max(int(master.winfo_width()), 1)
        mh = max(int(master.winfo_height()), 1)
    except tk.TclError:
        mx, my = 0, 0
        mw = int(win.winfo_screenwidth())
        mh = int(win.winfo_screenheight())
    # 相对主窗口居中；不要按主屏尺寸裁剪，否则多显示器会把弹窗拽回第一块屏
    x = mx + (mw - width) // 2
    y = my + (mh - height) // 2
    win.geometry(f"{width}x{height}+{x}+{y}")


class ServerConfigDialog(tk.Toplevel):
    """编辑 config.json 中的服务器与通用选项。"""

    def __init__(self, master: tk.Tk, cfg: Dict[str, Any]):
        super().__init__(master)
        self.title("服务器与同步配置")
        self.resizable(True, True)
        self.transient(master)
        self.result: Optional[Dict[str, Any]] = None
        self._cfg = cfg
        # 先撤到屏外，避免未定位前闪在别的显示器
        self.withdraw()

        pad = {"padx": 8, "pady": 4}
        # 底部按钮固定不动；上面的表单放进可滚动区域，窗口小了也不用一直放大
        self._btn_bar = ttk.Frame(self, padding=(10, 4, 10, 8))
        self._btn_bar.pack(side=tk.BOTTOM, fill=tk.X)
        frm = self._make_scroll_area()

        # 通用
        gen = ttk.LabelFrame(frm, text="通用", padding=8)
        gen.pack(fill=tk.X, **pad)
        self.var_sync_dir = tk.StringVar(value=str(cfg.get("sync_dir") or "sync"))
        self.var_conflict = tk.StringVar(value=str(cfg.get("conflict_mode") or "newer"))
        self.var_max_del = tk.StringVar(value=str(cfg.get("max_delete_pct") or 25))
        self.var_timeout = tk.StringVar(value=str(cfg.get("connect_timeout_sec") or 10))

        ttk.Label(gen, text="远端同步目录 sync_dir").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(gen, textvariable=self.var_sync_dir, width=24).grid(row=0, column=1, sticky="we", **pad)
        ttk.Label(gen, text="默认冲突策略").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(
            gen, textvariable=self.var_conflict, values=CONFLICT_CHOICES, state="readonly", width=21
        ).grid(row=1, column=1, sticky="we", **pad)
        ttk.Label(gen, text="max_delete_pct").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(gen, textvariable=self.var_max_del, width=24).grid(row=2, column=1, sticky="we", **pad)
        ttk.Label(gen, text="连通超时(秒)").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(gen, textvariable=self.var_timeout, width=24).grid(row=3, column=1, sticky="we", **pad)
        gen.columnconfigure(1, weight=1)

        self._side_vars: Dict[str, Dict[str, tk.Variable]] = {}
        for side in ("A", "B"):
            srv = (cfg.get("servers") or {}).get(side) or {}
            box = ttk.LabelFrame(frm, text=f"服务器 {side}", padding=8)
            box.pack(fill=tk.X, **pad)
            hosts = srv.get("hosts") or []
            if isinstance(hosts, list):
                hosts_s = ", ".join(str(h) for h in hosts)
            else:
                hosts_s = str(hosts)
            vars_map = {
                "label": tk.StringVar(value=str(srv.get("label") or side)),
                "remote": tk.StringVar(value=str(srv.get("remote") or f"server{side}")),
                "hosts": tk.StringVar(value=hosts_s),
                "user": tk.StringVar(value=str(srv.get("user") or "")),
                "port": tk.StringVar(value=str(srv.get("port") or 22)),
                "key_file": tk.StringVar(value=str(srv.get("key_file") or "")),
                "password": tk.StringVar(value=str(srv.get("password") or "")),
            }
            self._side_vars[side] = vars_map
            rows = [
                ("显示名", "label"),
                ("rclone remote 名", "remote"),
                ("地址(逗号分隔多 IP)", "hosts"),
                ("用户名", "user"),
                ("端口", "port"),
                ("SSH 私钥路径", "key_file"),
                ("密码(无密钥时)", "password"),
            ]
            for i, (lab, key) in enumerate(rows):
                ttk.Label(box, text=lab).grid(row=i, column=0, sticky="w", **pad)
                show = "*" if key == "password" else None
                entry = ttk.Entry(box, textvariable=vars_map[key], width=42, show=show or "")
                entry.grid(row=i, column=1, sticky="we", **pad)
                if key == "password":
                    self._add_show_password_toggle(box, entry, row=i)
            box.columnconfigure(1, weight=1)

        btns = self._btn_bar
        make_button(btns, "取消", command=self.destroy, bootstyle="secondary").pack(
            side=tk.RIGHT, padx=4
        )
        make_button(btns, "保存", command=self._on_save, bootstyle="success").pack(
            side=tk.RIGHT, padx=4
        )

        self.minsize(460, 320)
        _center_toplevel(self, master, 560, 680)
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
            self.after(200, lambda: self.attributes("-topmost", False))
        except tk.TclError:
            pass
        self.grab_set()
        self.focus_force()
        self.wait_visibility()

    @staticmethod
    def _add_show_password_toggle(box: ttk.Frame, entry: ttk.Entry, row: int) -> None:
        """密码框右边放一个「显示」勾选，勾上就显示明文。"""
        visible = tk.BooleanVar(value=False)

        def toggle() -> None:
            entry.configure(show="" if visible.get() else "*")

        ttk.Checkbutton(box, text="显示", variable=visible, command=toggle).grid(
            row=row, column=2, sticky="w", padx=(0, 8)
        )

    def _make_scroll_area(self) -> ttk.Frame:
        """建一个带竖向滚动条的区域，返回里面用来放控件的 Frame。支持鼠标滚轮。"""
        holder = ttk.Frame(self)
        holder.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(holder, highlightthickness=0, borderwidth=0)
        vbar = ttk.Scrollbar(holder, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        inner = ttk.Frame(canvas, padding=10)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def on_inner_resize(_e=None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def on_canvas_resize(e) -> None:
            # 内容宽度跟着窗口宽度走，输入框才会跟着拉伸
            canvas.itemconfigure(win_id, width=e.width)

        inner.bind("<Configure>", on_inner_resize)
        canvas.bind("<Configure>", on_canvas_resize)

        def content_taller_than_view() -> bool:
            return inner.winfo_reqheight() > canvas.winfo_height()

        def on_wheel(e) -> None:
            if not content_taller_than_view():
                return
            if getattr(e, "num", 0) == 4:
                step = -1
            elif getattr(e, "num", 0) == 5:
                step = 1
            else:
                step = -1 if e.delta > 0 else 1
            canvas.yview_scroll(step * 2, "units")

        # 只在本窗口存在期间绑定滚轮，关掉后自动失效
        self.bind("<MouseWheel>", on_wheel)
        self.bind("<Button-4>", on_wheel)
        self.bind("<Button-5>", on_wheel)
        return inner

    def _on_save(self) -> None:
        try:
            max_del = int(str(self.var_max_del.get()).strip() or "25")
            timeout = float(str(self.var_timeout.get()).strip() or "10")
        except ValueError:
            messagebox.showerror("配置错误", "max_delete_pct / 连通超时 必须是数字", parent=self)
            return

        conflict = self.var_conflict.get().strip()
        if conflict not in CONFLICT_CHOICES:
            messagebox.showerror("配置错误", f"冲突策略无效: {conflict}", parent=self)
            return

        new_cfg = json_deepcopy(self._cfg)
        new_cfg["sync_dir"] = self.var_sync_dir.get().strip() or "sync"
        new_cfg["conflict_mode"] = conflict
        new_cfg["max_delete_pct"] = max_del
        new_cfg["connect_timeout_sec"] = timeout
        servers = dict(new_cfg.get("servers") or {})
        for side in ("A", "B"):
            v = self._side_vars[side]
            hosts_raw = v["hosts"].get().replace(";", ",")
            hosts = [h.strip() for h in hosts_raw.split(",") if h.strip()]
            if not hosts:
                messagebox.showerror("配置错误", f"服务器 {side} 至少需要一个地址", parent=self)
                return
            try:
                port = int(str(v["port"].get()).strip() or "22")
            except ValueError:
                messagebox.showerror("配置错误", f"服务器 {side} 端口无效", parent=self)
                return
            old = dict(servers.get(side) or {})
            old.update(
                {
                    "label": v["label"].get().strip() or side,
                    "remote": v["remote"].get().strip() or f"server{side}",
                    "hosts": hosts,
                    "user": v["user"].get().strip(),
                    "port": port,
                    "key_file": v["key_file"].get().strip(),
                    "password": v["password"].get(),
                }
            )
            servers[side] = old
        new_cfg["servers"] = servers
        self.result = new_cfg
        self.destroy()


def json_deepcopy(obj: Any) -> Any:
    return json.loads(json.dumps(obj))


class Pane(ttk.LabelFrame):
    """一侧远端目录面板。"""

    def __init__(self, master, side: str, on_path_change=None, **kw):
        title = f"服务器 {side}"
        super().__init__(master, text=title, padding=8, **kw)
        self.side = side
        self.on_path_change = on_path_change
        self.rel_path = ""
        # 记住上次点选的相对路径：点「执行」时 Treeview 常会失焦清空 selection，导致误同步整仓
        self.pinned_rel_path = ""
        self._rows: List[Dict[str, Any]] = []
        self._iid_by_name: Dict[str, str] = {}
        self._size_gen = 0
        self._size_pending = 0

        top = ttk.Frame(self)
        top.pack(fill=tk.X, pady=(0, 6))
        self.title_var = tk.StringVar(value=title)
        ttk.Label(top, textvariable=self.title_var, font=("", 11, "bold")).pack(side=tk.LEFT)
        make_button(top, "上级", width=6, command=self.go_up, bootstyle="secondary-outline").pack(
            side=tk.RIGHT, padx=2
        )
        make_button(
            top, "刷新", width=6, command=self._emit_refresh, bootstyle="info-outline"
        ).pack(side=tk.RIGHT, padx=2)

        self.path_var = tk.StringVar(value="/")
        path_row = ttk.Frame(self)
        path_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(path_row, text="路径").pack(side=tk.LEFT)
        ent = ttk.Entry(path_row, textvariable=self.path_var)
        ent.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        ent.bind("<Return>", lambda _e: self._goto_typed())
        make_button(path_row, "转到", width=5, command=self._goto_typed, bootstyle="secondary").pack(
            side=tk.RIGHT
        )

        cols = ("name", "type", "size", "mtime")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("name", text="名称")
        self.tree.heading("type", text="类型")
        self.tree.heading("size", text="大小")
        self.tree.heading("mtime", text="修改时间")
        self.tree.column("name", width=200, anchor="w")
        self.tree.column("type", width=48, anchor="center")
        self.tree.column("size", width=96, anchor="e")
        self.tree.column("mtime", width=130, anchor="w")
        vsb = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Return>", self._on_double)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        self.status_var = tk.StringVar(value="未连接")
        ttk.Label(self, textvariable=self.status_var).pack(fill=tk.X, pady=(4, 0))
        self.on_select = None  # SyncGUI 可挂回调刷新「将操作」提示

    def set_title(self, label: str, host: str = "") -> None:
        extra = f" @ {host}" if host else ""
        text = f"服务器 {self.side}（{label}）{extra}"
        self.title_var.set(text)
        try:
            self.configure(text=f"服务器 {self.side}")
        except tk.TclError:
            pass

    def _emit_refresh(self) -> None:
        if self.on_path_change:
            self.on_path_change(self.side, self.rel_path, refresh=True)

    def _goto_typed(self) -> None:
        raw = self.path_var.get().strip().replace("\\", "/").strip("/")
        if self.on_path_change:
            self.on_path_change(self.side, raw, refresh=True)

    def go_up(self) -> None:
        if not self.rel_path:
            return
        parts = self.rel_path.strip("/").split("/")
        parent = "/".join(parts[:-1])
        if self.on_path_change:
            self.on_path_change(self.side, parent, refresh=True)

    def _row_at(self, event) -> str:
        """按鼠标 y 定位行；比依赖 selection 更稳（双击时序/主题下 selection 可能为空）。"""
        if event is not None and getattr(event, "y", None) is not None:
            iid = self.tree.identify_row(event.y)
            if iid:
                return iid
        sel = self.tree.selection()
        return sel[0] if sel else ""

    def _on_click(self, event) -> None:
        region = self.tree.identify("region", event.x, event.y)
        if region == "heading":
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        # 强制选中该行（部分主题下默认点击高亮很弱/像没选中）
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.see(iid)
        self._remember_pin_from_selection()
        if self.on_select:
            try:
                self.on_select(self.side, True)
            except Exception:
                pass

    def _remember_pin_from_selection(self) -> None:
        names = self.selected_names()
        if not names:
            return
        name = names[0]
        if name == "..":
            return
        self.pinned_rel_path = (
            f"{self.rel_path}/{name}".strip("/") if self.rel_path else name
        )

    def _on_select(self, _event=None) -> None:
        names = self.selected_names()
        if names:
            self._remember_pin_from_selection()
            pin = self.pinned_rel_path or names[0]
            self.status_var.set(f"已选中: {pin}")
        if self.on_select:
            try:
                # 只认当前高亮；旧钉住不算“这一侧仍被选中”
                self.on_select(self.side, bool(names))
            except Exception:
                pass

    def _on_double(self, event=None) -> None:
        iid = self._row_at(event)
        if not iid:
            return
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        item = self.tree.item(iid)
        vals = item.get("values") or ()
        if len(vals) < 2:
            return
        name, typ = str(vals[0]), str(vals[1])
        if name == "..":
            self.go_up()
            return
        if typ != "目录":
            return
        nxt = f"{self.rel_path}/{name}".strip("/") if self.rel_path else name
        if self.on_path_change:
            self.on_path_change(self.side, nxt, refresh=True)

    def set_entries(self, rel_path: str, entries: List[Dict[str, Any]], err: str = "") -> None:
        self._size_gen += 1
        self._size_pending = 0
        self.rel_path = (rel_path or "").strip("/")
        self.path_var.set("/" + self.rel_path if self.rel_path else "/")
        self.tree.delete(*self.tree.get_children())
        self._rows = []
        self._iid_by_name = {}
        if err:
            self.status_var.set(err)
            return
        if self.rel_path:
            self.tree.insert("", tk.END, values=("..", "目录", "", ""))
        for e in entries:
            self._rows.append(e)
            typ = "目录" if e.get("is_dir") else "文件"
            raw_size = int(e.get("size") or 0)
            if e.get("is_dir"):
                size = "…" if raw_size <= 0 else _fmt_size(raw_size)
            else:
                size = _fmt_size(raw_size) if raw_size > 0 else ""
            iid = self.tree.insert(
                "",
                tk.END,
                values=(e.get("name") or "", typ, size, e.get("modtime") or ""),
            )
            self._iid_by_name[str(e.get("name") or "")] = iid
        # 刷新后若钉住的项仍在本层列表，重新高亮（失焦清空后仍能看见选中）
        restore = ""
        pin = self.pinned_rel_path
        # 只恢复「最近一次真正点中」的那一项，避免旧钉住的 mt 被刷新后又选回来
        app = self.master
        last_pick = ""
        last_side = ""
        while app is not None and not hasattr(app, "_last_picked_path"):
            app = getattr(app, "master", None)
        if app is not None:
            last_pick = (getattr(app, "_last_picked_path", "") or "").strip("/")
            last_side = getattr(app, "_last_select_side", "") or ""
        # 两侧只允许一侧高亮：只在最近点击的那一侧恢复
        if pin and last_side == self.side and (not last_pick or pin == last_pick):
            parent = "/".join(pin.split("/")[:-1])
            leaf = pin.split("/")[-1]
            if parent == self.rel_path and leaf in self._iid_by_name:
                restore = leaf
                try:
                    if app is not None:
                        app._restoring_selection = True
                    self.tree.selection_set(self._iid_by_name[leaf])
                    self.tree.focus(self._iid_by_name[leaf])
                except tk.TclError:
                    pass
                finally:
                    if app is not None:
                        app._restoring_selection = False
        n_dir = sum(1 for e in entries if e.get("is_dir"))
        extra = f"（{n_dir} 个目录算大小中…）" if n_dir else ""
        if restore or pin:
            self.status_var.set(f"{len(entries)} 项 · 钉住选中: {pin}{extra}")
        else:
            self.status_var.set(f"{len(entries)} 项{extra}")

    def update_entry_size(self, name: str, size_bytes: int, gen: int, err: str = "") -> None:
        if gen != self._size_gen:
            return
        iid = self._iid_by_name.get(name)
        if not iid or not self.tree.exists(iid):
            return
        vals = list(self.tree.item(iid).get("values") or ("", "", "", ""))
        while len(vals) < 4:
            vals.append("")
        if err:
            vals[2] = "?"
        elif size_bytes > 0:
            vals[2] = _fmt_size(size_bytes)
        else:
            vals[2] = "0 B"
        self.tree.item(iid, values=tuple(vals))
        self._size_pending = max(0, self._size_pending - 1)
        if self._size_pending == 0:
            self.status_var.set(f"{len(self._rows)} 项")
        else:
            self.status_var.set(f"{len(self._rows)} 项（目录大小剩余 {self._size_pending}）")

    def selected_names(self) -> List[str]:
        names: List[str] = []
        for iid in self.tree.selection():
            vals = self.tree.item(iid).get("values") or ()
            if not vals:
                continue
            name = str(vals[0])
            if name and name != "..":
                names.append(name)
        return names

    def scope_path(self, use_selection: bool) -> str:
        """返回相对 sync_dir 的操作路径。"""
        if use_selection:
            names = self.selected_names()
            if len(names) == 1:
                base = self.rel_path
                return f"{base}/{names[0]}".strip("/") if base else names[0]
            if len(names) > 1:
                return self.rel_path  # 多选时对当前目录操作，并提示
        return self.rel_path


_RootBase = tb.Window if HAS_TTKBOOTSTRAP else tk.Tk


class SyncGUI(_RootBase):
    def __init__(self):
        prefs = load_gui_prefs()
        theme = str(prefs.get("theme") or DEFAULT_THEME)
        preset_ids = {k for k, _ in THEME_PRESETS}
        if theme not in preset_ids:
            theme = DEFAULT_THEME
        self._theme_name = theme

        if HAS_TTKBOOTSTRAP:
            try:
                super().__init__(
                    title="双服务器目录同步",
                    themename=theme,
                    size=(1140, 760),
                    minsize=(960, 600),
                )
            except Exception:
                self._theme_name = DEFAULT_THEME
                super().__init__(
                    title="双服务器目录同步",
                    themename=DEFAULT_THEME,
                    size=(1140, 760),
                    minsize=(960, 600),
                )
        else:
            super().__init__()
            self.title("双服务器目录同步")
            self.geometry("1140x760")
            self.minsize(960, 600)

        self._theme_var = tk.StringVar(value=self._theme_name)

        self.cfg: Dict[str, Any] = {}
        self.host_a: Optional[str] = None
        self.host_b: Optional[str] = None
        self.rclone: Optional[Path] = None
        self._busy = False
        self._last_select_side = "A"  # 最近点过的一侧
        self._last_picked_path = ""  # 最近一次点中的相对路径（失焦后仍以此为准）
        self._restoring_selection = False  # 刷新列表时程序化重选，不要改 last_picked
        self._clearing_other = False  # 清另一侧高亮时，忽略它发出的选中事件
        self._log_q: queue.Queue = queue.Queue()
        self._progress_q: queue.Queue = queue.Queue()
        self._closing = False
        self._size_procs: Set[Any] = set()
        self._size_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="dir-size")

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._tune_treeview_style()
        self._apply_log_colors()
        self.after(120, self._bootstrap)
        self.after(200, self._drain_log)
        self.after(250, self._drain_progress)

    def _build(self) -> None:
        menubar = tk.Menu(self)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="服务器配置…", command=self.open_config)
        m_file.add_command(label="重新连接并刷新", command=self.connect_and_refresh)
        m_file.add_separator()
        m_file.add_command(label="退出", command=self._on_close)
        menubar.add_cascade(label="文件", menu=m_file)

        m_view = tk.Menu(menubar, tearoff=0)
        m_theme = tk.Menu(m_view, tearoff=0)
        themes = available_themes(self if HAS_TTKBOOTSTRAP else None)
        if themes:
            for tid, label in themes:
                m_theme.add_radiobutton(
                    label=label,
                    value=tid,
                    variable=self._theme_var,
                    command=lambda t=tid: self.set_theme(t),
                )
        else:
            m_theme.add_command(
                label="未安装 ttkbootstrap（pip install -r scripts/requirements-gui.txt）",
                state=tk.DISABLED,
            )
        m_view.add_cascade(label="主题", menu=m_theme)
        menubar.add_cascade(label="视图", menu=m_view)

        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label="关于", command=self._about)
        menubar.add_cascade(label="帮助", menu=m_help)
        self.config(menu=menubar)

        toolbar = ttk.Frame(self, padding=(12, 10))
        toolbar.pack(fill=tk.X)
        make_button(toolbar, "配置服务器", command=self.open_config, bootstyle="secondary").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        make_button(
            toolbar, "连接 / 刷新", command=self.connect_and_refresh, bootstyle="info"
        ).pack(side=tk.LEFT, padx=6)
        self.conn_var = tk.StringVar(value="未连接")
        ttk.Label(toolbar, textvariable=self.conn_var).pack(side=tk.LEFT, padx=14)
        theme_hint = (
            f"主题: {self._theme_name}"
            if HAS_TTKBOOTSTRAP
            else "主题未启用（可 pip install ttkbootstrap）"
        )
        self.theme_status = tk.StringVar(value=theme_hint)
        ttk.Label(toolbar, textvariable=self.theme_status).pack(side=tk.RIGHT)

        paned = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 8))
        self.pane_a = Pane(paned, "A", on_path_change=self._on_pane_nav)
        self.pane_b = Pane(paned, "B", on_path_change=self._on_pane_nav)
        self.pane_a.on_select = self._on_pane_select
        self.pane_b.on_select = self._on_pane_select
        paned.add(self.pane_a, weight=1)
        paned.add(self.pane_b, weight=1)

        ops = ttk.LabelFrame(self, text="操作", padding=10)
        ops.pack(fill=tk.X, padx=12, pady=(0, 8))

        self.op_var = tk.StringVar(value="bisync")
        op_row = ttk.Frame(ops)
        op_row.pack(fill=tk.X)
        for i, (key, label) in enumerate(OPS):
            ttk.Radiobutton(op_row, text=label, value=key, variable=self.op_var).grid(
                row=i // 4, column=i % 4, sticky="w", padx=8, pady=3
            )

        opt = ttk.Frame(ops)
        opt.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(opt, text="冲突策略").pack(side=tk.LEFT)
        self.conflict_var = tk.StringVar(value="newer")
        ttk.Combobox(
            opt, textvariable=self.conflict_var, values=CONFLICT_CHOICES, state="readonly", width=12
        ).pack(side=tk.LEFT, padx=6)

        self.scope_var = tk.StringVar(value="selection")
        ttk.Label(opt, text="范围").pack(side=tk.LEFT, padx=(16, 0))
        ttk.Radiobutton(
            opt, text="选中项(点文件夹)", value="selection", variable=self.scope_var
        ).pack(side=tk.LEFT, padx=4)
        ttk.Radiobutton(
            opt, text="当前路径栏目录", value="current", variable=self.scope_var
        ).pack(side=tk.LEFT, padx=4)
        ttk.Radiobutton(opt, text="整仓(根)", value="root", variable=self.scope_var).pack(
            side=tk.LEFT, padx=4
        )

        self.force_var = tk.BooleanVar(value=False)
        self.resync_var = tk.BooleanVar(value=False)
        self.dry_var = tk.BooleanVar(value=False)
        self.no_excl_var = tk.BooleanVar(value=False)
        self.delete_extra_var = tk.BooleanVar(value=False)
        for text, var in (
            ("Force 大批量删除", self.force_var),
            ("Resync", self.resync_var),
            ("Dry-run", self.dry_var),
            ("忽略 .syncignore", self.no_excl_var),
            ("复制时删除多余", self.delete_extra_var),
        ):
            ttk.Checkbutton(opt, text=text, variable=var).pack(side=tk.LEFT, padx=6)

        run_row = ttk.Frame(ops)
        run_row.pack(fill=tk.X, pady=(10, 0))
        self.path_hint = tk.StringVar(value="将操作路径: （连接后显示）")
        ttk.Label(run_row, textvariable=self.path_hint).pack(side=tk.LEFT)
        self.run_btn = make_button(
            run_row, "执行", command=self.run_operation, bootstyle="success"
        )
        self.run_btn.pack(side=tk.RIGHT, padx=4)

        prog = ttk.Frame(ops)
        prog.pack(fill=tk.X, pady=(10, 0))
        if HAS_TTKBOOTSTRAP:
            self.progress = tb.Progressbar(
                prog, mode="determinate", maximum=100, value=0, bootstyle="success-striped"
            )
        else:
            self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100, value=0)
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.progress_var = tk.StringVar(value="进度: 空闲")
        ttk.Label(prog, textvariable=self.progress_var, width=48).pack(side=tk.RIGHT)

        log_box = ttk.LabelFrame(self, text="日志", padding=8)
        log_box.pack(fill=tk.BOTH, expand=False, padx=12, pady=(0, 12))
        self.log_text = tk.Text(
            log_box,
            height=11,
            wrap=tk.WORD,
            state=tk.DISABLED,
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=1,
            font=("Consolas", 10) if sys.platform.startswith("win") else ("Menlo", 11),
        )
        log_sb = ttk.Scrollbar(log_box, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_sb.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.scope_var.trace_add("write", lambda *_: self._update_path_hint())
        self.op_var.trace_add("write", lambda *_: self._update_path_hint())

    def set_theme(self, theme: str) -> None:
        if not HAS_TTKBOOTSTRAP:
            messagebox.showinfo(
                "主题",
                "请先安装开源主题库：\npip install -r scripts/requirements-gui.txt",
                parent=self,
            )
            return
        try:
            self.style.theme_use(theme)
        except Exception as exc:
            messagebox.showerror("主题切换失败", str(exc), parent=self)
            return
        self._theme_name = theme
        self._theme_var.set(theme)
        self.theme_status.set(f"主题: {theme}")
        prefs = load_gui_prefs()
        prefs["theme"] = theme
        save_gui_prefs(prefs)
        self._tune_treeview_style()
        self._apply_log_colors()

    def _tune_treeview_style(self) -> None:
        """加大行高、固定高对比选中色，避免主题下「点了像没选中」。"""
        c = theme_colors(self)
        try:
            style = ttk.Style()
            style.configure("Treeview", rowheight=28)
            style.map(
                "Treeview",
                background=[("selected", c.get("primary") or "#3b82f6")],
                foreground=[("selected", "#ffffff")],
            )
        except tk.TclError:
            pass

    def _apply_log_colors(self) -> None:
        c = theme_colors(self)
        bg = c.get("inputbg") or c.get("bg") or "#ffffff"
        fg = c.get("inputfg") or c.get("fg") or "#222222"
        border = c.get("border") or "#cccccc"
        self.log_text.configure(
            background=bg,
            foreground=fg,
            insertbackground=fg,
            highlightbackground=border,
            highlightcolor=c.get("primary") or border,
            selectbackground=c.get("primary") or "#3b82f6",
            selectforeground="#ffffff",
        )
        self.log_text.tag_configure("INFO", foreground=fg)
        self.log_text.tag_configure("WARN", foreground=c.get("warning") or "#ca8a04")
        self.log_text.tag_configure("ERROR", foreground=c.get("danger") or "#dc2626")
        self.log_text.tag_configure("OK", foreground=c.get("success") or "#16a34a")

    def _about(self) -> None:
        theme_line = (
            f"UI 主题: ttkbootstrap / {self._theme_name}\n"
            if HAS_TTKBOOTSTRAP
            else "UI 主题: 系统默认（建议 pip install ttkbootstrap）\n"
        )
        messagebox.showinfo(
            "关于",
            "双服务器目录同步 GUI\n"
            "基于 scripts/sync.py（rclone bisync / sync / copy / move）\n"
            f"{theme_line}"
            "配置文件: config.json\n"
            "主题偏好: gui_prefs.json",
            parent=self,
        )

    def _append_log(self, line: str) -> None:
        tag = "INFO"
        if "[ERROR" in line or " ERROR" in line:
            tag = "ERROR"
        elif "[WARN" in line or " NOTICE" in line:
            tag = "WARN"
        elif "完成" in line or "✔" in line:
            tag = "OK"
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, line + "\n", tag)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _log_cb(self, line: str, _level: str = "INFO") -> None:
        self._log_q.put(line)

    def _drain_log(self) -> None:
        try:
            while True:
                line = self._log_q.get_nowait()
                self._append_log(line)
        except queue.Empty:
            pass
        self.after(200, self._drain_log)

    def _drain_progress(self) -> None:
        try:
            while True:
                info = self._progress_q.get_nowait()
                self._apply_progress(info)
        except queue.Empty:
            pass
        self.after(200, self._drain_progress)

    def _progress_cb(self, info: Dict[str, Any]) -> None:
        self._progress_q.put(info)

    def _apply_progress(self, info: Dict[str, Any]) -> None:
        # 任务已结束时忽略迟到的进度包，避免把「完成」改回「收尾中」
        if not self._busy and info.get("phase") != "done":
            return
        pct = info.get("percent")
        label = info.get("transferred_label") or ""
        if not label and info.get("total"):
            label = f"{_fmt_size(int(info.get('bytes') or 0))} / {_fmt_size(int(info['total']))}"
        speed = info.get("speed") or ""
        eta = info.get("eta") or ""
        checks = info.get("checks")
        phase_text = (info.get("text") or "").strip()
        phase = info.get("phase") or ""
        parts = []
        if phase == "finalize":
            self._set_progress_bar_value(100)
            parts.append("收尾中")
            parts.append(phase_text or "对齐链接/权限…")
            self.progress_var.set("进度: " + " · ".join(parts))
            return
        if phase == "done":
            self._set_progress_bar_value(100)
            self.progress_var.set("进度: 完成 100%")
            return
        if isinstance(pct, int) and pct >= 0:
            self._set_progress_bar_value(min(100, max(0, pct)))
            # rclone 常先报到 100%，后面还在删文件/收尾，不能写成「完成」
            if pct >= 100 and self._busy:
                parts.append("约 100%")
                parts.append("仍在收尾，请稍候")
            else:
                parts.append(f"{pct}%")
        else:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                try:
                    self.progress.start(12)
                except tk.TclError:
                    pass
            if phase == "waiting":
                parts.append("比对中")
            elif phase == "activity":
                parts.append("传输中")
            elif phase == "start":
                parts.append("启动中")
            else:
                parts.append("进行中")
        if label:
            parts.append(label)
        if checks:
            parts.append(f"检查 {checks[0]}/{checks[1]}")
        if speed:
            parts.append(speed)
        if eta:
            parts.append(f"ETA {eta}")
        if phase_text and not label:
            parts.append(phase_text if len(phase_text) <= 60 else phase_text[:57] + "…")
        self.progress_var.set("进度: " + " · ".join(parts))

    def _set_progress_bar_value(self, value: int) -> None:
        """停掉滚动动画并填满/更新进度条（条纹样式在 indeterminate 后常画不满）。"""
        try:
            self.progress.stop()
        except tk.TclError:
            pass
        try:
            if HAS_TTKBOOTSTRAP:
                self.progress.configure(mode="determinate", maximum=100, bootstyle="success")
            else:
                self.progress.configure(mode="determinate", maximum=100)
        except tk.TclError:
            self.progress.configure(mode="determinate", maximum=100)
        self.progress["value"] = int(value)

    def _reset_progress(self, text: str = "进度: 空闲") -> None:
        try:
            self.progress.stop()
        except tk.TclError:
            pass
        try:
            if HAS_TTKBOOTSTRAP:
                self.progress.configure(mode="determinate", maximum=100, bootstyle="success-striped")
            else:
                self.progress.configure(mode="determinate", maximum=100)
        except tk.TclError:
            self.progress.configure(mode="determinate", maximum=100)
        self.progress["value"] = 0
        self.progress_var.set(text)

    def _ui_log(self, msg: str, level: str = "INFO") -> None:
        line = f"{sync_core.datetime.now():%Y-%m-%d %H:%M:%S} [{level:<5}] {msg}"
        self._log_q.put(line)
        # 界面上的提示/报错也写进日志文件，弹窗关掉后还能查到原因
        try:
            log_file = sync_core.PROJECT_ROOT / "logs" / f"gui-{sync_core.datetime.now():%Y%m%d}.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _bootstrap(self) -> None:
        try:
            if not sync_core.CONFIG_PATH.exists() and sync_core.EXAMPLE_CONFIG_PATH.exists():
                sync_core.CONFIG_PATH.write_text(
                    sync_core.EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                self._ui_log("已从 config.example.json 生成 config.json，请先「配置服务器」", "WARN")
            self.cfg = sync_core.load_config()
            self.conflict_var.set(str(self.cfg.get("conflict_mode") or "newer"))
            self._apply_pane_titles()
            self.connect_and_refresh()
        except Exception as exc:
            self._ui_log(f"启动失败: {exc}", "ERROR")
            messagebox.showerror("启动失败", str(exc), parent=self)

    def _apply_pane_titles(self) -> None:
        servers = self.cfg.get("servers") or {}
        a = servers.get("A") or {}
        b = servers.get("B") or {}
        self.pane_a.set_title(str(a.get("label") or "A"), self.host_a or "")
        self.pane_b.set_title(str(b.get("label") or "B"), self.host_b or "")

    def open_config(self) -> None:
        try:
            self.cfg = sync_core.load_config()
        except SystemExit:
            messagebox.showerror("配置", "找不到 config.json", parent=self)
            return
        dlg = ServerConfigDialog(self, self.cfg)
        self.wait_window(dlg)
        if not dlg.result:
            return
        try:
            sync_core.save_config(dlg.result)
            self.cfg = dlg.result
            self.conflict_var.set(str(self.cfg.get("conflict_mode") or "newer"))
            self._ui_log(f"已保存配置: {sync_core.CONFIG_PATH}")
            self._apply_pane_titles()
            if messagebox.askyesno("配置已保存", "是否立即重新连接并刷新目录？", parent=self):
                self.connect_and_refresh()
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)

    def connect_and_refresh(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "连接中…")

        def work():
            try:
                self.cfg = sync_core.load_config()
                log = sync_core.make_logger(
                    sync_core.PROJECT_ROOT / "logs" / f"gui-{sync_core.datetime.now():%Y%m%d}.log",
                    callback=self._log_cb,
                )
                self.rclone = sync_core.find_rclone(self.cfg)
                ha, hb = sync_core.probe_hosts(self.cfg, log)
                unreachable = [
                    f"服务器{side}: {', '.join(str(h) for h in (self.cfg['servers'][side].get('hosts') or [])) or '(没填地址)'}"
                    for side, h in (("A", ha), ("B", hb))
                    if not h
                ]
                if unreachable:
                    raise RuntimeError(
                        "下面的服务器所有地址的 SSH 端口都连不上：\n"
                        + "\n".join(unreachable)
                        + "\n\n请检查网络 / VPN，或在「配置服务器」里改地址和端口。"
                    )
                sync_core.write_rclone_config(self.cfg, ha, hb, self.rclone, log)
                for side, host in (("A", ha), ("B", hb)):
                    log(f"验证服务器{side} 登录…")
                    sync_core.verify_login(self.cfg, side, host, self.rclone)
                    log(f"服务器{side} 登录成功")
                self.host_a, self.host_b = ha, hb
                self.after(0, lambda: self._on_connected(ha, hb))
            except Exception as exc:
                self.after(0, lambda: self._on_connect_fail(str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_connected(self, ha: str, hb: str) -> None:
        self.conn_var.set(f"已连接  A={ha}  B={hb}")
        self._apply_pane_titles()
        self._set_busy(False)
        self.refresh_pane("A", self.pane_a.rel_path)
        self.refresh_pane("B", self.pane_b.rel_path)
        self._update_path_hint()

    def _on_connect_fail(self, err: str) -> None:
        first = (err or "").strip().splitlines()[0] if (err or "").strip() else "未知原因"
        self.conn_var.set("连接失败：" + (first if len(first) <= 60 else first[:60] + "…"))
        self._set_busy(False)
        self._ui_log(err, "ERROR")
        messagebox.showerror("连接失败", err, parent=self)

    def _on_pane_nav(self, side: str, rel_path: str, refresh: bool = True) -> None:
        if refresh:
            self.refresh_pane(side, rel_path)

    def refresh_pane(self, side: str, rel_path: str = "") -> None:
        if not self.host_a or not self.host_b or not self.rclone:
            self._ui_log("尚未连接，请先点「连接/刷新」", "WARN")
            return
        pane = self.pane_a if side == "A" else self.pane_b
        host = self.host_a if side == "A" else self.host_b
        pane.status_var.set("加载中…")

        def work():
            try:
                entries = sync_core.list_remote_dir(
                    self.cfg, side, host, rel_path, rclone=self.rclone
                )
                self.after(0, lambda: self._on_entries_loaded(pane, side, host, rel_path, entries))
            except Exception as exc:
                self.after(0, lambda: pane.set_entries(rel_path, [], err=str(exc)))
                self.after(0, lambda: self._ui_log(str(exc), "ERROR"))

        threading.Thread(target=work, daemon=True).start()

    def _on_entries_loaded(
        self,
        pane: Pane,
        side: str,
        host: str,
        rel_path: str,
        entries: List[Dict[str, Any]],
    ) -> None:
        pane.set_entries(rel_path, entries)
        self._update_path_hint()
        self._fill_dir_sizes(pane, side, host, rel_path, entries)

    def _fill_dir_sizes(
        self,
        pane: Pane,
        side: str,
        host: str,
        rel_path: str,
        entries: List[Dict[str, Any]],
    ) -> None:
        """后台并行 rclone size，能算出来的目录就填大小。"""
        dirs = [e for e in entries if e.get("is_dir") and e.get("name")]
        if not dirs or self._closing:
            return
        gen = pane._size_gen
        pane._size_pending = len(dirs)
        cfg = self.cfg
        rclone = self.rclone

        def one(name: str) -> None:
            if self._closing:
                return
            child = f"{rel_path}/{name}".strip("/") if rel_path else name
            try:
                info = sync_core.remote_path_size(
                    cfg,
                    side,
                    host,
                    child,
                    rclone=rclone,
                    timeout=180,
                    proc_set=self._size_procs,
                    should_cancel=lambda: self._closing,
                )
                nbytes = int(info.get("bytes") or 0)
                if not self._closing:
                    self.after(0, lambda n=name, b=nbytes: pane.update_entry_size(n, b, gen))
            except Exception as exc:
                if self._closing:
                    return
                self.after(
                    0,
                    lambda n=name, e=str(exc): pane.update_entry_size(n, -1, gen, err=e),
                )

        for e in dirs:
            if self._closing:
                break
            self._size_pool.submit(one, str(e["name"]))

    def _shutdown_background(self) -> None:
        """关掉窗口时停掉算目录大小的后台任务，避免进程还在等 rclone。"""
        self._closing = True
        for proc in list(self._size_procs):
            try:
                proc.kill()
            except Exception:
                pass
        try:
            self._size_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _on_close(self) -> None:
        self._shutdown_background()
        self.destroy()

    def _clear_other_pane_pick(self, keep_side: str) -> None:
        """两侧只保留一侧选中：清掉另一侧高亮和钉住。"""
        other = self.pane_b if keep_side == "A" else self.pane_a
        other.pinned_rel_path = ""
        self._clearing_other = True
        try:
            sel = other.tree.selection()
            if sel:
                other.tree.selection_remove(*sel)
        except tk.TclError:
            pass
        finally:
            self._clearing_other = False

    def _on_pane_select(self, side: str, has_selection: bool = False) -> None:
        """两侧互斥：点哪一侧，就只认哪一侧的选中。"""
        if getattr(self, "_restoring_selection", False) or getattr(self, "_clearing_other", False):
            self._update_path_hint()
            return
        if not has_selection:
            self._update_path_hint()
            return
        if side in ("A", "B"):
            self._last_select_side = side
        pane = self.pane_a if side == "A" else self.pane_b if side == "B" else None
        if pane is not None:
            names = pane.selected_names()
            if names and names[0] != "..":
                pane._remember_pin_from_selection()
                if pane.pinned_rel_path:
                    self._last_picked_path = pane.pinned_rel_path
                    self._clear_other_pane_pick(side)
        if has_selection and self.scope_var.get() != "selection":
            self.scope_var.set("selection")
        self._update_path_hint()

    def _preferred_panes(self) -> List[Tuple["Pane", str]]:
        """
        浏览「当前路径栏」时按操作方向优先源端。
        选中项另用 _last_picked_path（最近点谁都以该相对路径为准）。
        """
        op = (self.op_var.get() or "").strip().lower()
        if "b-to-a" in op:
            return [(self.pane_b, "B"), (self.pane_a, "A")]
        if "a-to-b" in op:
            return [(self.pane_a, "A"), (self.pane_b, "B")]
        last = getattr(self, "_last_select_side", "A")
        if last == "B":
            return [(self.pane_b, "B"), (self.pane_a, "A")]
        return [(self.pane_a, "A"), (self.pane_b, "B")]

    def _pane_live_selection_path(self, pane: "Pane", label: str) -> Optional[Tuple[str, str]]:
        """仅取当前高亮选中（不含旧钉住），避免旧 pin 盖住新点击。"""
        names = pane.selected_names()
        if names and names[0] != "..":
            pane._remember_pin_from_selection()
            p = pane.pinned_rel_path or pane.scope_path(True)
            if p:
                self._last_picked_path = p
            return p, f"服务器{label} 选中: {p}"
        return None

    def _active_scope_path(self) -> Tuple[str, str]:
        """返回 (操作路径, 说明)。选中项以最近点击的文件夹为准。"""
        scope = self.scope_var.get()
        if scope == "root":
            return "", "整仓(根) — 会同步全部"
        panes = self._preferred_panes()
        src_label = panes[0][1]
        if scope == "selection":
            # 最近一次真正单击的路径优先，绝不回落到另一侧旧钉住（如 mt）
            picked = (self._last_picked_path or "").strip("/")
            last = getattr(self, "_last_select_side", "A")
            pane = self.pane_b if last == "B" else self.pane_a
            hit = self._pane_live_selection_path(pane, last if last in ("A", "B") else "A")
            if hit:
                return hit
            if picked:
                return picked, f"服务器{last} 最近选中: {picked}"
            return "", "选中项：请在列表里单击要同步的文件夹（如 utils）"
        # 当前路径栏：按操作方向跟源端
        pane, label = panes[0]
        other = panes[1][0]
        p = pane.rel_path
        if pane.rel_path != other.rel_path:
            return p, f"当前路径栏(以 {label} 为准): {p or '/'}"
        return p, f"当前路径栏: {p or '/'}"

    def _update_path_hint(self) -> None:
        path, desc = self._active_scope_path()
        self.path_hint.set(f"将操作: {desc}  →  path={path or '(根)'}")

    def _set_busy(self, busy: bool, status: str = "") -> None:
        self._busy = busy
        self.run_btn.configure(state=tk.DISABLED if busy else tk.NORMAL)
        if status:
            self.conn_var.set(status)

    def run_operation(self) -> None:
        if self._busy:
            return
        if not self.host_a or not self.host_b:
            messagebox.showwarning("未连接", "请先「连接/刷新」", parent=self)
            return

        op = self.op_var.get()
        # 失焦前：只认最近点击那一侧的当前高亮，不用另一侧残留选中覆盖
        last = getattr(self, "_last_select_side", "A")
        pane = self.pane_b if last == "B" else self.pane_a
        if pane.selected_names():
            pane._remember_pin_from_selection()
            if pane.pinned_rel_path:
                self._last_picked_path = pane.pinned_rel_path
        path, desc = self._active_scope_path()
        scope = self.scope_var.get()
        conflict = self.conflict_var.get()
        force = bool(self.force_var.get())
        resync = bool(self.resync_var.get())
        dry = bool(self.dry_var.get())
        no_excl = bool(self.no_excl_var.get())
        delete_extra = bool(self.delete_extra_var.get())

        if scope == "selection" and not path:
            messagebox.showwarning(
                "还没选中文件夹",
                "范围是「选中项」，但没有可用的选中路径。\n"
                "请先在左侧或右侧列表里单击文件夹（如 dms_probe），\n"
                "确认下方提示 path=dms_probe 后再执行。",
                parent=self,
            )
            return
        # 非「整仓(根)」时禁止空 path，避免点执行后失焦变成误同步全仓
        if scope != "root" and not path:
            messagebox.showerror(
                "将误同步整仓 — 已拦截",
                "当前操作路径是 sync 根目录。\n\n"
                "若只想同步某个文件夹：\n"
                "  1. 单击该文件夹\n"
                "  2. 范围保持「选中项」\n"
                "  3. 看提示 path=文件夹名 再执行\n\n"
                "若确实要整仓，请把范围改成「整仓(根)」后再点执行。",
                parent=self,
            )
            return

        op_label = dict(OPS).get(op, op)
        warn = ""
        if op.startswith("mirror"):
            warn = (
                "\n\n警告：镜像会删除目标端多余文件。"
                "源端没有的目录也会删掉（含排除规则留下的空壳，如 fun_test、对方没有的 build）。"
                "两边都有的 build/ 内部产物仍各自保留、不同步。"
            )
        elif op.startswith("move"):
            warn = "\n\n警告：移动会在成功后删除源端文件。"
        elif op.startswith("copy") and delete_extra:
            warn = (
                "\n\n警告：已勾选「复制时删除多余」。"
                "目标端有、源端没有的文件和目录会被删掉，效果类似覆盖。"
                "未勾选 Force 时，删除数量有上限。"
            )
        elif delete_extra:
            warn = "\n\n提示：「复制时删除多余」只对复制生效，当前操作会忽略这个勾选。"
        if scope == "root":
            warn += "\n\n注意：范围是「整仓(根)」，会同步 sync 下全部内容。"
        if not messagebox.askokcancel(
            "确认执行",
            f"操作: {op_label}\n范围: {desc}\npath: {path or '(整仓根)'}\n"
            f"冲突: {conflict}\nforce={force} resync={resync} dry-run={dry} "
            f"delete-extra={delete_extra}{warn}",
            parent=self,
        ):
            return

        self._set_busy(True, "执行中…")
        self._reset_progress("进度: 启动中…")
        self.progress.configure(mode="indeterminate")
        try:
            self.progress.start(12)
        except tk.TclError:
            pass

        def work():
            try:
                code = 0
                if op == "bisync":
                    code = sync_core.run_sync(
                        force=force,
                        resync=resync,
                        dry_run=dry,
                        path=path or None,
                        conflict=conflict,
                        no_exclude=no_excl,
                        log_callback=self._log_cb,
                        progress_callback=self._progress_cb,
                    )
                elif op.startswith("mirror-"):
                    mirror = op.replace("mirror-", "")
                    code = sync_core.run_sync(
                        force=force,
                        resync=False,
                        dry_run=dry,
                        path=path or None,
                        mirror=mirror,
                        no_exclude=no_excl,
                        log_callback=self._log_cb,
                        progress_callback=self._progress_cb,
                    )
                elif op.startswith("copy-") or op.startswith("move-"):
                    code = sync_core.run_transfer(
                        transfer=op,
                        dry_run=dry,
                        path=path or None,
                        no_exclude=no_excl,
                        delete_extra=delete_extra and op.startswith("copy-"),
                        force=force,
                        log_callback=self._log_cb,
                        progress_callback=self._progress_cb,
                    )
                else:
                    raise ValueError(f"未知操作: {op}")
                self.after(0, lambda: self._on_op_done(code))
            except Exception as exc:
                self.after(0, lambda: self._on_op_done(1, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_op_done(self, code: int, err: str = "") -> None:
        self._set_busy(False)
        if code == 0 and not err:
            self._set_progress_bar_value(100)
            self.progress_var.set("进度: 完成 100%（可继续操作）")
        else:
            self._reset_progress("进度: 已结束（有错误）" if (err or code) else "进度: 空闲")
        if self.host_a and self.host_b:
            self.conn_var.set(f"已连接  A={self.host_a}  B={self.host_b}")
        if err:
            self._ui_log(err, "ERROR")
            messagebox.showerror("执行失败", err, parent=self)
        elif code != 0:
            hint = sync_core.get_last_failure_hint()
            if hint:
                title = hint.get("title") or f"失败（退出码 {code}）"
                body = hint.get("message") or f"退出码 {code}，请看下方日志 / logs/"
                messagebox.showwarning(title, body, parent=self)
            else:
                messagebox.showwarning(
                    "完成(有错误)",
                    f"退出码 {code}，请看下方日志 / logs/",
                    parent=self,
                )
        else:
            self._ui_log("操作完成（含收尾）。列表刷新/算目录大小不算同步，可忽略。")
        # 刷新两侧（目录大小计算可能还会跑一会儿，不是同步任务）
        if self.host_a and self.host_b:
            self.refresh_pane("A", self.pane_a.rel_path)
            self.refresh_pane("B", self.pane_b.rel_path)


def main() -> int:
    # DPI 交给 ttkbootstrap.Window(high_dpi=True) 处理。
    # 不要在这里再 SetProcessDpiAwareness：抢先设置后主题库无法接管，
    # 单选/复选框又是位图，再被系统二次拉伸就会发糊、边缘发虚。
    if not HAS_TTKBOOTSTRAP and sys.platform.startswith("win"):
        try:
            from ctypes import windll

            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = SyncGUI()
    app.mainloop()
    app._shutdown_background()
    return 0


if __name__ == "__main__":
    sys.exit(main())
