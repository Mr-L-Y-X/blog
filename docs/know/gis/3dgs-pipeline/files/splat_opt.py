#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
splat_opt.py — 3DGS splat PLY 零成本优化：SH 截断 / 低不透明度剪枝 / 抽样预览

面向 DIVSHOT 输出的标准 3DGS PLY（59 float 属性:
  x,y,z, f_dc_0..2, f_rest_0..44, opacity, scale_0..2, rot_0..3），纯 numpy 流式处理，不需要 GPU。

实测依据（merged_01_02.ply，DIVSHOT 输出）:
  - f_rest 能量只有 f_dc 的 ~4%（航拍漫反射，高阶 SH 基本为空）
    → --sh-degree 0 删掉 45 个 f_rest 属性: 236 → 56 字节/颗，体积 1/4.2，几乎无损
  - opacity 是 logit: sigmoid(opacity) < 0.05 约占 12.6%，< 0.02 约占 4.7%
    → --min-opacity 0.02~0.05 保守预剪（别用 >0.1，半透明叠加面会被删）

用法:
  # 只统计（不写文件）
  python splat_opt.py merged_01_02.ply --stats

  # SH 截断到 degree 0（删 f_rest 属性）
  python splat_opt.py merged_01_02.ply -o merged_01_02_sh0.ply --sh-degree 0

  # SH 截断 + 剪掉 sigmoid(opacity) < 0.05 的高斯
  python splat_opt.py merged_01_02.ply -o merged_01_02_sh0_op05.ply --sh-degree 0 --min-opacity 0.05

  # 抽样预览（约 100 万颗，Bernoulli 均匀抽样）
  python splat_opt.py merged.ply -o preview.ply --sh-degree 0 --sample 1000000

  # PUP 3D-GS 输出的 PLY 带 nx/ny/nz（62 属性）→ 加 --drop-normals 回到 14 属性
  python splat_opt.py merged_pup.ply -o merged_pup_sh0.ply --sh-degree 0 --drop-normals
