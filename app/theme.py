# -*- coding: utf-8 -*-
"""暖白设计系统（Warm White Design System）。

定位：暖白纸感底色 + 陶土橙主色 + 柔和描边（不用重阴影）+ 8px 间距节奏。
所有界面颜色、圆角、字体统一从这里取，避免控件各自硬编码色值。

配色以 (浅色, 深色) 二元组返回，customtkinter 会按当前外观模式自动取用——
切换主题时无需重建界面，控件颜色即刻跟随。
"""

try:
    import customtkinter as ctk
    _HAS_CTK = True
except Exception:
    # 无 GUI 依赖环境（如仅有算法/批处理的 CI）：设计令牌与色板仍可取用，
    # 外观模式固定按浅色返回。界面构建本身另在 gui.py 中依赖真 ctk。
    _HAS_CTK = False

    class _CtkStub:
        @staticmethod
        def get_appearance_mode():
            return 'light'

    ctk = _CtkStub()

# ---------------------------------------------------------------- 字体
FAMILY = 'Microsoft YaHei UI'
FONT_TITLE = (FAMILY, 19, 'bold')
FONT_SECTION = (FAMILY, 14, 'bold')
FONT_BODY = (FAMILY, 13)
FONT_BTN = (FAMILY, 13, 'bold')
FONT_SMALL = (FAMILY, 11)
FONT_TINY = (FAMILY, 10)

# ---------------------------------------------------------------- 圆角
R_CARD = 16     # 卡片
R_CTRL = 10     # 按钮 / 输入框 / 文本区
R_SMALL = 8     # 徽标 / 小控件

# ---------------------------------------------------------------- 间距（8 基准）
SP_XS = 4
SP_SM = 8
SP_MD = 12
SP_LG = 16
SP_XL = 20
SP_XXL = 24

# ---------------------------------------------------------------- 色板
# 浅色（默认）：页面米白 → 卡片更亮，形成"纸面浮起"的层次；
# 描边用暖灰而非纯灰，避免冷调割裂。
LIGHT = {
    'bg': '#F7F2E9',              # 页面底色：暖白
    'surface': '#FFFCF6',         # 卡片面：更亮的暖白
    'surface_alt': '#F3EDE3',     # 次级面：输入框 / 选项区
    'surface_sunken': '#F0E9DC',  # 下沉面：列表 / 日志区
    'border': '#E8DECD',          # 细描边
    'border_strong': '#D6C8B2',   # 强调描边（悬停 / 聚焦）
    'text': '#2A2520',            # 主文字：暖近黑
    'text_secondary': '#635A4E',  # 次要文字
    'text_muted': '#8C8174',      # 弱化文字（占位 / 说明）
    'accent': '#A85A2E',          # 主色：陶土橙（白字对比 5.0:1）
    'accent_hover': '#954D25',
    'accent_pressed': '#82401D',
    'accent_soft': '#F7E7D8',     # 主色浅底：徽标 / 选中态
    'accent_text': '#FFFFFF',
    'success': '#4B7544',
    'warn': '#9C7322',
    'danger': '#9E4239',
    'track': '#EAE0CF',           # 进度条轨道
    'scrollbar': '#D8C9B3',
    'scrollbar_hover': '#C4B39A',
}

# 深色（兼容保留）：同色相的暖黑，不是纯黑冷灰。
DARK = {
    'bg': '#1D1A17',
    'surface': '#272320',
    'surface_alt': '#322C27',
    'surface_sunken': '#1A1714',
    'border': '#3A332C',
    'border_strong': '#4A4239',
    'text': '#F3ECE2',
    'text_secondary': '#B7AB9C',
    'text_muted': '#8A7F72',
    'accent': '#DA8A53',
    'accent_hover': '#E79B65',
    'accent_pressed': '#C4763F',
    'accent_soft': '#3A2C22',
    'accent_text': '#1D1A17',
    'success': '#7FA872',
    'warn': '#D6AB58',
    'danger': '#CC6E63',
    'track': '#332D27',
    'scrollbar': '#463D34',
    'scrollbar_hover': '#574C41',
}


def mode():
    """当前外观模式：'light' 或 'dark'。"""
    return ctk.get_appearance_mode().lower()


def palette():
    return DARK if mode() == 'dark' else LIGHT


def c(token):
    """取颜色令牌，返回 (浅色, 深色) 二元组供 customtkinter 自动切换。"""
    return (LIGHT[token], DARK[token])


def solid(token):
    """取当前模式下的单一颜色值（供 tk 原生控件 / 非 CTk 场景使用）。"""
    return palette()[token]
