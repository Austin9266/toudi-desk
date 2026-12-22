# -*- coding: utf-8 -*-
"""把整理好的草稿行写进岗位库：先预览差异，用户确认后才写；写前备份，写后回读核验。"""
import copy
import os
import re
import shutil
import time
import uuid
from difflib import SequenceMatcher
from urllib.parse import urlsplit

import db

FIELDS = db.SRC_FIELDS


def norm(s):
    return re.sub(r'[\s、，,；;（）()·]+', '', s or '').casefold()

def url_key(u):
    """用于比较两个网址是否指向同一页：忽略协议、域名大小写、末尾斜杠，以及有些网站追加的 #32 位指纹。"""
    u = str(u or '').strip()
    if not re.match(r'^https?://', u, re.I):
        return ''
    u = re.sub(r'#[0-9a-fA-F]{32}$', '', u)
    try:
        p = urlsplit(u)
    except ValueError:
        return ''
    return p.netloc.lower() + p.path.rstrip('/') + ('?' + p.query if p.query else '') + ('#' + p.fragment if p.fragment else '')

def similar_name(a, b):
    if not a or not b:
        return False
    if a == b or SequenceMatcher(None, a, b).ratio() >= .78:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 3 and short in long_

def clean(row):
    out = {}
    for k in FIELDS:
        v = str(row.get(k) or '').strip()
        if not v:  # unseen cells must never clear existing data
            continue
        if len(v) > 5000:
            raise ValueError('单个字段过长。')
        if v.startswith(('=', '+', '-', '@')):
            raise ValueError('字段不能以公式符号开头，请检查识别结果。')
        out[k] = db._to_date_iso(v) if k == '更新日期' else v
    if not out.get('单位名称') or not out.get('可投递岗位'):
        raise ValueError('每行都需要单位名称和可投递岗位。')
    url = out.get('投递网址', '')
    if url and (not re.match(r'^https?://[^/\s]+', url) or re.search(r'\s|…|\.\.\.', url)):
        raise ValueError('网址不完整或含空格，请修正或清空后再预览。')
    return out

