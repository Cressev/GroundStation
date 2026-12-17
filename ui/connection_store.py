#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连接档案持久化模块。

用本地 JSON 文件（双目按 dual1/dual2 分开，单目 connections_single.json）记录常用连接：
每条为 {"remark": 备注, "ip": 地址, "port": 端口}。
不使用数据库；文件读写即完成持久化。IP 很少变动，保存后下拉直选。
"""

import json
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "connections.json"
SINGLE_PATH = DEFAULT_PATH.with_name("connections_single.json")


class ConnectionStore:
    """连接档案存取（本地 JSON）。"""

    def __init__(self, path=None, variant="dual"):
        """显式path优先，否则按鱼体选择独立文件；旧调用保持双目默认。"""
        self.path = Path(path) if path else (SINGLE_PATH if variant == "single" else DEFAULT_PATH)
        if not path and variant in ('dual1', 'dual2'):
            self.path = DEFAULT_PATH.with_name(f'connections_{variant}.json')
        self.entries = []
        self.load()
        if not path and variant in ('dual1', 'dual2') and not self.path.exists():
            # 仅迁移备注明确的档案，不按动态 IP 判定鱼号。
            for item in ConnectionStore(DEFAULT_PATH).entries:
                if not isinstance(item, dict) or not isinstance(item.get('ip'), str) or not isinstance(item.get('port'), int):
                    continue
                name = str(item.get('remark', '')).replace(' ', '')
                if name.startswith('双目鱼'+variant[-1]) or (
                        variant == 'dual1' and name in ('双目鱼', '双目鱼wmd热点')):
                    self.entries.append(item)

    def load(self):
        """读取 JSON 文件；文件缺失或损坏时置空列表。"""
        try:
            self.entries = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.entries = []
        if not isinstance(self.entries, list):
            self.entries = []

    def save(self):
        """写回 JSON 文件。"""
        self.path.write_text(
            json.dumps(self.entries, ensure_ascii=False, indent=2),
            encoding="utf-8")

    def add(self, remark, ip, port):
        """新增/更新一条连接（同 ip+port 视为同条，更新备注并置顶）。"""
        remark = (remark or "").strip()
        ip = (ip or "").strip()
        port = int(port)
        self.entries = [e for e in self.entries
                        if not (e.get("ip") == ip and e.get("port") == port)]
        self.entries.insert(0, {"remark": remark, "ip": ip, "port": port})
        self.save()

    def remove(self, index):
        """按序号删除一条连接。"""
        if 0 <= index < len(self.entries):
            del self.entries[index]
            self.save()
