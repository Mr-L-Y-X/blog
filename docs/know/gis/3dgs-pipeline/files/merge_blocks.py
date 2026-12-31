#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把 15 个分块的 DIVSHOT 输出合并成一整份高斯 PLY（无重复、无缺口）。

做法（与 split_blocks.py 的 --seed-halo 配套）:
  - 分块训练时每块在分界线两侧都有 22.6m 的种子 halo + 邻块相机，线两侧都是"块内部质量"；
  - 合并时按高斯中心 (x, z) 归到最近的聚类中心（blocks_index.json 的 camera_cluster_centroid_units），
    只保留 owner == 本块的高斯 -> 每颗高斯恰好出现一次，halo 区/越界漂移的自动丢掉；
  - 裁剪线就是原来的 Voronoi 分界线，15 块互补覆盖全部区域；15 块同坐标系，直接拼接。

用法:
  # 每个块一个输出目录（out/block_01/*.ply …，每目录一个 .ply 时自动识别）
  python merge_blocks.py --index blocks/blocks_index.json --inputs-dir out --output merged.ply

  # 或者显式按 index 的块顺序给出 15 个 PLY
  python merge_blocks.py --index blocks/blocks_index.json ^
      out/block_01/result.ply out/block_02/result.ply ... out/block_15/result.ply -o merged.ply

  # 目录里文件名固定时
  python merge_blocks.py --index blocks/blocks_index.json --inputs-dir out --ply-name result.ply -o merged.ply

  # 只合并部分块（先训完的几块预览）：显式给 PLY 个数 != 15 时，按高斯归属自动识别每份属于哪一块
  python merge_blocks.py --index blocks/blocks_index.json splats01.ply splats02.ply -o merged_01_02.ply

仅依赖 numpy；PLY 需为 binary_little_endian、只含 vertex 元素（DIVSHOT 输出即如此）。
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

PLY_TYPES = {
    'char': 'i1', 'int8': 'i1',
    'uchar': 'u1', 'uint8': 'u1',
    'short': 'i2', 'int16': 'i2',
    'ushort': 'u2', 'uint16': 'u2',
    'int': 'i4', 'int32': 'i4',
    'uint': 'u4', 'uint32': 'u4',
    'float': 'f4', 'float32': 'f4',
    'double': 'f8', 'float64': 'f8',
}
CHUNK = 250_000


def read_ply_layout(path):
    """读取 PLY 头部，返回 (header_text, data_offset, n_vertex, dtype)。"""
    path = Path(path)
    with open(path, 'rb') as f:
        raw = bytearray()
        while True:
            line = f.readline()
            if not line:
                raise ValueError('%s: PLY 头不完整（没有 end_header）' % path)
            raw += line
            if line.strip() == b'end_header':
                break
            if len(raw) > 1 << 20:
                raise ValueError('%s: PLY 头异常过长' % path)
    offset = len(raw)
    text = raw.decode('ascii', 'replace')
    fmt = None
    n = None
    cur_elem = None
    props = []
    for line in text.splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == 'format':
            fmt = p[1]
        elif p[0] == 'element':
            if cur_elem is not None and cur_elem == 'vertex':
                raise ValueError('%s: 仅支持只含 vertex 元素的 PLY（发现额外元素 %s）' % (path, p[1]))
            cur_elem = p[1]
            if cur_elem == 'vertex':
                n = int(p[2])
            elif cur_elem != 'vertex':
                raise ValueError('%s: 仅支持只含 vertex 元素的 PLY（发现元素 %s）' % (path, p[1]))
        elif p[0] == 'property':
            if p[1] == 'list':
                raise ValueError('%s: 不支持 list 属性' % path)
            if cur_elem != 'vertex':
                raise ValueError('%s: 仅支持只含 vertex 元素的 PLY' % path)
            if p[1] not in PLY_TYPES:
                raise ValueError('%s: 不支持的属性类型 %s' % (path, p[1]))
            props.append((p[-1], PLY_TYPES[p[1]]))
    if fmt != 'binary_little_endian':
        raise ValueError('%s: 仅支持 binary_little_endian（当前 %s）' % (path, fmt))
    if n is None or not props:
        raise ValueError('%s: 没有 vertex 属性' % path)
    names = [a for a, _ in props]
    for need in ('x', 'y', 'z'):
        if need not in names:
            raise ValueError('%s: vertex 缺少 %s 属性' % (path, need))
    dtype = np.dtype([(a, '<' + t) for a, t in props])
    need_size = offset + n * dtype.itemsize
    actual = path.stat().st_size
    if actual != need_size:
        raise ValueError('%s: 文件大小 %d 与头部推算 %d 不符' % (path, actual, need_size))
    return text, offset, n, dtype


