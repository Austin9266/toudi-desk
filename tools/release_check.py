# -*- coding: utf-8 -*-
"""提交或发布之前跑一遍：找手机号、证件号、邮箱、个人电脑路径、像密钥的字符串、不该提交的文件，以及你自己列的敏感词。

  python3 -B tools/release_check.py
  python3 -B tools/release_check.py --words ~/我的敏感词.txt

敏感词表一行一个（真实姓名、英文名、学校、单位、地址里的词……），放在仓库外面，永远不要提交它。
有任何一处命中，退出码就是 1。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {'data', '.git', 'vendor', 'runtime'}      # vendor / runtime 是别人的软件，只查敏感词，不套下面的规则
TEXT = {'.py', '.js', '.html', '.css', '.md', '.txt', '.json', '.command', '.bat', '.m', '.plist', '.rst', '.svg', '.python', ''}
KNOWN = {'.png', '.exe', '.dll', '.pyd', '.zip', '._pth'}
# 示例和测试里故意用的假值
FAKE = {'13800138000', '13900139000', '110101200001011234', '11010120000101123X'}
RULES = (
    ('手机号', re.compile(r'(?<![0-9A-Za-z])1[3-9]\d(?:[ \-]?\d{4}){2}(?![0-9A-Za-z])')),
    ('证件号', re.compile(r'(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])')),
    ('邮箱', re.compile(r'[A-Za-z0-9._%+-]+@(?!(?:[a-z0-9-]+\.)*example\.)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:com|cn|net|org|edu|hk|io|me)\b')),
    ('个人电脑路径', re.compile(r'/Users/[^/\s\'"<>\[]+|[A-Z]:\\+Users\\+[^\\\s]+|/home/[a-z][a-z0-9_-]*')),
    ('像密钥', re.compile(r'\bsk-[A-Za-z0-9_-]{16,}|\b[0-9a-f]{32}\.[A-Za-z0-9]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY')),
)
BAD_FILE = re.compile(r'(\.DS_Store|\.pyc|\.xlsx?|\.docx?|\.pdf|\.log|\.jsonl|\.eml|\.ics|\.tmp|ai_settings\.json|private_words\.txt)$', re.I)


def scan(root=ROOT, words=()):
    """返回 [(相对路径, 行号, 类型, 命中的内容)]。"""
    hits = []
    for d, dirs, files in os.walk(root):
        top = os.path.relpath(d, root).split(os.sep)[0]
        if d == root:
            dirs[:] = [x for x in dirs if x not in ('data', '.git')]
        for x in list(dirs):
            if x == '__pycache__':
                hits.append((os.path.relpath(os.path.join(d, x), root), 0, '不该提交', x))
                dirs.remove(x)
        for name in files:
            p = os.path.join(d, name)
            rel = os.path.relpath(p, root)
            for w in words:
                if w.lower() in rel.lower():
                    hits.append((rel, 0, '敏感词（文件名）', w))
            if BAD_FILE.search(name):
                hits.append((rel, 0, '不该提交', name))
            ext = '._pth' if name.endswith('._pth') else os.path.splitext(name)[1].lower()
            with open(p, 'rb') as f:
                raw = f.read()
            for w in words:                       # 二进制文件也查：图片和程序里都可能带着用户名、路径
                if ext not in TEXT and (w.encode('utf-8') in raw or w.encode('utf-16-le') in raw):
                    hits.append((rel, 0, '敏感词（二进制）', w))
            if ext not in TEXT:
                if ext not in KNOWN and name not in ('.gitignore', '.gitattributes'):
                    hits.append((rel, 0, '不认识的文件类型，请人工看一眼', ext))
                continue
            for n, line in enumerate(raw.decode('utf-8', 'replace').splitlines(), 1):
                for w in words:
                    if w.lower() in line.lower():
                        hits.append((rel, n, '敏感词', w))
                if top in SKIP:
                    continue
                for label, rx in RULES:
                    for m in rx.finditer(line):
                        if re.sub(r'[ \-]', '', m.group(0)) not in FAKE:
                            hits.append((rel, n, label, m.group(0)))
    return hits


def main():
    words = []
    if '--words' in sys.argv:
        with open(os.path.expanduser(sys.argv[sys.argv.index('--words') + 1]), encoding='utf-8') as f:
            words = [w.strip() for w in f if w.strip() and not w.startswith('#')]
    hits = scan(ROOT, words)
    for rel, n, label, what in hits:
        print('%s:%d  %s：%s' % (rel, n, label, what))
    print('\n共 %d 处。%s' % (len(hits), '清理干净后再发布。' if hits else '没有发现敏感信息。机器只能查写法固定的内容，发布前仍请自己看一遍。'))
    sys.exit(1 if hits else 0)


if __name__ == '__main__':
    main()
