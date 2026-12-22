#!/bin/bash
# 双击启动投递台。关掉这个终端窗口就是退出。
cd "$(dirname "$0")" || exit 1

if ! /usr/bin/env python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
  echo
  echo "  这台 Mac 还没有可用的 Python 3。"
  echo "  打开“终端”，粘贴下面这一行并回车，按提示装好后再双击本文件："
  echo
  echo "      xcode-select --install"
  echo
  read -r -p "  按回车键关闭..." _
  exit 1
fi

exec /usr/bin/env python3 -B app/server.py "$@"