def prop_signature(header_text):
    sig = []
    for ln in header_text.splitlines():
        s = ln.strip()
        if s.split()[:2] == ['element', 'vertex']:
            sig.append('element vertex *')
        elif s.startswith(('format', 'property', 'element')):
            sig.append(s)
    return sig


def header_with_count(header_text, n_new):
    out = []
    replaced = False
    for line in header_text.splitlines():
        if line.split()[:2] == ['element', 'vertex']:
            out.append('element vertex %d' % n_new)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        raise ValueError('PLY 头里没找到 element vertex')
    return ('\n'.join(out) + '\n').encode('ascii')


def nearest_centroid(xs, zs, cen, chunk=CHUNK):
    """xs/zs: 一维数组（可切片）；返回每个点最近聚类中心下标。"""
    n = len(xs)
    out = np.empty(n, dtype=np.int32)
    for s in range(0, n, chunk):
        e = min(n, s + chunk)
        x = np.asarray(xs[s:e], dtype=np.float64)
        z = np.asarray(zs[s:e], dtype=np.float64)
        dx = x[:, None] - cen[None, :, 0]
        dz = z[:, None] - cen[None, :, 1]
        out[s:e] = (dx * dx + dz * dz).argmin(1)
    return out


def resolve_inputs(args, metas, cen):
    names = [m['name'] for m in metas]
    if args.inputs:
        if len(args.inputs) == len(names):
            return list(zip(names, [Path(p) for p in args.inputs]))
        if len(args.inputs) > len(names):
            sys.exit('显式给出 %d 个 PLY，但索引里只有 %d 块' % (len(args.inputs), len(names)))
        # 部分块：按高斯 (x, z) 归到最近聚类中心的多数票，自动识别每份属于哪一块
        pairs = []
        used = {}
        for p in args.inputs:
            p = Path(p)
            hdr, off, n, dt = read_ply_layout(p)
            mm = np.memmap(p, dtype=dt, mode='r', offset=off, shape=(n,))
            xs, zs = mm['x'], mm['z']
            cnt = np.zeros(len(names), dtype=np.int64)
            for s in range(0, n, CHUNK):
                e = min(n, s + CHUNK)
                near = nearest_centroid(xs[s:e], zs[s:e], cen)
                cnt += np.bincount(near, minlength=len(names))
            del mm
            j = int(cnt.argmax())
            frac = cnt[j] / max(int(cnt.sum()), 1)
            if frac < 0.5:
                sys.exit('%s: 无法识别所属块（最高 %s 仅 %.1f%% 归属），请检查坐标系或用 --inputs-dir'
                         % (p, names[j], frac * 100))
            if j in used:
                sys.exit('%s 与 %s 都被识别为 %s，同一块出现两次' % (p, used[j], names[j]))
            used[j] = p
            print('  自动识别: %s -> %s（%.1f%% 高斯归属该块）' % (p.name, names[j], frac * 100))
            pairs.append((names[j], p))
        order = {nm: i for i, nm in enumerate(names)}
        pairs.sort(key=lambda t: order[t[0]])
        if len(pairs) < len(names):
            missing = [nm for nm in names if nm not in {a for a, _ in pairs}]
            if missing:
                print('  注意：只合并 %d/%d 块，未提供：%s' % (len(pairs), len(names), ', '.join(missing)))
        return pairs
    pairs = []
    d = Path(args.inputs_dir)
    for nm in names:
        p = None
        if args.ply_name:
            p = d / nm / args.ply_name
            if not p.is_file():
                sys.exit('找不到 %s' % p)
        else:
            cand = sorted((d / nm).glob('*.ply')) if (d / nm).is_dir() else []
            if len(cand) == 1:
                p = cand[0]
            elif len(cand) == 0 and (d / (nm + '.ply')).is_file():
                p = d / (nm + '.ply')
            elif len(cand) == 0:
                sys.exit('找不到 %s/*.ply（也没有 %s.ply）；请检查 --inputs-dir 或用显式路径' % (d / nm, nm))
            else:
                sys.exit('%s 下有多个 PLY：%s；请用 --ply-name 指定文件名'
                         % (d / nm, ', '.join(c.name for c in cand)))
        pairs.append((nm, p))
    return pairs


