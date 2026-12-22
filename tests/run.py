# -*- coding: utf-8 -*-
"""跑全部测试：python3 tests/run.py（只跑一部分：python3 tests/run.py privacy batch）。

不联网、不调真模型、不碰 data/ 里的数据：资料目录换成临时目录，模型回答都是假的。
带浏览器的测试需要本机装了 Chrome 或 Edge，没有就自动跳过。
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
_tmp = tempfile.mkdtemp(prefix='toudi_test_')
os.environ['TOUDI_DATA'] = _tmp
os.environ['TOUDI_NO_BROWSER'] = '1'
sys.path[:0] = [os.path.join(HERE, '..', 'app'), HERE]

if __name__ == '__main__':
    names = ['test_*%s*.py' % a.replace('.py', '') for a in sys.argv[1:]] or ['test_*.py']
    suite = unittest.TestSuite(unittest.defaultTestLoader.discover(HERE, pattern=n) for n in names)
    ok = unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
    shutil.rmtree(_tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)