class Importer:
    def __init__(self, store):
        self.store = store
        self.previews = {}

    def preview(self, rows, who='导入'):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 300:
            raise ValueError('一次请导入 1—300 行。')
        with self.store.lock:
            self.store._records = None
            records = self.store.load(repair=False)
            if self.store._read_failed:
                raise db.DataFileError('主表暂时无法读取，请稍后重试。')
            result, seen = [], {}
            byid = {r[db.ID_FIELD]: r for r in records}
            for index, raw in enumerate(rows):
                row = clean(raw)
                key = (norm(row['单位名称']), norm(row['可投递岗位']), norm(row.get('工作地点', '')))
                if key in seen:
                    if seen[key] != row:
                        raise ValueError('同一岗位在草稿中出现了不同内容，请核对并只保留一行：' + row['单位名称'])
                    result.append({'kind':'重复行', 'row':row, 'changes':{}, 'index':index}); continue
                seen[key] = row
                exact = [r for r in records if norm(r['单位名称']) == key[0] and norm(r['可投递岗位']) == key[1] and (not key[2] or norm(r['工作地点']) == key[2])]
                candidates = [r for r in records if similar_name(norm(r['单位名称']), key[0])]
                ukey = url_key(row.get('投递网址', ''))
                by_url = [r for r in records if ukey and url_key(r.get('投递网址')) == ukey]
                fill = bool(raw.get('_fillOnly'))
                # 候选始终随结果返回：选过之后页面仍要能改选（改成新增、换一条合并、恢复自动判断）
                options, seen_ids = [], set()
                for why, group in (('网址相同', by_url), ('单位岗位相同', exact), ('单位相近', candidates)):
                    for r in group:
                        if r[db.ID_FIELD] in seen_ids: continue
                        seen_ids.add(r[db.ID_FIELD])
                        options.append({'id':r[db.ID_FIELD], 'label':'｜'.join([r[db.ID_FIELD],r['单位名称'],r['可投递岗位'],r['工作地点']]) + '（' + why + ('，已清退' if db.is_archived(r) else '') + '）'})
                options = options[:30]
                target = str(raw.get('_target') or '')
                if target == 'new':
                    old = None
                elif target:
                    old = byid.get(target)
                    if old is None:
                        raise ValueError('目标岗位 %s 已不存在，请为“%s”重新选择匹配方式。' % (target, row['单位名称']))
                    if target not in seen_ids:
                        options.insert(0, {'id':target, 'label':'｜'.join([target,old['单位名称'],old['可投递岗位'],old['工作地点']]) + '（此前选定）'})
                elif len(exact) == 1:
                    old = exact[0]
                elif not exact and len(by_url) == 1 and similar_name(norm(by_url[0]['单位名称']), key[0]) and norm(by_url[0]['可投递岗位']) == key[1]:
                    old = by_url[0]  # 网址、单位、岗位都对得上，只是地点写法不同
                elif options:
                    result.append({'kind':'待选择', 'row':row, 'index':index, 'changes':{}, 'candidates':options, 'target':''}); continue
                else:
                    old = None
                changes = {k:{'before':(old or {}).get(k,''),'after':v} for k,v in row.items() if (old or {}).get(k,'') != v and not (fill and old and (old.get(k,'') or k == '更新日期'))}
                write = {k:c['after'] for k,c in changes.items()} if old else dict(row)
                item = {'kind':('更新' if changes else '无变化') if old else '新增', 'row':row, 'write':write, 'fill':fill and bool(old), 'id':old[db.ID_FIELD] if old else '', 'changes':changes, 'index':index,
                        'candidates':options, 'target':target}
                if old and db.is_archived(old):
                    # 对上的是已清退的岗位：有新内容就恢复到岗位库；内容没变就不动它
                    why = (old.get('_archive') or {}).get('reason') or ''
                    item['archived'] = True
                    item['note'] = ('这条之前清退过%s，写入后会恢复到岗位库。' if changes else
                                    '这条在“已清退”里%s，内容没有变化，不会写入也不会恢复；需要时到岗位库的“已清退”里恢复。') % ('（%s）' % why if why else '')
                result.append(item)
            targets = [x['id'] for x in result if x.get('id') and x['kind'] == '更新']
            dup = sorted({t for t in targets if targets.count(t) > 1})
            if dup:
                names = '、'.join(x['row']['单位名称'] + '·' + x['row']['可投递岗位'] for x in result if x.get('id') == dup[0] and x['kind'] == '更新')
                raise ValueError('有多行都要更新同一个岗位 %s（%s）。请把其中一行改成“新增”或另选一条，或取消勾选重复的行。' % (dup[0], names))
            token = uuid.uuid4().hex
            self.previews = {k:v for k,v in self.previews.items() if time.time()-v['time'] < 1800}
            self.previews[token] = {'time':time.time(),'signature':self.store.signature(),'result':copy.deepcopy(result),'who':str(who or '导入')[:20]}
            return {'token':token,'items':result,'count':sum(1 for r in records if not db.is_archived(r))}

    def apply(self, token):
        with self.store.lock:
            p = self.previews.get(token)
            if not p or time.time()-p['time'] > 1800:
                raise ValueError('预览已过期，请重新预览。')
            if p['signature'] != self.store.signature():
                raise ValueError('主表在预览后发生变化，请重新预览差异。')
            if any(r['kind']=='待选择' for r in p['result']):
                raise ValueError('请先处理所有待选择的匹配。')
            items = []
            for r in p['result']:
                if r['kind'] not in ('新增','更新'): continue
                it = dict(r.get('write') or r['row'])
                if r['id']: it[db.ID_FIELD] = r['id']
                items.append(it)
            if not items: raise ValueError('没有需要写入的变化。')
            # Durable independent backup before any log or workbook mutation.
            folder = os.path.join(self.store.dir, 'import_backups')
            os.makedirs(folder, exist_ok=True)
            backup = os.path.join(folder, time.strftime('%Y%m%d-%H%M%S')+'-'+token[:8]+'.xlsx')
            shutil.copy2(self.store.path, backup)
            before = copy.deepcopy(self.store.load(repair=False))
            self.previews.pop(token)  # retries must preview afresh, including pending-log writes
            created, updated = self.store.upsert_data(items, who=p.get('who') or '导入')
            revive = [r['id'] for r in p['result'] if r['kind'] == '更新' and r.get('archived') and r['id'] in updated]
            if revive:
                self.store.set_archived(revive, False, who=p.get('who') or '导入')
            actual, _ = db.read_xlsx(self.store.path)
            byid = {r[db.ID_FIELD]:r for r in actual}
            if len(byid) != len(actual) or len(actual) != len(before)+len(created):
                raise RuntimeError('写入后数量核验失败，请停止操作并检查备份：'+backup)
            for old in before:
                new = byid[old[db.ID_FIELD]]
                protected = db.TRACK_FIELDS + db.TRACK_META + db.AI_FIELDS
                if old[db.ID_FIELD] not in updated: protected = db.COLUMNS
                if any(new.get(k) != old.get(k) for k in protected):
                    raise RuntimeError('写入后保护字段核验失败，请检查备份：'+backup)
            for it in items:
                if any(byid[it[db.ID_FIELD]].get(k) != v for k,v in it.items()):
                    raise RuntimeError('写入回读不一致，请检查备份：'+backup)
            return {'created':created,'updated':updated,'restored':revive,'total':sum(1 for r in actual if not db.is_archived(r)),'backup':backup}