def main():
    ap = argparse.ArgumentParser(description='按聚类中心归属裁剪并合并 15 块 DIVSHOT 输出 PLY')
    ap.add_argument('--index', default='blocks/blocks_index.json', help='blocks_index.json 路径')
    ap.add_argument('-o', '--output', required=True, help='合并输出 PLY 路径')
    ap.add_argument('inputs', nargs='*',
                    help='显式给出 PLY：15 个时按索引块顺序；少于 15 个时按高斯归属自动识别所属块（部分块预览合并）')
    ap.add_argument('--inputs-dir', default=None,
                    help='每块一个子目录的父目录（如 out），子目录名 = block_01/block_02/…')
    ap.add_argument('--ply-name', default=None, help='配合 --inputs-dir，指定子目录内的固定文件名')
    args = ap.parse_args()
    if not args.inputs and not args.inputs_dir:
        sys.exit('需要给出每块的 PLY（位置参数）或 --inputs-dir')

    idx = json.loads(Path(args.index).read_text(encoding='utf-8'))
    metas = idx['blocks_meta']
    cen = np.array([m['camera_cluster_centroid_units'] for m in metas], dtype=np.float64)
    if cen.shape != (len(metas), 2):
        sys.exit('blocks_index.json 的 camera_cluster_centroid_units 缺失或格式不对')
    pairs = resolve_inputs(args, metas, cen)
    name_to_idx = {m['name']: i for i, m in enumerate(metas)}
    nblk = len(pairs)
    print('索引：%d 块，本次合并 %d 块，seed_halo=%s 单位 (%s m)'
          % (len(metas), nblk, idx.get('seed_halo_units'), idx.get('seed_halo_m')))

    # 读所有头部并校验属性一致
    layouts = []
    ref_sig = None
    for nm, p in pairs:
        hdr, off, n, dt = read_ply_layout(p)
        sig = prop_signature(hdr)
        if ref_sig is None:
            ref_sig = sig
        elif sig != ref_sig:
            sys.exit('%s 的 PLY 属性与 %s 不一致，无法合并（是否为不同版本 DIVSHOT 导出？）' % (p, pairs[0][1]))
        layouts.append((nm, p, hdr, off, n, dt, name_to_idx[nm]))
    dt = layouts[0][5]

    # pass 1: 统计每块保留数量
    t0 = time.time()
    print('[1/2] 统计归属（只读 x,z）...')
    counts = np.zeros(nblk, dtype=np.int64)
    for bi, (nm, p, hdr, off, n, dt_i, bj) in enumerate(layouts):
        mm = np.memmap(p, dtype=dt_i, mode='r', offset=off, shape=(n,))
        xs = mm['x']
        zs = mm['z']
        kept = 0
        for s in range(0, n, CHUNK):
            e = min(n, s + CHUNK)
            near = nearest_centroid(xs[s:e], zs[s:e], cen)
            kept += int(np.count_nonzero(near == bj))
        counts[bi] = kept
        del mm
    total_kept = int(counts.sum())
    total_in = int(sum(l[4] for l in layouts))
    print('  输入 %d 颗高斯 -> 保留 %d（丢弃 %d，%.1f%%）'
          % (total_in, total_kept, total_in - total_kept, 100.0 * total_kept / max(total_in, 1)))

    # pass 2: 流式写出
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    print('[2/2] 写出 %s ...' % out_path)
    written = 0
    with open(out_path, 'wb') as fo:
        fo.write(header_with_count(layouts[0][2], total_kept))
        for bi, (nm, p, hdr, off, n, dt_i, bj) in enumerate(layouts):
            mm = np.memmap(p, dtype=dt_i, mode='r', offset=off, shape=(n,))
            kept = 0
            for s in range(0, n, CHUNK):
                e = min(n, s + CHUNK)
                chunk = mm[s:e]
                near = nearest_centroid(chunk['x'], chunk['z'], cen)
                sel = chunk[near == bj]
                if len(sel):
                    fo.write(sel.tobytes())
                    kept += len(sel)
                    written += len(sel)
            del mm
            ratio = kept / n if n else 0.0
            meta = metas[bj]
            core = meta.get('seed_points_core', 0)
            halo = meta.get('seed_points_halo', 0)
            print('  %s  %9d -> 保留 %9d (%5.1f%%)   [种子 核心 %d + halo %d]'
                  % (nm, n, kept, ratio * 100, core, halo))
            if ratio < 0.40:
                print('    [警告] %s 保留比例偏低：检查输出 PLY 是否与分块空三同坐标系/同单位' % nm)
            elif ratio > 0.9995:
                print('    [提示] %s 几乎没有高斯落在 halo 区：可能该块高斯未越过原分界线，或坐标系不一致' % nm)

    expect = total_kept * dt.itemsize
    actual = out_path.stat().st_size - len(header_with_count(layouts[0][2], total_kept))
    if written != total_kept or actual != expect:
        sys.exit('写出校验失败：written=%d expect=%d size=%d/%d' % (written, total_kept, actual, expect))
    print('完成：%s  %d 颗高斯，%.1f MB，用时 %.1fs'
          % (out_path, total_kept, out_path.stat().st_size / 1e6, time.time() - t0))
    print('提示：坐标/单位与分块空三一致，可直接进 SuperSplat 或 3D Tiles 工具；合并后不要再按块 bbox 裁。')


if __name__ == '__main__':
    main()
