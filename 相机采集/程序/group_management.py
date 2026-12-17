"""保持同组相机目录编号一致，安全整理编号空缺。"""
from contextlib import contextmanager
import json
import msvcrt
import os
import re
from pathlib import Path
import uuid

NAMES = ('GlobalCamera_1', 'GlobalCamera_2', 'HighSpeed_Cube4', 'HighSpeed_Images', '大恒相机')
BASE = Path(__file__).resolve().parent


def group_number(name):
    match = re.fullmatch(r'([0-9]+)(?:_(.+))?', name)
    return int(match.group(1)) if match else None


@contextmanager
def capture_lock():
    with (BASE/'capture_active.lock').open('a+b') as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('另一个采集或编号整理正在进行，请等待完成。') from exc
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def compact_groups(output_root):
    with capture_lock():
        return _compact_groups(output_root)


def _compact_groups(output_root):
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    parents = [root/name for name in NAMES]
    for parent in parents:
        if parent.exists() and (parent.is_symlink() or not parent.resolve().is_relative_to(root)):
            raise RuntimeError(f'数据目录无效：{parent}')
        parent.mkdir(exist_ok=True)
    old_groups = sorted({p.name for parent in parents for p in parent.iterdir()
                         if p.is_dir() and group_number(p.name) is not None}, key=lambda x:(group_number(x), x))
    if len({group_number(n) for n in old_groups}) != len(old_groups):
        conflicts = {}
        for name in old_groups:
            conflicts.setdefault(group_number(name), []).append(name)
        details = '；'.join('、'.join(names) for names in conflicts.values() if len(names) > 1)
        raise RuntimeError(f'不同相机目录中存在相同编号但名称不同的文件夹：{details}。请先核对同组文件夹名称。')
    for parent in parents:
        for name in old_groups:
            path = parent/name
            if path.exists() and (path.is_symlink() or not path.resolve().is_relative_to(root)):
                raise RuntimeError(f'数据目录无效：{path}')
    # 只丢弃所有相机目录下均不存在任何内容的空组。
    populated = [name for name in old_groups if any((parent/name).exists() and
                 any((parent/name).iterdir()) for parent in parents)]
    mapping = {old:f'{idx:02d}' + (('_' + old.split('_', 1)[1]) if '_' in old else '')
               for idx,old in enumerate(populated)}
    if len(populated) == len(old_groups) and all(old == new for old,new in mapping.items()) and all(
            (parent/old).is_dir() for parent in parents for old in populated):
        return mapping
    # 先解析全部元数据，遇到无法解析的文件则停止，避免出现半整理状态。
    metadata = {}
    for parent in parents:
        for old in populated:
            folder = parent/old
            if folder.exists():
                for file in folder.glob('*.json'):
                    original = file.read_bytes()
                    value = json.loads(original.decode('utf-8'))
                    metadata[file] = (original, value)
    staged = []
    created = []
    finalized = []
    token = uuid.uuid4().hex
    try:
        for parent in parents:
            for old in old_groups:
                source = parent/old
                if source.exists():
                    stage = parent/f'.reindex_{token}_{old}'
                    if stage.exists() or not stage.resolve().is_relative_to(root):
                        raise RuntimeError('编号整理临时目录冲突。')
                    source.rename(stage)
                    staged.append((source, stage, old))
        for source, stage, old in staged:
            if old in mapping:
                dest = source.parent/mapping[old]
                if dest.exists() or not dest.resolve().is_relative_to(root):
                    raise RuntimeError(f'编号目标冲突：{dest}')
                stage.rename(dest)
                finalized.append((source, stage, dest))
        for parent in parents:
            for new in mapping.values():
                dest = parent/new
                if not dest.exists():
                    dest.mkdir()
                    created.append(dest)
        for oldfile, (_, value) in metadata.items():
            old = oldfile.parent.name
            newfile = oldfile.parent.parent/mapping[old]/oldfile.name
            def relocate(item):
                if isinstance(item, str):
                    for parent in parents:
                        for prior, new in mapping.items():
                            source = str(parent/prior)
                            if item.lower().startswith((source+'\\').lower()):
                                return str(parent/new)+item[len(source):]
                    return item
                if isinstance(item, list): return [relocate(x) for x in item]
                if isinstance(item, dict): return {k:relocate(v) for k,v in item.items()}
                return item
            value = relocate(value)
            if isinstance(value, dict) and 'group' in value:
                value['group'] = mapping[old]
            temporary = newfile.with_suffix(newfile.suffix+'.reindex_tmp')
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, newfile)
        # 原本完全空的文件夹安全移除，非空目录永远不会递归删除。
        for source, stage, old in staged:
            if old not in mapping:
                stage.rmdir()
        return mapping
    except BaseException:
        for path in reversed(created):
            if path.exists(): path.rmdir()
        for source, stage, dest in reversed(finalized):
            if dest.exists(): dest.rename(stage)
        for source, stage, old in reversed(staged):
            if stage.exists(): stage.rename(source)
        for original_file, (original, _) in metadata.items():
            if original_file.exists(): original_file.write_bytes(original)
        raise
