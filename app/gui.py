# -*- coding: utf-8 -*-
"""QQ音乐解密助手 —— 图形界面（customtkinter）。

界面流程：选择/拖入文件 → 设置输出 → 开始解密 → 进度与日志 → 汇总。
工作线程跑 batch.run_batch，通过 queue 与 UI 线程通信。

视觉体系见 theme.py（暖白纸感底 + 陶土橙主色 + 细描边卡片）。
所有颜色以 (浅色, 深色) 二元组交给 customtkinter，切换外观模式即时生效。
"""

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

import batch
import settings
import theme as T

APP_NAME = 'QQ音乐解密助手'
APP_VERSION = '1.4.1'

# 字体统一从 theme 取（此处不再重复定义别名，避免死常量）
STATUS_TEXT = {
    'ok': '成功',
    'warn': '成功(警告)',
    'skip': '跳过',
    'needkey': '缺密钥',
    'fail': '失败',
}


# 基类：尝试混入 tkinterdnd2 的 DnDWrapper（提供 drop_target_register 等方法）
try:
    from tkinterdnd2 import TkinterDnD as _TkDnD
    _Base = type('_Base', (_TkDnD.DnDWrapper, ctk.CTk), {})
except Exception:
    _Base = ctk.CTk


class App(_Base):
    def __init__(self, initial_inputs=None):
        super().__init__()
        self._settings = settings.load()
        ctk.set_appearance_mode(self._settings['appearance'])
        ctk.set_default_color_theme('blue')

        # 尽早把 tkdnd 扩展加载进本窗口的 Tcl 解释器
        self.TkdndVersion = None
        try:
            self.TkdndVersion = _TkDnD._require(self)
        except Exception:
            pass

        self.title(APP_NAME)
        self._apply_window_icon()
        self.geometry(self._settings.get('geometry') or '900x920')
        self.minsize(840, 800)
        self.configure(fg_color=T.c('bg'))

        self.inputs = []          # 待处理文件/目录
        self.worker = None
        self.cancel_event = threading.Event()
        self.ui_queue = queue.Queue()
        self._count_gen = 0       # 目录统计代数：防止慢统计结果覆盖新输入的显示
        self._last_results = []   # 上批结果（供"重试失败项"）
        self._last_out_dir = None # 上批输出目录（供"打开输出目录"）
        self._overall_step = 0.0  # 单个文件在总进度中的占比
        self._file_fracs = {}     # 并发时各文件的内部进度（按序号）
        self._session_log = None
        try:
            log_dir = os.path.join(os.environ.get('LOCALAPPDATA')
                                   or os.path.expanduser('~'), 'QQMusicDecryptor')
            os.makedirs(log_dir, exist_ok=True)
            self._session_log = open(os.path.join(log_dir, 'gui_last_run.log'),
                                     'w', encoding='utf-8')
        except OSError:
            pass

        self._build_ui()
        self._restore_settings()
        self._setup_dragdrop()
        self.after(100, self._poll_queue)

        if initial_inputs:
            self.add_inputs(initial_inputs)
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    # ------------------------------------------------------------ 样式构件

    def _apply_window_icon(self):
        """标题栏图标：打包后读 _MEIPASS，源码运行回退 assets/ 与根目录。"""
        candidates = []
        base = getattr(sys, '_MEIPASS', None)   # PyInstaller 解包目录
        if base:
            candidates.append(os.path.join(base, 'app.ico'))
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(here)
        candidates += [
            os.path.join(here, 'app.ico'),
            os.path.join(root, 'assets', 'app.ico'),
            os.path.join(root, 'app.ico'),
        ]
        for path in candidates:
            if os.path.isfile(path):
                try:
                    self.iconbitmap(path)
                    return
                except Exception:
                    continue
        # 兜底：用 PhotoImage 画一个同色方块，避免默认 Tk 羽毛图标
        try:
            size = 32
            img = tk.PhotoImage(width=size, height=size)
            img.put(T.solid('accent'), to=(0, 0, size, size))
            self.iconphoto(True, img)
            self._icon_ref = img   # 防止被 GC
        except Exception:
            pass

    def _card(self, parent):
        """标准卡片：暖白面 + 细描边 + 大圆角（无重阴影，靠明度分层）。"""
        return ctk.CTkFrame(parent, fg_color=T.c('surface'),
                            corner_radius=T.R_CARD, border_width=1,
                            border_color=T.c('border'))

    def _section(self, parent, step, title, hint=''):
        """卡片标题行：数字徽标 + 标题 + 可选说明。"""
        row = ctk.CTkFrame(parent, fg_color='transparent')
        ctk.CTkLabel(row, text=str(step), font=T.FONT_TINY,
                     width=22, height=22, corner_radius=11,
                     fg_color=T.c('accent_soft'), text_color=T.c('accent')
                     ).pack(side='left')
        ctk.CTkLabel(row, text=title, font=T.FONT_SECTION,
                     text_color=T.c('text'), anchor='w'
                     ).pack(side='left', padx=(T.SP_SM, 0))
        if hint:
            ctk.CTkLabel(row, text=hint, font=T.FONT_TINY,
                         text_color=T.c('text_muted'), anchor='w'
                         ).pack(side='left', padx=(T.SP_SM, 0), pady=(2, 0))
        return row

    def _primary_btn(self, parent, text, command, width=160, height=42):
        return ctk.CTkButton(
            parent, text=text, command=command, font=T.FONT_BTN,
            width=width, height=height, corner_radius=T.R_CTRL,
            fg_color=T.c('accent'), hover_color=T.c('accent_hover'),
            text_color=T.c('accent_text'), border_width=0)

    def _ghost_btn(self, parent, text, command, width=96, height=30,
                   danger=False):
        return ctk.CTkButton(
            parent, text=text, command=command, font=T.FONT_SMALL,
            width=width, height=height, corner_radius=T.R_SMALL,
            fg_color='transparent',
            hover_color=T.c('surface_alt'),
            border_width=1, border_color=T.c('border_strong'),
            text_color=T.c('danger') if danger else T.c('text_secondary'))

    def _check(self, parent, text, **kw):
        return ctk.CTkCheckBox(
            parent, text=text, font=T.FONT_SMALL, corner_radius=4,
            checkbox_width=18, checkbox_height=18,
            fg_color=T.c('accent'), hover_color=T.c('accent_hover'),
            border_color=T.c('border_strong'), text_color=T.c('text_secondary'),
            **kw)

    def _entry(self, parent, **kw):
        kw.setdefault('placeholder_text', '')
        return ctk.CTkEntry(
            parent, font=T.FONT_SMALL, height=34, corner_radius=T.R_CTRL,
            fg_color=T.c('surface_alt'), border_width=1,
            border_color=T.c('border'), text_color=T.c('text'),
            placeholder_text_color=T.c('text_muted'), **kw)

    # ------------------------------------------------------------ UI 构建

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)

        # ---- 页头：品牌块 + 标题 + 副标题 + 主题切换 ----
        head = ctk.CTkFrame(self, fg_color='transparent')
        head.grid(row=0, column=0, sticky='ew',
                  padx=T.SP_XXL, pady=(T.SP_XL, T.SP_MD))

        brand = ctk.CTkFrame(head, fg_color='transparent')
        brand.pack(side='left')
        ctk.CTkLabel(brand, text='♪', font=(T.FAMILY, 20, 'bold'),
                     width=42, height=42, corner_radius=12,
                     fg_color=T.c('accent_soft'), text_color=T.c('accent')
                     ).pack(side='left')
        titles = ctk.CTkFrame(brand, fg_color='transparent')
        titles.pack(side='left', padx=(T.SP_MD, 0))
        title_row = ctk.CTkFrame(titles, fg_color='transparent')
        title_row.pack(anchor='w')
        ctk.CTkLabel(title_row, text=APP_NAME, font=T.FONT_TITLE,
                     text_color=T.c('text')).pack(side='left')
        ctk.CTkLabel(title_row, text='v' + APP_VERSION, font=T.FONT_TINY,
                     text_color=T.c('text_muted')
                     ).pack(side='left', padx=(T.SP_SM, 0), pady=(6, 0))
        ctk.CTkLabel(titles,
                     text='QQ音乐加密文件无损还原 · 不重编码 · 标签封面原样保留',
                     font=T.FONT_SMALL, text_color=T.c('text_muted'),
                     anchor='w').pack(anchor='w')

        self.theme_btn = self._ghost_btn(head, '深色模式', self._toggle_theme,
                                         width=84, height=30)
        self.theme_btn.pack(side='right')

        # 关于 / 许可入口：放在标题栏右侧与主题切换并排（GPL-3.0 要求可查
        # 许可与源码；此处是最直观的固定入口，不占主界面功能空间）
        self.about_btn = self._ghost_btn(head, '关于', self._show_about,
                                         width=64, height=30)
        self.about_btn.pack(side='right', padx=(0, T.SP_SM))

        # ---- ① 音乐文件 ----
        box1 = self._card(self)
        box1.grid(row=1, column=0, sticky='nsew',
                  padx=T.SP_XXL, pady=(0, T.SP_MD))
        box1.grid_columnconfigure(0, weight=1)
        box1.grid_rowconfigure(1, weight=1, minsize=110)
        self.grid_rowconfigure(1, weight=3)

        sec1 = self._section(box1, 1, '音乐文件')
        sec1.grid(row=0, column=0, sticky='ew',
                  padx=T.SP_LG, pady=(T.SP_MD, T.SP_SM))
        self.count_label = ctk.CTkLabel(sec1, text='已选 0 项', font=T.FONT_SMALL,
                                        text_color=T.c('text_muted'))
        self.count_label.pack(side='right')

        self.file_list = ctk.CTkTextbox(
            box1, font=T.FONT_SMALL, wrap='none', corner_radius=T.R_CTRL,
            fg_color=T.c('surface_sunken'), border_width=1,
            border_color=T.c('border'), text_color=T.c('text_secondary'),
            scrollbar_button_color=T.c('scrollbar'),
            scrollbar_button_hover_color=T.c('scrollbar_hover'))
        self.file_list.grid(row=1, column=0, sticky='nsew',
                            padx=T.SP_LG, pady=(0, T.SP_SM))
        self.file_list.insert('0.0', '    将文件或文件夹拖到本窗口，或用下面的按钮选择…\n')
        self.file_list.configure(state='disabled')

        btns = ctk.CTkFrame(box1, fg_color='transparent')
        btns.grid(row=2, column=0, sticky='ew',
                  padx=T.SP_LG, pady=(0, T.SP_MD))
        ctk.CTkButton(btns, text='选择文件夹', font=T.FONT_SMALL,
                      width=110, height=32, corner_radius=T.R_SMALL,
                      fg_color=T.c('surface_alt'),
                      hover_color=T.c('border'),
                      border_width=1, border_color=T.c('border'),
                      text_color=T.c('text'),
                      command=self._pick_dir).pack(side='left', padx=(0, T.SP_SM))
        ctk.CTkButton(btns, text='选择文件', font=T.FONT_SMALL,
                      width=110, height=32, corner_radius=T.R_SMALL,
                      fg_color=T.c('surface_alt'),
                      hover_color=T.c('border'),
                      border_width=1, border_color=T.c('border'),
                      text_color=T.c('text'),
                      command=self._pick_files).pack(side='left', padx=(0, T.SP_SM))
        self._ghost_btn(btns, '清空', self._clear_files, width=72, height=32
                        ).pack(side='left')

        # ---- ② 输出设置 ----
        box2 = self._card(self)
        box2.grid(row=2, column=0, sticky='ew',
                  padx=T.SP_XXL, pady=(0, T.SP_MD))
        box2.grid_columnconfigure(0, weight=1)

        self._section(box2, 2, '输出设置').grid(
            row=0, column=0, sticky='ew', padx=T.SP_LG,
            pady=(T.SP_MD, T.SP_SM))

        self.out_mode = tk.StringVar(value='source')
        ctk.CTkRadioButton(box2, text='输出到源文件所在文件夹',
                           variable=self.out_mode, value='source',
                           font=T.FONT_BODY, radiobutton_width=18,
                           radiobutton_height=18, border_width_unchecked=1,
                           fg_color=T.c('accent'), hover_color=T.c('accent_hover'),
                           border_color=T.c('border_strong'),
                           text_color=T.c('text_secondary'),
                           command=self._out_mode_changed
                           ).grid(row=1, column=0, sticky='w',
                                  padx=T.SP_LG + 2, pady=(0, T.SP_XS))

        row_out = ctk.CTkFrame(box2, fg_color='transparent')
        row_out.grid(row=2, column=0, sticky='ew', padx=T.SP_LG, pady=(0, T.SP_SM))
        ctk.CTkRadioButton(row_out, text='指定文件夹', variable=self.out_mode,
                           value='custom', font=T.FONT_BODY,
                           radiobutton_width=18, radiobutton_height=18,
                           border_width_unchecked=1,
                           fg_color=T.c('accent'), hover_color=T.c('accent_hover'),
                           border_color=T.c('border_strong'),
                           text_color=T.c('text_secondary'),
                           command=self._out_mode_changed).pack(side='left')
        self.out_entry = self._entry(
            row_out, width=360, placeholder_text='选择或粘贴输出文件夹路径')
        self.out_entry.pack(side='left', padx=T.SP_SM, fill='x', expand=True)
        self._ghost_btn(row_out, '浏览', self._pick_outdir, width=64, height=32
                        ).pack(side='left')

        opts = ctk.CTkFrame(box2, fg_color=T.c('surface_alt'),
                            corner_radius=T.R_CTRL)
        opts.grid(row=3, column=0, sticky='ew',
                  padx=T.SP_LG, pady=(0, T.SP_MD))
        opts.grid_columnconfigure(0, weight=1)
        self.opt_fetch = self._check(
            opts, '自动获取密钥（musicex 新格式；需 QQ音乐客户端已登录，取到后缓存可离线）')
        self.opt_fetch.select()
        self.opt_fetch.grid(row=0, column=0, sticky='w',
                            padx=T.SP_MD, pady=(T.SP_MD, T.SP_XS))
        self.opt_lyrics = self._check(
            opts, '嵌入歌词（FLAC / OGG / MP3；优先同名 .lrc，其次在线取词）')
        self.opt_lyrics.select()
        self.opt_lyrics.grid(row=1, column=0, sticky='w',
                             padx=T.SP_MD, pady=T.SP_XS)
        self.opt_overwrite = self._check(
            opts, '覆盖已存在的输出文件（源文件始终保留不动）')
        self.opt_overwrite.grid(row=2, column=0, sticky='w',
                                padx=T.SP_MD, pady=(T.SP_XS, T.SP_MD))

        # ---- 高级选项（默认折叠）----
        adv_head = ctk.CTkFrame(box2, fg_color='transparent')
        adv_head.grid(row=4, column=0, sticky='ew',
                      padx=T.SP_LG, pady=(0, T.SP_SM))
        self.adv_open = tk.BooleanVar(value=False)
        self.adv_toggle = ctk.CTkCheckBox(
            adv_head, text='高级选项  ·  手动密钥 / 本机密钥库 / 并发',
            variable=self.adv_open, command=self._toggle_advanced,
            font=T.FONT_SMALL, corner_radius=4,
            checkbox_width=18, checkbox_height=18,
            fg_color=T.c('accent'), hover_color=T.c('accent_hover'),
            border_color=T.c('border_strong'), text_color=T.c('text_muted'))
        self.adv_toggle.pack(side='left')

        self.adv_frame = ctk.CTkFrame(box2, fg_color=T.c('surface_alt'),
                                      corner_radius=T.R_CTRL)
        self.adv_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self.adv_frame, text='手动 EKey', font=T.FONT_SMALL,
                     text_color=T.c('text_secondary'), anchor='w'
                     ).grid(row=0, column=0, sticky='w',
                            padx=(T.SP_MD, T.SP_SM), pady=(T.SP_MD, T.SP_XS))
        self.ekey_entry = self._entry(
            self.adv_frame, placeholder_text='粘贴该歌曲的 EKey（内嵌密钥优先，此项兜底）')
        self.ekey_entry.grid(row=0, column=1, columnspan=2, sticky='ew',
                             pady=(T.SP_MD, T.SP_XS), padx=(0, T.SP_MD))
        ctk.CTkLabel(self.adv_frame, text='密钥库', font=T.FONT_SMALL,
                     text_color=T.c('text_secondary'), anchor='w'
                     ).grid(row=1, column=0, sticky='w',
                            padx=(T.SP_MD, T.SP_SM), pady=T.SP_XS)
        self.db_entry = self._entry(
            self.adv_frame, placeholder_text='player_process_db 路径（安卓 / PC 密钥库）')
        self.db_entry.grid(row=1, column=1, sticky='ew',
                           pady=T.SP_XS, padx=(0, T.SP_SM))
        self._ghost_btn(self.adv_frame, '浏览', self._pick_key_db,
                        width=64, height=32
                        ).grid(row=1, column=2, padx=(0, T.SP_MD), pady=T.SP_XS)
        self.opt_tryall = self._check(
            self.adv_frame, '匹配不到时用库中全部密钥逐一试解（较慢）')
        self.opt_tryall.grid(row=2, column=0, columnspan=3, sticky='w',
                             padx=T.SP_MD, pady=T.SP_XS)
        row_jobs = ctk.CTkFrame(self.adv_frame, fg_color='transparent')
        row_jobs.grid(row=3, column=0, columnspan=3, sticky='w',
                      padx=T.SP_MD, pady=(T.SP_XS, T.SP_MD))
        ctk.CTkLabel(row_jobs, text='并发解密', font=T.FONT_SMALL,
                     text_color=T.c('text_secondary')).pack(side='left')
        self.jobs_var = tk.StringVar(value='1')
        ctk.CTkOptionMenu(row_jobs, variable=self.jobs_var, width=64, height=30,
                          values=['1', '2', '3', '4'], font=T.FONT_SMALL,
                          corner_radius=T.R_SMALL,
                          fg_color=T.c('surface'), button_color=T.c('surface'),
                          button_hover_color=T.c('border'),
                          text_color=T.c('text'),
                          dropdown_fg_color=T.c('surface'),
                          dropdown_hover_color=T.c('accent_soft'),
                          dropdown_text_color=T.c('text')
                          ).pack(side='left', padx=T.SP_SM)
        ctk.CTkLabel(row_jobs, text='个文件同时处理（机械硬盘建议 1）',
                     font=T.FONT_TINY, text_color=T.c('text_muted')
                     ).pack(side='left')

        # ---- ③ 执行 ----
        box3 = self._card(self)
        box3.grid(row=3, column=0, sticky='ew',
                  padx=T.SP_XXL, pady=(0, T.SP_MD))
        box3.grid_columnconfigure(4, weight=1)

        self.start_btn = self._primary_btn(box3, '开始解密', self._start,
                                           width=150, height=42)
        self.start_btn.grid(row=0, column=0, padx=(T.SP_LG, T.SP_SM),
                            pady=(T.SP_MD, T.SP_SM), sticky='w')
        self.cancel_btn = self._ghost_btn(box3, '取消', self._cancel,
                                          width=78, height=42)
        self.cancel_btn.configure(state='disabled')
        self.cancel_btn.grid(row=0, column=1, padx=(0, T.SP_SM),
                             pady=(T.SP_MD, T.SP_SM), sticky='w')
        self.retry_btn = self._ghost_btn(box3, '重试失败项', self._retry_failed,
                                         width=104, height=42)
        self.retry_btn.configure(state='disabled')
        self.retry_btn.grid(row=0, column=2, padx=(0, T.SP_SM),
                            pady=(T.SP_MD, T.SP_SM), sticky='w')
        self.open_dir_btn = self._ghost_btn(box3, '打开输出目录',
                                            self._open_out_dir,
                                            width=110, height=42)
        self.open_dir_btn.configure(state='disabled')
        self.open_dir_btn.grid(row=0, column=3, padx=(0, T.SP_MD),
                               pady=(T.SP_MD, T.SP_SM), sticky='w')

        self.stat_label = ctk.CTkLabel(box3, text='等待开始…', font=T.FONT_SMALL,
                                       text_color=T.c('text_secondary'), anchor='e')
        self.stat_label.grid(row=0, column=4, padx=(0, T.SP_LG),
                             pady=(T.SP_MD, T.SP_SM), sticky='e')

        self.progress = ctk.CTkProgressBar(
            box3, height=8, corner_radius=4,
            fg_color=T.c('track'), progress_color=T.c('accent'))
        self.progress.set(0)
        self.progress.grid(row=1, column=0, columnspan=5, sticky='ew',
                           padx=T.SP_LG, pady=(0, T.SP_XS))
        self.task_label = ctk.CTkLabel(box3, text='', font=T.FONT_TINY,
                                       text_color=T.c('text_muted'), anchor='w')
        self.task_label.grid(row=2, column=0, columnspan=5, sticky='ew',
                             padx=T.SP_LG, pady=(0, T.SP_MD))

        # ---- ④ 运行日志 ----
        box4 = self._card(self)
        box4.grid(row=4, column=0, sticky='nsew',
                  padx=T.SP_XXL, pady=(0, T.SP_XL))
        box4.grid_columnconfigure(0, weight=1)
        box4.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(4, weight=2)

        log_head = ctk.CTkFrame(box4, fg_color='transparent')
        log_head.grid(row=0, column=0, sticky='ew',
                      padx=T.SP_LG, pady=(T.SP_MD, T.SP_SM))
        ctk.CTkLabel(log_head, text='运行日志', font=T.FONT_SECTION,
                     text_color=T.c('text'), anchor='w').pack(side='left')
        self._ghost_btn(log_head, '清空', self._clear_log,
                        width=64, height=26).pack(side='right')

        self.log_box = ctk.CTkTextbox(
            box4, font=(T.FAMILY, 12), corner_radius=T.R_CTRL,
            fg_color=T.c('surface_sunken'), border_width=1,
            border_color=T.c('border'), text_color=T.c('text_secondary'),
            scrollbar_button_color=T.c('scrollbar'),
            scrollbar_button_hover_color=T.c('scrollbar_hover'))
        self.log_box.grid(row=1, column=0, sticky='nsew',
                          padx=T.SP_LG, pady=(0, T.SP_LG))
        self.log_box.configure(state='disabled')

    def _setup_dragdrop(self):
        """优先用 tkinterdnd2 支持窗口内拖放；不可用时提示拖到 exe 图标。"""
        self.drag_supported = False
        try:
            if getattr(self, 'TkdndVersion', None):
                from tkinterdnd2 import DND_FILES
                self.drop_target_register(DND_FILES)
                self.dnd_bind('<<Drop>>', self._on_drop)
                self.drag_supported = True
        except Exception:
            self.drag_supported = False
        self._log('提示：' + ('支持直接拖放文件/文件夹到本窗口。' if self.drag_supported
                              else '请把文件/文件夹拖到本程序图标上，或用按钮选择。'))

    # ------------------------------------------------------------ 输入管理

    def _on_drop(self, event):
        paths = self.tk.splitlist(event.data)
        self.add_inputs(list(paths))

    def add_inputs(self, paths):
        seen = {os.path.normcase(os.path.abspath(p)) for p in self.inputs}
        for p in paths:
            # 仅当整体被花括号包裹且内部无花括号时才剥除（tkdnd 对含空格
            # 路径的包裹约定）；避免误伤本身含 {} 的真实路径
            if p.startswith('{') and p.endswith('}') and '{' not in p[1:-1]:
                p = p[1:-1]
            if os.path.exists(p):
                key = os.path.normcase(os.path.abspath(p))
                if key not in seen:
                    seen.add(key)
                    self.inputs.append(p)
        self._refresh_list()

    def _clear_files(self):
        self.inputs = []
        self._refresh_list()

    def _refresh_list(self):
        self.file_list.configure(state='normal')
        self.file_list.delete('1.0', 'end')
        if not self.inputs:
            self.file_list.insert('0.0', '    将文件或文件夹拖到本窗口，或用下面的按钮选择…\n')
        else:
            for p in self.inputs:
                self.file_list.insert('end', '  ·  ' + p + '\n')
        self.file_list.configure(state='disabled')
        # 无论清空与否都推进统计代数：让在途的慢统计结果作废，
        # 防止"清空"后旧统计把"已选 0 项"覆盖回旧计数（N-1）
        self._count_gen += 1
        if not self.inputs:
            self.count_label.configure(text='已选 0 项')
            return
        # 目录统计放后台线程（os.walk 大目录/网络盘可能耗时），代数防串台
        gen = self._count_gen
        inputs = list(self.inputs)
        self.count_label.configure(text='已选 %d 项（统计中…）' % len(inputs))
        threading.Thread(target=self._count_worker,
                         args=(gen, inputs), daemon=True).start()

    def _count_worker(self, gen, inputs):
        try:
            n = len(batch.collect_files(inputs))
        except Exception:
            n = None
        self.ui_queue.put(('count', gen, n, len(inputs)))

    def _pick_dir(self):
        d = filedialog.askdirectory(title='选择音乐所在文件夹')
        if d:
            self.add_inputs([d])

    def _pick_files(self):
        fs = filedialog.askopenfilenames(
            title='选择加密音乐文件',
            filetypes=[('QQ音乐加密文件', '*.qmcflac *.qmc0 *.qmc2 *.qmc3 *.qmc4 *.qmc6 '
                        '*.qmc8 *.qmcogg *.mflac *.mflac0 *.mflach *.mgg *.mgg0 *.mgg1 '
                        '*.mggl *.mmp4 *.tkm *.bkc*'),
                       ('所有文件', '*.*')])
        if fs:
            self.add_inputs(list(fs))

    # ------------------------------------------------------------ 设置记忆 / 主题

    def _restore_settings(self):
        s = self._settings
        self._update_theme_btn()
        self.out_mode.set(s['out_mode'])
        if s['out_dir']:
            self.out_entry.insert(0, s['out_dir'])
        self._out_mode_changed()
        for cb, key in ((self.opt_fetch, 'auto_fetch'),
                        (self.opt_lyrics, 'embed_lyrics'),
                        (self.opt_overwrite, 'overwrite'),
                        (self.opt_tryall, 'try_all_keys')):
            (cb.select if s[key] else cb.deselect)()
        if s['key_db']:
            self.db_entry.insert(0, s['key_db'])
            self.adv_open.set(True)
            self._toggle_advanced()
        self.jobs_var.set(str(s['jobs']) if s['jobs'] in (1, 2, 3, 4) else '1')

    def _save_settings(self):
        settings.save({
            'appearance': ctk.get_appearance_mode().lower(),
            'out_mode': self.out_mode.get(),
            'out_dir': self.out_entry.get().strip(),
            'auto_fetch': self.opt_fetch.get() == 1,
            'embed_lyrics': self.opt_lyrics.get() == 1,
            'overwrite': self.opt_overwrite.get() == 1,
            'key_db': self.db_entry.get().strip(),
            'try_all_keys': self.opt_tryall.get() == 1,
            'jobs': int(self.jobs_var.get()),
            'geometry': self.geometry(),
        })

    def _toggle_theme(self):
        mode = 'light' if ctk.get_appearance_mode().lower() == 'dark' else 'dark'
        ctk.set_appearance_mode(mode)
        self._update_theme_btn()
        self._save_settings()

    def _update_theme_btn(self):
        # 纯文字标签：☀/☾ 等符号在 11px 下字形易误读（☀ 会看成音符）
        dark = ctk.get_appearance_mode().lower() == 'dark'
        self.theme_btn.configure(text='浅色模式' if dark else '深色模式')

    def _show_about(self):
        """关于 / 许可：版本、许可、源码、免责四要素（GPL-3.0 分发要求）。

        附「许可证全文 / 第三方声明」按钮，可读取打包内嵌或项目根目录的
        LICENSE、NOTICE.md，避免仅为查看许可而去找源码仓库。
        """
        win = ctk.CTkToplevel(self)
        win.title('关于 %s' % APP_NAME)
        win.geometry('560x480')
        win.transient(self)
        win.configure(fg_color=T.c('bg'))
        try:
            win.grab_set()
        except Exception:
            pass

        ctk.CTkLabel(win, text='%s  v%s' % (APP_NAME, APP_VERSION),
                     font=T.FONT_SECTION, text_color=T.c('text')
                     ).pack(anchor='w', padx=T.SP_XL, pady=(T.SP_XL, 0))
        ctk.CTkLabel(win,
                     text='QQ音乐加密文件无损还原（个人自用）\n'
                          '仅对个人已下载歌曲做格式转换，请勿传播解密后的文件。',
                     font=T.FONT_SMALL, text_color=T.c('text_secondary'),
                     justify='left').pack(anchor='w', padx=T.SP_XL,
                                          pady=(T.SP_SM, 0))

        text = ctk.CTkTextbox(
            win, font=T.FONT_SMALL, corner_radius=T.R_CTRL,
            fg_color=T.c('surface'), border_width=1,
            border_color=T.c('border'), text_color=T.c('text_secondary'),
            wrap='word', scrollbar_button_color=T.c('scrollbar'),
            scrollbar_button_hover_color=T.c('scrollbar_hover'))
        text.pack(fill='both', expand=True,
                  padx=T.SP_XL, pady=(T.SP_MD, T.SP_MD))
        text.insert('1.0',
                    '许可：GNU General Public License v3.0（GPL-3.0）\n\n'
                    '无担保：本程序按"现状"提供，不附带任何明示或暗示的担保，\n'
                    '包括但不限于适销性与特定用途适用性。使用本程序造成的\n'
                    '任何后果由使用者自行承担。\n\n'
                    '本程序收录了 GPL-3.0 许可的第三方代码（QMC 算法移植、\n'
                    '3DES 实现、musicex 取密钥方案等），因此组合作品整体\n'
                    '以 GPL-3.0 分发；完整源码随本程序一同提供。\n\n'
                    '第三方代码来源与许可明细见「第三方声明」。')
        text.configure(state='disabled')

        def show_doc(name):
            content = self._read_licence_doc(name)
            box = ctk.CTkToplevel(win)
            box.title(name)
            box.geometry('720x560')
            box.transient(win)
            t = ctk.CTkTextbox(box, font=T.FONT_SMALL,
                               fg_color=T.c('surface'), wrap='word',
                               text_color=T.c('text_secondary'))
            t.pack(fill='both', expand=True, padx=T.SP_MD, pady=T.SP_MD)
            t.insert('1.0', content)
            t.configure(state='disabled')

        btns = ctk.CTkFrame(win, fg_color='transparent')
        btns.pack(fill='x', padx=T.SP_XL, pady=(0, T.SP_XL))
        self._ghost_btn(btns, '许可证全文', lambda: show_doc('LICENSE'),
                        width=110).pack(side='left')
        self._ghost_btn(btns, '第三方声明', lambda: show_doc('NOTICE.md'),
                        width=110).pack(side='left', padx=(T.SP_SM, 0))
        self._ghost_btn(btns, '关闭', win.destroy,
                        width=80).pack(side='right')

    @staticmethod
    def _read_licence_doc(name):
        """读 LICENSE / NOTICE.md：优先打包内嵌(_MEIPASS)，回退项目根目录。"""
        candidates = []
        base = getattr(sys, '_MEIPASS', None)
        if base:
            candidates.append(os.path.join(base, name))
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidates += [os.path.join(root, name),
                       os.path.join(os.getcwd(), name)]
        for path in candidates:
            if os.path.isfile(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        return f.read()
                except OSError:
                    continue
        return ('未找到 %s 文件。\n\n'
                '本程序以 GPL-3.0 分发，完整许可与第三方声明随源码提供。' % name)

    def _toggle_advanced(self):
        if self.adv_open.get():
            self.adv_frame.grid(row=5, column=0, sticky='ew',
                                padx=T.SP_LG, pady=(0, T.SP_MD))
        else:
            self.adv_frame.grid_forget()

    def _pick_key_db(self):
        p = filedialog.askopenfilename(
            title='选择 QQ音乐密钥库（player_process_db）',
            filetypes=[('密钥库', 'player_process_db* *.db'), ('所有文件', '*.*')])
        if p:
            self.db_entry.delete(0, 'end')
            self.db_entry.insert(0, p)

    # ------------------------------------------------------------ 输出设置

    def _out_mode_changed(self):
        self.out_entry.configure(state='normal' if self.out_mode.get() == 'custom'
                                 else 'disabled')

    def _pick_outdir(self):
        d = filedialog.askdirectory(title='选择输出文件夹')
        if d:
            self.out_mode.set('custom')
            self._out_mode_changed()
            self.out_entry.delete(0, 'end')
            self.out_entry.insert(0, d)

    # ------------------------------------------------------------ 执行

    def _start(self, retry_paths=None):
        if self.worker and self.worker.is_alive():
            return
        inputs = retry_paths if retry_paths is not None else list(self.inputs)
        if not inputs:
            self._log('⚠ 请先添加音乐文件或文件夹')
            return

        if self.out_mode.get() == 'custom':
            out_dir = self.out_entry.get().strip()
            if not out_dir:
                self._log('⚠ 已选择"指定文件夹"但路径为空')
                return
            if not os.path.isdir(out_dir):
                try:
                    os.makedirs(out_dir, exist_ok=True)
                except OSError as e:
                    self._log('⚠ 输出目录不可用: %s' % e)
                    return
        else:
            out_dir = None  # batch 会用源文件所在目录

        key_db = self.db_entry.get().strip() or None
        if key_db and not os.path.isfile(key_db):
            self._log('⚠ 密钥库文件不存在: %s（已忽略）' % key_db)
            key_db = None
        manual_ekey = self.ekey_entry.get().strip() or None

        self._save_settings()
        self._file_fracs = {}
        self.cancel_event.clear()
        self.start_btn.configure(state='disabled')
        self.cancel_btn.configure(state='normal')
        self.retry_btn.configure(state='disabled')
        self.open_dir_btn.configure(state='disabled')
        self.progress.set(0)
        self.stat_label.configure(text='准备中…')
        self._log('—— 开始解密%s ——' % ('（重试 %d 项）' % len(inputs)
                                        if retry_paths is not None else ''))

        self.worker = threading.Thread(
            target=self._worker_main, args=(inputs, out_dir,
                                            self.opt_fetch.get() == 1,
                                            self.opt_overwrite.get() == 1,
                                            self.opt_lyrics.get() == 1,
                                            manual_ekey, key_db,
                                            self.opt_tryall.get() == 1,
                                            int(self.jobs_var.get())),
            daemon=True)
        self.worker.start()

    def _retry_failed(self):
        paths = [r['input'] for r in self._last_results
                 if r['status'] in ('fail', 'needkey') and os.path.exists(r['input'])]
        if not paths:
            self._log('没有可重试的失败项')
            return
        self._start(retry_paths=paths)

    def _open_out_dir(self):
        d = self._last_out_dir
        if d and os.path.isdir(d):
            os.startfile(d)  # noqa: S606 — 仅 Windows GUI
        else:
            self._log('输出目录不可用')

    def _worker_main(self, inputs, out_dir, auto_fetch, overwrite, embed_lyrics,
                     manual_ekey, key_db, try_all_keys, jobs):
        try:
            summary = batch.run_batch(
                inputs, out_dir, auto_fetch=auto_fetch, overwrite=overwrite,
                embed_lyrics=embed_lyrics,
                manual_ekey=manual_ekey, key_db=key_db, try_all_keys=try_all_keys,
                jobs=jobs,
                on_file_start=self._cb_file_start,
                on_progress=self._cb_progress,
                on_file_done=self._cb_file_done,
                cancel=self.cancel_event,
                log=self._cb_log)
            self.ui_queue.put(('done', summary))
        except Exception as e:
            self.ui_queue.put(('error', str(e)))

    def _cb_file_start(self, i, n, path):
        self.ui_queue.put(('start', i, n, os.path.basename(path)))

    def _cb_progress(self, done, total, idx):
        self.ui_queue.put(('prog', done, total, idx))

    def _cb_file_done(self, i, n, res):
        self.ui_queue.put(('filedone', i, n, res))

    def _cb_log(self, msg):
        self.ui_queue.put(('log', msg))

    def _cancel(self):
        self.cancel_event.set()
        self._log('… 正在取消（当前文件将在下一数据块处中止，未完成文件不留残片）')

    # ------------------------------------------------------------ UI 线程消费

    def _poll_queue(self):
        # finally 保证轮询永不中断：单个事件处理异常只记录，不影响后续事件
        try:
            while True:
                try:
                    item = self.ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_event(item)
                except Exception as e:
                    try:
                        self._log('界面事件处理异常: %r' % e)
                    except Exception:
                        pass
        finally:
            self.after(100, self._poll_queue)

    def _handle_event(self, item):
        kind = item[0]
        if kind == 'log':
            self._log(item[1])
        elif kind == 'start':
            _, i, n, name = item
            self.task_label.configure(text='(%d/%d)  %s' % (i + 1, n, name))
            self.stat_label.configure(text='正在解密…')
            self._overall_step = 1.0 / n if n else 0.0
            self._file_fracs[i] = 0.0
        elif kind == 'prog':
            _, done, total, idx = item
            self._file_fracs[idx] = done / total if total else 0
            self.progress.set(min(1.0, sum(self._file_fracs.values())
                                  * self._overall_step))
        elif kind == 'filedone':
            self._file_fracs[item[1]] = 1.0
            self.progress.set(min(1.0, sum(self._file_fracs.values())
                                  * self._overall_step))
            self._log_file_result(item[3])
        elif kind == 'count':
            _, gen, n_files, n_inputs = item
            if gen == self._count_gen:
                self.count_label.configure(
                    text='已选 %d 项（含 %d 个待解密文件）' % (n_inputs, n_files))
        elif kind == 'done':
            self._finish(item[1])
        elif kind == 'error':
            self._log('✖ 内部错误: %s' % item[1])
            self._finish({'total': 0, 'ok': 0, 'warn': 0, 'skip': 0,
                          'needkey': 0, 'fail': 0, 'results': []})

    def _log_file_result(self, res):
        mark = {'ok': '✔', 'warn': '✔', 'skip': '—', 'needkey': '🔑', 'fail': '✖'}
        line = '%s %s  %s' % (mark.get(res['status'], '?'), res['name'],
                              STATUS_TEXT.get(res['status'], res['status']))
        if res['status'] in ('ok', 'warn') and res['output']:
            line += ' → ' + os.path.basename(res['output'])
            if res['info']:
                line += '   [' + res['info'] + ']'
        elif res['err']:
            line += '   ' + res['err'].splitlines()[0]
        self._log(line)

    def _finish(self, summary):
        self.start_btn.configure(state='normal')
        self.cancel_btn.configure(state='disabled')
        self.progress.set(1 if summary['total'] else 0)
        ok = summary['ok'] + summary['warn']
        text = ('完成：%d 个文件 → 成功 %d · 需密钥 %d · 失败 %d'
                % (summary['total'], ok, summary['needkey'], summary['fail']))
        self.stat_label.configure(text=text)
        self.task_label.configure(text='')
        self._log('—— ' + text + ' ——')
        self._last_results = summary['results']
        n_retry = sum(1 for r in self._last_results
                      if r['status'] in ('fail', 'needkey'))
        self.retry_btn.configure(state='normal' if n_retry else 'disabled',
                                 text='重试失败项(%d)' % n_retry if n_retry
                                 else '重试失败项')
        outs = [os.path.dirname(r['output']) for r in self._last_results
                if r['output']]
        self._last_out_dir = outs[0] if outs else None
        self.open_dir_btn.configure(
            state='normal' if self._last_out_dir else 'disabled')
        for res in summary['results']:
            if res['status'] == 'needkey' and res['err']:
                self._log('🔑 %s：%s' % (res['name'], res['err']))

    # ------------------------------------------------------------ 杂项

    _LOG_MAX_LINES = 5000

    def _log(self, msg):
        self.log_box.configure(state='normal')
        self.log_box.insert('end', msg + '\n')
        # 长会话防无限增长：超限裁掉头部（日志文件仍完整保留）
        n_lines = int(self.log_box.index('end-1c').split('.')[0])
        if n_lines > self._LOG_MAX_LINES:
            self.log_box.delete('1.0', '%d.0' % (n_lines - self._LOG_MAX_LINES + 1))
        self.log_box.see('end')
        self.log_box.configure(state='disabled')
        if self._session_log is not None:
            try:
                self._session_log.write(msg + '\n')
                self._session_log.flush()
            except (OSError, ValueError):
                self._session_log = None

    def _clear_log(self):
        self.log_box.configure(state='normal')
        self.log_box.delete('1.0', 'end')
        self.log_box.configure(state='disabled')

    def _on_close(self):
        self.cancel_event.set()
        try:
            self._save_settings()
        except Exception:
            pass
        if self._session_log is not None:
            try:
                self._session_log.close()
            except OSError:
                pass
        self.destroy()


def run_gui(initial_inputs=None):
    app = App(initial_inputs)
    app.mainloop()


if __name__ == '__main__':
    run_gui(sys.argv[1:] if len(sys.argv) > 1 else None)
