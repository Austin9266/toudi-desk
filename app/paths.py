# -*- coding: utf-8 -*-
"""程序里所有路径的唯一出处。

代码和个人数据严格分开：你产生的一切（岗位表、简历、日志、设置）都只写进 data/，
而 data/ 整个在 .gitignore 里，所以提交代码时不会把个人信息带出去。
想把数据放到别处（例如另一块硬盘），启动前设置环境变量 TOUDI_DATA。
"""
import os

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
WEB = os.path.join(ROOT, 'web')
NATIVE = os.path.join(ROOT, 'native')
VENDOR = os.path.join(ROOT, 'vendor')
DATA = os.path.abspath(os.path.expanduser(os.environ.get('TOUDI_DATA') or os.path.join(ROOT, 'data')))


def data(*parts):
    return os.path.join(DATA, *parts)