"""
import argparse
import math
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
CHUNK = 500_000


def read_ply_header(path):
    """返回 (header_lines, data_offset, n_vertex, dtype)。仅支持 binary_little_endian、只含 vertex。"""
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
            if len(raw) > (1 << 20):
                raise ValueError('%s: PLY 头异常过长' % path)
    offset = len(raw)
    text = raw.decode('ascii', 'replace')
    lines = text.splitlines()
    fmt = None
    n = None
    props = []
    cur_elem = None
    for ln in lines:
        p = ln.split()
        if not p:
            continue
        if p[0] == 'format':
            fmt = p[1]
        elif p[0] == 'element':
            cur_elem = p[1]
            if cur_elem != 'vertex':
                raise ValueError('%s: 仅支持只含 vertex 元素的 PLY（发现元素 %s）' % (path, p[1]))
            n = int(p[2])
        elif p[0] == 'property':
            if cur_elem != 'vertex':
                raise ValueError('%s: 属性出现在非 vertex 元素下' % path)
            if p[1] == 'list':
                raise ValueError('%s: 不支持 list 属性' % path)
            if p[1] not in PLY_TYPES:
                raise ValueError('%s: 不支持的属性类型 %s' % (path, p[1]))
            props.append((PLY_TYPES[p[1]], p[-1]))
    if fmt != 'binary_little_endian':
        raise ValueError('%s: 仅支持 binary_little_endian（当前 %s）' % (path, fmt))
    if n is None or not props:
        raise ValueError('%s: 没有 vertex 数据' % path)
    dtype = np.dtype([(nm, '<' + t) for t, nm in props])
    size = path.stat().st_size
    need = offset + n * dtype.itemsize
    if size != need:
        raise ValueError('%s: 文件大小 %d 与头部推算 %d 不符' % (path, size, need))
    return lines, offset, n, dtype


def build_header(lines, n_new, drop_names, comments):
    out = []
    for ln in lines:
        s = ln.strip()
        if s.startswith('element vertex'):
            out.append('element vertex %d' % n_new)
        elif drop_names and s.startswith('property') and s.split()[-1] in drop_names:
            continue
        elif s == 'end_header':
            for c in comments:
                out.append('comment ' + c)
            out.append('end_header')
        else:
            out.append(ln)
    return ('\n'.join(out) + '\n').encode('ascii')


def iter_filtered(mm, n, thr, sample_p, seed):
    """按 opacity 阈值剪枝 + Bernoulli 抽样，流式 yield 保留下来的行。同 seed 两次调用结果一致。"""
    rng = np.random.default_rng(seed)
    for s in range(0, n, CHUNK):
        e = min(n, s + CHUNK)
        chunk = mm[s:e]
        if thr is not None:
            chunk = chunk[chunk['opacity'] >= thr]
        if sample_p is not None and len(chunk):
            chunk = chunk[rng.random(len(chunk)) < sample_p]
        if len(chunk):
            yield chunk


def cmd_stats(path, mpu):
    lines, off, n, dt = read_ply_header(path)
    names = list(dt.names)
    size = Path(path).stat().st_size
    rest = [nm for nm in names if nm.startswith('f_rest')]
    print('文件: %s' % path)
    print('顶点: %s 颗, %d 字节/颗, %.2f GB' % (format(n, ','), dt.itemsize, size / 1e9))
    print('属性: %d 个%s' % (len(names), '（f_rest %d 个）' % len(rest) if rest else ''))
    mm = np.memmap(path, dtype=dt, mode='r', offset=off, shape=(n,))
    if 'opacity' not in names:
        print('没有 opacity 属性，跳过统计')
        return
    op = np.asarray(mm['opacity'], dtype=np.float64)
    qs = np.percentile(op, [0, 1, 5, 25, 50, 75, 95, 100])
    print('opacity(logit): min %.2f  p1 %.2f  p5 %.2f  p25 %.2f  p50 %.2f  p75 %.2f  p95 %.2f  max %.2f'
          % tuple(qs))
    print('  剪枝阈值（剪掉 sigmoid(opacity) < P）可删比例:')
    for p in (0.01, 0.02, 0.05, 0.08, 0.12, 0.18, 0.27):
        t = math.log(p / (1.0 - p))
        print('    P=%.2f (logit<%.2f): %.1f%%' % (p, t, 100.0 * float(np.mean(op < t))))
    if all(('scale_%d' % i) in names for i in range(3)):
        s0 = np.asarray(mm['scale_0'], dtype=np.float64)
        smax = np.maximum(np.maximum(mm['scale_0'], mm['scale_1']), mm['scale_2'])
        med0 = float(np.median(s0))
        medmax = float(np.median(np.asarray(smax, dtype=np.float64)))
        print('scale(log): 中位 exp(s0) = %.4f 单位 = %.2f m；exp(max scale) 中位 = %.2f m（mpu=%.2f）'
              % (math.exp(med0), math.exp(med0) * mpu, math.exp(medmax) * mpu, mpu))
    if all(('f_dc_%d' % i) in names for i in range(3)) and len(rest) == 45:
        # f_rest 按通道排布（R:0..14, G:15..29, B:30..44），每通道 15 个 = deg1(3) + deg2(5) + deg3(7)
        groups = {'f_dc': ['f_dc_0', 'f_dc_1', 'f_dc_2']}
        for deg, rg in (('deg1', range(0, 3)), ('deg2', range(3, 8)), ('deg3', range(8, 15))):
            cols = []
            for base in (0, 15, 30):
                cols += ['f_rest_%d' % (base + i) for i in rg]
            groups[deg] = cols
        sums = {k: 0.0 for k in groups}
        for s in range(0, n, CHUNK):
            chunk = mm[s:min(n, s + CHUNK)]
            for k, cols in groups.items():
                for c in cols:
                    a = np.asarray(chunk[c], dtype=np.float64)
                    sums[k] += float(np.dot(a, a))
        rms = {k: math.sqrt(sums[k] / (n * len(cols))) for k, cols in groups.items()}
        rest_rms = math.sqrt((sums['deg1'] + sums['deg2'] + sums['deg3']) / (n * 45.0))
        print('SH: rms f_dc %.3f | deg1 %.4f  deg2 %.4f  deg3 %.4f | f_rest/f_dc = %.1f%%'
              % (rms['f_dc'], rms['deg1'], rms['deg2'], rms['deg3'], 100.0 * rest_rms / max(rms['f_dc'], 1e-9)))
        if rest:
            b_new = dt.itemsize - 45 * 4
            print('  --sh-degree 0 后: %d 字节/颗 → 约 %.2f GB（省 %.0f%%）'
                  % (b_new, n * b_new / 1e9, 100.0 * (1 - b_new / dt.itemsize)))


def cmd_opt(path, out, sh_degree, min_opacity, sample, seed, mpu, drop_normals=False):
    t0 = time.time()
    lines, off, n, dt = read_ply_header(path)
    names = list(dt.names)
    if 'opacity' not in names:
        sys.exit('%s: 没有 opacity 属性，无法剪枝/处理' % path)
    drop_names = set()
    if sh_degree == 0:
        if any(nm.startswith('f_rest') for nm in names):
            drop_names.update(nm for nm in names if nm.startswith('f_rest'))
        else:
            print('提示: 输入本来就没有 f_rest 属性')
    if drop_normals:
        drop_names.update(nm for nm in ('nx', 'ny', 'nz') if nm in names)
    thr = None
    if min_opacity and min_opacity > 0:
        if not (0 < min_opacity < 1):
            sys.exit('--min-opacity 需在 (0, 1) 内')
        thr = math.log(min_opacity / (1.0 - min_opacity))
    mm = np.memmap(path, dtype=dt, mode='r', offset=off, shape=(n,))

    # 剪枝后总数（不含抽样）
    if thr is not None:
        total = 0
        for s in range(0, n, CHUNK):
            total += int(np.count_nonzero(mm['opacity'][s:min(n, s + CHUNK)] >= thr))
    else:
        total = n
    p = None
    if sample and 0 < sample < total:
        p = sample / total

    # pass 1: 计算实际保留数（与 pass 2 同 seed 重放，结果一致）
    cnt = 0
    for chunk in iter_filtered(mm, n, thr, p, seed):
        cnt += len(chunk)

    fields_out = [nm for nm in names if nm not in drop_names]
    need_copy = len(fields_out) != len(names)
    out_dt = np.dtype([(nm, dt.fields[nm][0]) for nm in fields_out])
    new_itemsize = out_dt.itemsize
    comments = ['optimized by splat_opt.py sh_degree=%d min_opacity=%s sample=%s drop_normals=%s'
                % (sh_degree, min_opacity, sample or 0, drop_normals)]
    hdr = build_header(lines, cnt, drop_names, comments)

    # pass 2: 流式写出
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(out, 'wb') as fo:
        fo.write(hdr)
        for chunk in iter_filtered(mm, n, thr, p, seed):
            if need_copy:
                # 多字段索引是保留原 offsets 的视图（tobytes 仍是原字节/行），必须按新 dtype 紧凑拷贝
                dst = np.empty(len(chunk), dtype=out_dt)
                for nm in fields_out:
                    dst[nm] = chunk[nm]
                chunk = dst
            fo.write(chunk.tobytes())
            written += len(chunk)

    expect = len(hdr) + cnt * new_itemsize
    actual = out.stat().st_size
    if written != cnt or actual != expect:
        sys.exit('写出校验失败: written=%d cnt=%d size=%d/%d' % (written, cnt, actual, expect))

    old_gb = Path(path).stat().st_size / 1e9
    new_gb = actual / 1e9
    print('输入: %s 颗, %.2f GB, %d B/颗' % (format(n, ','), old_gb, dt.itemsize))
    if thr is not None:
        print('  剪枝 sigmoid(opacity) < %g: 保留 %s 颗 (%.1f%%)'
              % (min_opacity, format(total, ','), 100.0 * total / n))
    if p is not None:
        print('  均匀抽样: 约 %s 颗 (p=%.4f)' % (format(sample, ','), p))
    print('输出: %s  %s 颗 × %d B = %.2f GB（原 %.2f GB，省 %.0f%%）用时 %.1fs'
          % (out, format(cnt, ','), new_itemsize, new_gb, old_gb, 100.0 * (1 - new_gb / old_gb), time.time() - t0))


def main():
    ap = argparse.ArgumentParser(description='3DGS splat PLY 零成本优化（SH 截断 / 低不透明度剪枝 / 抽样）')
    ap.add_argument('input', help='输入 PLY（DIVSHOT / 标准 3DGS 59 属性 PLY）')
    ap.add_argument('-o', '--output', help='输出 PLY')
    ap.add_argument('--sh-degree', type=int, choices=(0, 3), default=3,
                    help='0 = 删掉 45 个 f_rest 属性（236→56 字节/颗）；3 = 保留（默认）')
    ap.add_argument('--min-opacity', type=float, default=0.0,
                    help='剪掉 sigmoid(opacity) < P 的高斯（默认 0 不剪；建议 0.02~0.05）')
    ap.add_argument('--sample', type=int, default=0, help='均匀随机抽样约 N 颗（预览用，默认不抽样）')
    ap.add_argument('--drop-normals', action='store_true',
                    help='删除 nx/ny/nz（PUP/3DGS 写回的 PLY 带全零法线，切片用不到；配合 --sh-degree 0 得 14 属性）')
    ap.add_argument('--seed', type=int, default=42)
    ap.add_argument('--mpu', type=float, default=45.29, help='1 场景单位 = 多少米（仅统计显示）')
    ap.add_argument('--stats', action='store_true', help='只打印统计，不写文件')
    args = ap.parse_args()

    if args.stats:
        cmd_stats(args.input, args.mpu)
    else:
        if not args.output:
            sys.exit('需要 -o/--output（或加 --stats 只统计）')
        cmd_opt(args.input, args.output, args.sh_degree, args.min_opacity, args.sample, args.seed, args.mpu,
                drop_normals=args.drop_normals)


if __name__ == '__main__':
    main()
