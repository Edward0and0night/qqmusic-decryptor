# -*- coding: utf-8 -*-
"""GUI 冒烟测试：构造窗口 → 更新 → 销毁，检查无异常。"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui import App

app = App([r'<项目目录>\样本文件'])
app.update()
print('GUI constructed OK; drag_supported =', app.drag_supported)
print('count_label =', app.count_label.cget('text'))
app.destroy()
