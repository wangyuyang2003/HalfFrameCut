"""主窗口布局与快捷键。"""
import tkinter as tk

from ui import viewer, w98
from ui.loupe import Loupe
from ui.w98 import (FACE, FIELD, LIGHT, NAVY, SHADOW, SMALL_FONT, TEXT,
                    UI_FONT, UI_FONT_BOLD, WHITE, Bevel, Button98, CheckBox98,
                    Entry98, Group98, Label98, MenuBar98, Progress98,
                    TitleBar98, px)

APP_TITLE = "半格裁切工具"
APP_VERSION = "1.1"
WINDOW_TITLE = "%s %s" % (APP_TITLE, APP_VERSION)
FORMATS = [("JPEG", "JPEG 100 · 4:4:4"), ("PNG", "PNG 无损"), ("TIFF", "TIFF LZW")]
FORMAT_DESC = {
    "JPEG": "质量 100 · 4:4:4 · 原尺寸裁切",
    "PNG": "无损压缩 · 原尺寸裁切",
    "TIFF": "LZW 无损压缩 · 原尺寸裁切",
}
ROW_H = 50
THUMB_W, THUMB_H = 56, 38


class Layout:
    # ============================================================ 界面
    def _build(self) -> None:
        outer = Bevel(self.root, "raised", 2, bg=FACE, pad=3)
        outer.pack(fill="both", expand=True)
        rootf = outer.body

        self.titlebar = TitleBar98(rootf, WINDOW_TITLE, on_min=self._minimize,
                                   on_max=self._toggle_max, on_close=self._on_close,
                                   icon=self._app_icon_small)
        self.titlebar.pack(fill="x", side="top")

        self.menubar = MenuBar98(rootf)
        self.menubar.pack(fill="x", side="top")
        self.menubar.add_menu("文件(F)", [
            ("导入文件夹…\tCtrl+O", self.open_folder),
            ("添加文件…", self.add_files),
            ("重新检测本卷\tF5", self.detect_all),
            None,
            ("选择输出目录…", self.pick_outdir),
            ("打开输出目录", self.open_outdir),
            None,
            ("退出", self._on_close),
        ])
        self.menubar.add_menu("编辑(E)", [
            ("撤销调线\tCtrl+Z", self.undo),
            ("重做调线\tCtrl+Y", self.redo),
            ("吸附当前线到附近边缘\tF7", self.refine_current),
            ("精修两条线\tShift+F7", lambda: self.refine_current(both=True)),
            None,
            ("自动检测本张\tF6", self.detect_current),
            ("自动内缩（去掉残留黑边）", self.auto_inset),
            ("沿用上一张的参数", self.copy_prev),
            None,
            ("左线 -1", lambda: self._nudge("L", -1)),
            ("左线 +1", lambda: self._nudge("L", 1)),
            ("右线 -1", lambda: self._nudge("R", -1)),
            ("右线 +1", lambda: self._nudge("R", 1)),
        ])
        self.menubar.add_menu("视图(V)", [
            ("成片预览\tP", lambda: self._toggle_mode("pair")),
            ("检查边缘 100%\tE", lambda: self._toggle_mode("edge")),
            ("放大当前线\tF", self._focus_line),
            None,
            ("适应窗口\t0", self.do_fit),
            ("实际像素 100%\t1", lambda: self.viewer.zoom_to(1.0)),
            ("放大\t+", lambda: self.viewer.zoom_step(1)),
            ("缩小\t-", lambda: self.viewer.zoom_step(-1)),
            None,
            ("上一张\t↑", self.prev_image),
            ("下一张\t↓", self.next_image),
            ("下一张待审", self.next_pending),
        ])
        self.menubar.add_menu("工具(T)", [
            ("确认并下一张\t回车", self.confirm_current),
            ("导出已审\tCtrl+E", self.export_reviewed),
            ("导出本张", self.export_current),
            None,
            ("全部标记为已审", self.mark_all),
            ("清除已审标记", self.clear_all),
            None,
            ("检查输出目录权限…", self.diag_outdir),
        ])
        self.menubar.add_menu("帮助(H)", [
            ("使用说明", self.show_help),
            ("关于…", self.show_about),
        ])

        tk.Frame(rootf, bg=SHADOW, height=1).pack(fill="x", side="top")
        tk.Frame(rootf, bg=LIGHT, height=1).pack(fill="x", side="top")

        # 状态栏先占位（先 pack 底部，避免被中间区域挤掉）
        self._build_status(rootf)

        body = tk.Frame(rootf, bg=FACE, bd=0, highlightthickness=0)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, minsize=px(304))
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(2, minsize=px(342))
        body.grid_rowconfigure(0, weight=1)
        self._build_left(body)
        self._build_center(body)
        self._build_right(body)

        self.set_format(self.fmt, save=False)
        self.chk_verify.set_checked(self.verify)
        self.chk_overwrite.set_checked(self.overwrite)
        self.root.bind("<Control-o>", lambda e: self.open_folder())
        self.root.bind("<Control-e>", lambda e: self.export_reviewed())
        self.root.bind("<F5>", lambda e: self.detect_all())
        self.root.bind("<F6>", lambda e: self.detect_current())
        self.root.bind("<Return>", self._on_enter)
        self.root.bind("<Control-z>", lambda e: self._shortcut(self.undo))
        self.root.bind("<Control-y>", lambda e: self._shortcut(self.redo))
        self.root.bind("<Control-Left>", lambda e: self._shortcut(lambda: self._shift_pair(-1)))
        self.root.bind("<Control-Right>", lambda e: self._shortcut(lambda: self._shift_pair(1)))
        self.root.bind("<p>", lambda e: self._shortcut(lambda: self._toggle_mode("pair")))
        self.root.bind("<e>", lambda e: self._shortcut(lambda: self._toggle_mode("edge")))
        self.root.bind("<d>", lambda e: self._shortcut(self._toggle_discard))
        self.root.bind("<f>", lambda e: self._shortcut(self._focus_line))
        self.root.bind("<Escape>", lambda e: self._shortcut(lambda: self.viewer.set_mode("original")))
        self.root.bind("<F7>", lambda e: self.refine_current())
        self.root.bind("<Shift-F7>", lambda e: self.refine_current(both=True))
        self.root.bind("<Left>", lambda e: self._key_nudge(-1, False))
        self.root.bind("<Right>", lambda e: self._key_nudge(1, False))
        self.root.bind("<Shift-Left>", lambda e: self._key_nudge(-1, True))
        self.root.bind("<Shift-Right>", lambda e: self._key_nudge(1, True))
        self.root.bind("<Up>", lambda e: self._shortcut(self.prev_image))
        self.root.bind("<Down>", lambda e: self._shortcut(self.next_image))
        self.root.bind("<Tab>", self._on_tab)
        self.root.bind("<plus>", lambda e: self._shortcut(lambda: self.viewer.zoom_step(1)))
        self.root.bind("<equal>", lambda e: self._shortcut(lambda: self.viewer.zoom_step(1)))
        self.root.bind("<minus>", lambda e: self._shortcut(lambda: self.viewer.zoom_step(-1)))
        self.root.bind("<Key-0>", lambda e: self._shortcut(self.do_fit))
        self.root.bind("<Key-1>", lambda e: self._shortcut(lambda: self.viewer.zoom_to(1.0)))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 无边框窗口：拖动标题栏之外的地方不移动，保持普通窗口行为

    def _build_left(self, parent) -> None:
        left = tk.Frame(parent, bg=FACE, width=px(304), bd=0, highlightthickness=0)
        self.left = left
        left.grid(row=0, column=0, sticky="nsew")
        left.pack_propagate(False)
        tk.Frame(left, bg=SHADOW, width=1).pack(side="right", fill="y")
        tk.Frame(left, bg=LIGHT, width=1).pack(side="right", fill="y")

        load = tk.Frame(left, bg=FACE)
        load.pack(fill="x", padx=px(10), pady=(px(10), px(12)))
        self.btn_import, self.btn_add = self._paired_buttons(
            load, ("导入文件夹…", self.open_folder), ("添加文件…", self.add_files), height=32)
        head = tk.Frame(left, bg=FACE)
        head.pack(fill="x", padx=px(10), pady=(0, px(8)))
        Label98(head, "文件列表", font=UI_FONT_BOLD).pack(side="left")
        self.count_lbl = Label98(head, "共 0 张", fg="#424242")
        self.count_lbl.pack(side="right")
        frow = tk.Frame(left, bg=FACE)
        frow.pack(fill="x", padx=px(10), pady=(0, px(6)))
        self.filter_btns = {}
        for i, (key, label, width) in enumerate((("all", "全部", 54), ("pending", "待审", 54),
                                                ("low", "需复核", 86), ("reviewed", "已审", 54))):
            frow.grid_columnconfigure(i, weight=1)
            b = Button98(frow, label, lambda k=key: self.set_filter(k), width=width, height=26)
            b.show_check = False
            b.grid(row=0, column=i, sticky="ew")
            self.filter_btns[key] = b
        self.filter_btns["all"].set_down(True)
        foot = tk.Frame(left, bg=FACE, height=px(58))
        foot.pack(side="bottom", fill="x", padx=px(10))
        foot.pack_propagate(False)
        status = tk.Frame(foot, bg=FACE)
        status.pack(fill="x", pady=(px(10), px(5)))
        self.review_lbl = Label98(status, "", font=UI_FONT_BOLD)
        self.review_lbl.pack(side="left")
        self.need_lbl = Label98(status, "", fg="#404040")
        self.need_lbl.pack(side="right")
        self.prog_review = Progress98(foot, width=266, height=14)
        self.prog_review.pack(fill="x")
        wrap = tk.Frame(left, bg=FACE)
        wrap.pack(fill="both", expand=True, padx=(px(10), px(8)), pady=(px(2), 0))
        self.list_canvas = tk.Canvas(wrap, bg=FIELD, bd=0, highlightthickness=0,
                                     yscrollincrement=self._row_h, takefocus=1)
        self.list_vsb = tk.Scrollbar(wrap, orient="vertical",
                                     command=self.list_canvas.yview,
                                     width=px(16), bd=1, relief="raised")
        self.list_canvas.configure(yscrollcommand=self._on_list_scroll)
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.list_canvas.grid(row=0, column=0, sticky="nsew")
        self.list_vsb.grid(row=0, column=1, sticky="ns")
        self.list_canvas.bind("<Button-1>", self._on_list_click)
        self.list_canvas.bind("<Double-Button-1>", self._on_list_double)
        self.list_canvas.bind("<MouseWheel>", self._on_list_wheel)
        self.list_canvas.bind("<Configure>", lambda e: self._draw_rows())
        self._empty_hint = tk.Label(left, text="暂无照片",
                                    bg=FIELD, fg=SHADOW, justify="center", font=UI_FONT)
        self._empty_hint.place(relx=0.5, rely=0.34, anchor="center")

    # ------------------------------------------------------------ 中：审阅
    def _build_center(self, parent):
        self.center = center = tk.Frame(parent, bg=FACE)
        center.grid(row=0, column=1, sticky="nsew")
        center.grid_propagate(False)
        center.grid_columnconfigure(0, weight=1)
        center.grid_rowconfigure(2, weight=1)

        head = tk.Frame(center, bg=FACE, height=px(34))
        head.grid(row=0, column=0, sticky="ew", padx=px(10), pady=(px(5), 0))
        head.pack_propagate(False)
        self.pos_lbl = Label98(head, "", fg="#424242")
        self.pos_lbl.pack(side="right")
        self.file_lbl = Label98(head, "请选择扫描图", font=UI_FONT_BOLD, anchor="w")
        self.file_lbl.pack(side="left", fill="x", expand=True)

        bar = tk.Frame(center, bg=FACE, height=px(38))
        bar.grid(row=1, column=0, sticky="ew", padx=px(10))
        bar.pack_propagate(False)
        self.mode_btns = {}
        for key, label in (("original", "原图调线"), ("edge", "边缘检查"), ("pair", "成片预览")):
            btn = Button98(bar, label, lambda k=key: self.viewer.set_mode(k), width=102, height=28)
            btn.show_check = False
            btn.pack(side="left")
            self.mode_btns[key] = btn
        self.mode_btns["original"].set_down(True)

        self.zoom_bar = tk.Frame(bar, bg=FACE)
        self.zoom_bar.pack(side="right")
        self.btn_zoom_fit = Button98(self.zoom_bar, "适应窗口", self.do_fit, width=82, height=26)
        self.btn_zoom_fit.pack(side="left")
        self.btn_zoom_1 = Button98(self.zoom_bar, "100%", lambda: self.viewer.zoom_to(1.0),
                                   width=66, height=26)
        self.btn_zoom_1.pack(side="left", padx=(px(4), 0))
        self.btn_discard = Button98(bar, "对照裁掉区  D", self._toggle_discard, width=148, height=26)
        self.pair_info = Label98(bar, "A、B 两张图按相同比例显示", fg="#424242", font=SMALL_FONT)

        holder = Bevel(center, "sunken", 2, bg=FACE, pad=2)
        holder.grid(row=2, column=0, sticky="nsew", padx=px(10))
        holder.body.configure(bg=w98.DARK)
        self.viewer = viewer.Viewer(holder.body, on_change=self._on_lines_changed,
                                    on_status=self._on_viewer_status,
                                    on_zoom=lambda z: self._update_zoom_label(),
                                    on_active=self._sync_active, on_mode=self._sync_mode)
        self.viewer.pack(fill="both", expand=True)

        nav = tk.Frame(center, bg=FACE, height=px(58))
        nav.grid(row=3, column=0, sticky="ew", padx=px(10))
        nav.pack_propagate(False)
        self.btn_prev = Button98(nav, "‹ 上一张", self.prev_image, width=96, height=32)
        self.btn_prev.pack(side="left")
        self.btn_next = Button98(nav, "下一张 ›", self.next_image, width=96, height=32)
        self.btn_next.pack(side="left", padx=(px(5), 0))
        self.btn_confirm = Button98(nav, "确认并下一张", self.confirm_current,
                                    width=172, height=34, font=UI_FONT_BOLD, bg=NAVY, fg=WHITE)
        self.btn_confirm.pack(side="right")
        self.btn_unreview = Button98(nav, "取消已审", self.unreview_current, width=100, height=32)
        self.review_state = Label98(nav, "", fg="#414141")
        self.review_state.pack(side="left", padx=px(15))

    @staticmethod
    def _row(parent, bottom=8):
        row = tk.Frame(parent, bg=FACE)
        row.pack(fill="x", pady=(0, px(bottom)))
        return row

    @staticmethod
    def _paired_buttons(parent, first, second, height=28):
        parent.grid_columnconfigure((0, 1), weight=1, uniform="pair")
        buttons = []
        for index, (label, command) in enumerate((first, second)):
            button = Button98(parent, label, command, height=height)
            button.grid(row=0, column=index, padx=(px(3), 0) if index else (0, px(3)), sticky="ew")
            buttons.append(button)
        return buttons

    def _group(self, parent, title, builder, padding=(8, 21, 8, 8)):
        """Group98 内部用 place 布局、自身不会撑高，这里按内容量出高度再固定。"""
        g = Group98(parent, title, padding=padding)
        builder(g.body)
        g.update_idletasks()
        pad = tuple(px(v) for v in padding)
        g.configure(height=g.body.winfo_reqheight() + pad[1] + pad[3] + px(6))
        g.pack_propagate(False)
        g.pack(fill="x", padx=px(8), pady=(px(6), 0))
        return g

    def _build_right(self, parent):
        self.right = right = tk.Frame(parent, bg=FACE, width=px(342))
        right.grid(row=0, column=2, sticky="nsew")
        right.pack_propagate(False)
        tk.Frame(right, bg=SHADOW, width=1).pack(side="left", fill="y")
        tk.Frame(right, bg=LIGHT, width=1).pack(side="left", fill="y")

        footer = tk.Frame(right, bg=FACE)
        footer.pack(side="bottom", fill="x", padx=px(10), pady=(px(3), px(12)))
        self.export_lbl = Label98(footer, "", fg="#484848", font=SMALL_FONT, anchor="w", height=1)
        self.export_lbl.pack(fill="x", pady=(0, px(4)))
        actions = self._row(footer, bottom=0)
        self.btn_export_one = Button98(actions, "导出本张", self.export_current, width=108, height=34)
        self.btn_export_one.pack(side="left", padx=(0, px(8)))
        self.btn_export = Button98(actions, "导出已审", self.export_reviewed, height=34, font=UI_FONT_BOLD)
        self.btn_export.pack(side="left", fill="x", expand=True)

        self.sidebar = w98.ScrollFrame(right)
        self.sidebar.pack(fill="both", expand=True)
        inner = self.sidebar.inner
        self._group(inner, "裁切位置", self._build_position_group, (12, 26, 12, 9))
        output = self._group(inner, "导出设置", self._build_format_group, (12, 26, 12, 9))
        output.pack_configure(side="bottom", pady=(px(12), px(2)))
        self.loupe = Loupe(inner, self.viewer, self._can_edit)
        self.loupe.pack(fill="both", expand=True, padx=px(10), pady=(px(6), 0))

    def _build_position_group(self, f):
        self.line_btns = {}
        self.line_inputs = {}
        for key, label, color in (("L", "左线  L", "#c32222"), ("R", "右线  R", "#007487")):
            row = self._row(f)
            tk.Frame(row, bg=color, width=px(5), height=px(26)).pack(side="left")
            btn = Button98(row, label, lambda k=key: self.set_active_line(k), width=76, height=28)
            btn.show_check = False
            btn.pack(side="left", padx=(0, px(9)))
            self.line_btns[key] = btn
            minus = Button98(row, "－", lambda k=key: self._nudge(k, -1), width=32, height=28)
            minus.pack(side="left")
            field = Entry98(row, width=9, justify="center")
            field.pack(side="left", padx=px(3))
            field.bind_entry("<Return>", lambda e, k=key: self._commit_entry(k, True))
            field.bind_entry("<FocusOut>", lambda e, k=key: self._commit_entry(k))
            field.bind_entry("<Escape>", self._cancel_entry)
            plus = Button98(row, "＋", lambda k=key: self._nudge(k, 1), width=32, height=28)
            plus.pack(side="left")
            self.line_inputs[key] = (minus, field, plus)
            Label98(row, "px", fg="#404040", font=SMALL_FONT).pack(side="left", padx=px(5))
        self.ent_l, self.ent_r = [self.line_inputs[k][1] for k in ("L", "R")]
        self.line_btns["L"].set_down(True)
        self.gap_lbl = Label98(f, "黑边 —", fg="#404040", anchor="w")
        self.gap_lbl.pack(fill="x", pady=(px(4), px(5)))
        self.size_lbl = Label98(f, "", anchor="w", font=SMALL_FONT, fg="#404040")
        self.size_lbl.pack(fill="x", pady=(0, px(12)))
        self.btn_detect, self.btn_refine = self._paired_buttons(
            self._row(f, 6), ("重新检测", self.detect_current),
            ("精修两条线", lambda: self.refine_current(both=True)))
        self.btn_undo, self.btn_redo = self._paired_buttons(
            self._row(f, 8), ("撤销调线", self.undo), ("重做调线", self.redo))
        self.note_lbl = Label98(f, "", anchor="w", height=3, justify="left",
                                wraplength=px(264), font=UI_FONT)
        self.note_lbl.pack(fill="x")
        Label98(f, "← → 微调    Tab 换线    F7 吸附当前线", fg="#444444",
                font=SMALL_FONT, anchor="w").pack(fill="x", pady=(px(6), 0))

    def _build_format_group(self, f):
        row = self._row(f, 5)
        self.fmt_btns = {}
        for i, (key, label) in enumerate(FORMATS):
            row.grid_columnconfigure(i, weight=1, uniform="fmt")
            b = Button98(row, key, lambda k=key: self.set_format(k), height=26)
            b.show_check = False
            b.grid(row=0, column=i, sticky="ew")
            self.fmt_btns[key] = b
        self.fmt_desc = Label98(f, "", fg="#404040", font=SMALL_FONT, anchor="w")
        self.fmt_desc.pack(fill="x", pady=(px(3), px(10)))
        self.chk_verify = CheckBox98(f, "导出后逐像素校验", True, command=self._on_verify)
        self.chk_verify.pack(fill="x")
        self.chk_overwrite = CheckBox98(f, "覆盖同名文件", True, command=self._on_overwrite)
        self.chk_overwrite.pack(fill="x", pady=(px(5), px(12)))
        tk.Frame(f, bg=SHADOW, height=1).pack(fill="x")
        tk.Frame(f, bg=LIGHT, height=1).pack(fill="x")
        Label98(f, "保存到", anchor="w").pack(fill="x", pady=(px(12), px(3)))
        self.outdir_lbl = Label98(f, "", fg="#404040", font=SMALL_FONT, height=2,
                                  wraplength=px(268), justify="left", anchor="w")
        self.outdir_lbl.pack(fill="x", pady=(0, px(6)))
        self._paired_buttons(self._row(f, 0), ("更改目录…", self.pick_outdir),
                             ("打开目录", self.open_outdir), height=26)

    # ------------------------------------------------------------ 状态栏
    def _build_status(self, rootf) -> None:
        bar = tk.Frame(rootf, bg=FACE, height=px(24), bd=0, highlightthickness=0)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        tk.Frame(bar, bg=SHADOW, height=1).pack(fill="x", side="top")
        row = tk.Frame(bar, bg=FACE)
        row.pack(fill="both", expand=True, padx=px(3), pady=(px(1), px(2)))

        def panel(text="", width=0, side="left"):
            holder = tk.Frame(row, bg=SHADOW)
            holder.pack(side=side, fill="both" if not width else "y", expand=not width, padx=(px(1), 0), pady=px(1))
            lbl = tk.Label(holder, text=text, bg=FACE, fg=TEXT, font=UI_FONT,
                           anchor="w", padx=px(4), height=1)
            if width:
                lbl.configure(width=width)
            lbl.pack(fill="both", expand=True, padx=(0, px(1)), pady=(0, px(1)))
            return lbl

        holder = tk.Frame(row, bg=SHADOW)
        holder.pack(side="right", fill="y", padx=(px(1), px(1)), pady=px(1))
        self.progress = Progress98(holder, width=120, height=15)
        self.progress.pack(padx=px(1), pady=px(1))
        self.sb_zoom = panel("缩放 —", 12, "right")
        self.sb_lines = panel("L —  R —", 18, "right")
        self.sb_file = panel("—", 12, "right")
        self.sb_msg = panel("就绪")
