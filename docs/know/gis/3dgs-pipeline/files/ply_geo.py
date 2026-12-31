#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ply_geo.py — 把 DIVSHOT / RealityScan 局部坐标 PLY 转成「米制、Z 向上」的 PLY，
让 CesiumLab 等按 Z-up + 米 解释的切片器直接得到正确大小和朝向。

背景（实测）：
  - DIVSHOT 输出坐标 1 单位 = 45.29 m（外部空三经 prepare_divshot.py --meters-per-unit 45.29）
  - 坐标轴是 RealityScan/COLMAP 约定：Y 轴竖直且向下（相机 y≈0 在上，地面 y≈2.6 在下），
    X / Z 水平；而 CesiumLab 的 3DGS 切片器把 PLY 的 x→东、y→北、z→上、1 单位当 1 米，
    所以直接切会「小 45.29 倍」且「竖起来」。
  - 本脚本做刚体旋转（det=+1，不镜像）+ 缩放：
        X(东) = x * s
        Y(北) = z * s
        Z(上) = (y_ground - y) * s
        scale_0..2(米制) = scale_0..2 + ln(s)      # scale 是 log 值
    其中 y_ground 默认取 y 的中位数（典型地表），使地表 Z≈0、地物向上为正。
    水平朝向：原 x 轴→东、原 z 轴→北；若与真北有偏角，在 CesiumLab 里绕竖直轴调方向即可。

用法：
  python ply_geo.py merged_pup25_sh0.ply -o merged_pup25_sh0_geo.ply
  python ply_geo.py in.ply -o out.ply --scale 45.29 --clip-height 400
  python ply_geo.py in.ply --stats-only     # 只看范围不写文件

仅依赖 numpy；保留原 PLY 的全部属性，只改 x/y/z 三个坐标列。
"""
import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np

from splat_opt import read_ply_header

CHUNK = 500_000


def build_header(lines, n_new, comments):
    out = []
    for ln in lines:
        s = ln.strip()
        if s.startswith('element vertex'):
            out.append('element vertex %d' % n_new)
        elif s == 'end_header':
            for c in comments:
                out.append('comment ' + c)
            out.append('end_header')
        else:
            out.append(ln)
    return ('\n'.join(out) + '\n').encode('ascii')


def main():
    ap = argparse.ArgumentParser(description='DIVSHOT 局部坐标 PLY → 米制 Z-up PLY（给 CesiumLab 切片用）')
    ap.add_argument('input')
    ap.add_argument('-o', '--output', default=None, help='输出 PLY（--stats-only 时可省）')
    ap.add_argument('--scale', type=float, default=45.29, help='1 单位 = 多少米（默认 45.29）')
    ap.add_argument('--ground-y', type=float, default=None,
                    help='原坐标里地表所在 y（默认取全部点 y 的中位数）')
    ap.add_argument('--clip-height', type=float, default=400.0,
                    help='丢弃 |Z| 超过该值(米)的离群点，默认 400；<=0 关闭')
    ap.add_argument('--stats-only', action='store_true', help='只打印变换后的范围，不写文件')
    args = ap.parse_args()

    t0 = time.time()
    lines, off, n, dt = read_ply_header(args.input)
    names = list(dt.names)
    for need in ('x', 'y', 'z'):
        if need not in names:
            sys.exit('%s: 缺少 %s 属性' % (args.input, need))
    mm = np.memmap(args.input, dtype=dt, mode='r', offset=off, shape=(n,))

    # 地表 y：全部点 y 的中位数（抽样加速）
    if args.ground_y is not None:
        y0 = args.ground_y
    else:
        step = max(1, n // 2_000_000)
        ys = np.asarray(mm['y'][::step], dtype=np.float64)
        y0 = float(np.median(ys))
    s = args.scale
    print('输入 %s: %d 颗, %d 属性' % (args.input, n, len(names)))
    print('scale=%.2f m/单位, 地表 y=%.4f 单位 (→ Z=0)' % (s, y0))

    dropped = 0
    written = 0
    xmin = ymin = zmin = np.inf
    xmax = ymax = zmax = -np.inf

    tmp_data = None
    fo = None
    if not args.stats_only:
        if not args.output:
            sys.exit('需要 -o/--output（或用 --stats-only）')
        tmp_data = str(args.output) + '.data.tmp'
        fo = open(tmp_data, 'wb')

    for st in range(0, n, CHUNK):
        e = min(n, st + CHUNK)
        chunk = mm[st:e]
        x = np.asarray(chunk['x'], dtype=np.float64)
        y = np.asarray(chunk['y'], dtype=np.float64)
        z = np.asarray(chunk['z'], dtype=np.float64)
        X = x * s
        Y = z * s
        Z = (y0 - y) * s
        if args.clip_height and args.clip_height > 0:
            keep = np.abs(Z) <= args.clip_height
            if not keep.all():
                dropped += int(np.count_nonzero(~keep))
                chunk = chunk[keep]
                X = X[keep]; Y = Y[keep]; Z = Z[keep]
        if len(chunk) == 0:
            continue
        dst = np.empty(len(chunk), dtype=dt)
        for nm in names:
            dst[nm] = chunk[nm]
        dst['x'] = X.astype(np.float32)
        dst['y'] = Y.astype(np.float32)
        dst['z'] = Z.astype(np.float32)
        # 位置乘了 s（单位→米），高斯尺寸（scale 是 log 值）也要同步 +ln(s)，
        # 否则 splat 相对场景小 45.29 倍，远看几乎不可见（亚像素）。
        if 'scale_0' in names and 'scale_1' in names and 'scale_2' in names:
            dlog = np.float32(np.log(s))
            dst['scale_0'] = chunk['scale_0'] + dlog
            dst['scale_1'] = chunk['scale_1'] + dlog
            dst['scale_2'] = chunk['scale_2'] + dlog
        xmin = min(xmin, float(dst['x'].min())); xmax = max(xmax, float(dst['x'].max()))
        ymin = min(ymin, float(dst['y'].min())); ymax = max(ymax, float(dst['y'].max()))
        zmin = min(zmin, float(dst['z'].min())); zmax = max(zmax, float(dst['z'].max()))
        written += len(dst)
        if fo is not None:
            fo.write(dst.tobytes())

    del mm
    out_path = Path(args.output) if args.output else None
    if fo is not None:
        fo.close()
        comments = ['coordinate_system: z-up', 'units: meters',
                    'geo transformed by ply_geo.py scale=%.2f ground_y=%.4f up=-y' % (s, y0)]
        hdr = build_header(lines, written, comments)
        with open(out_path, 'wb') as fout, open(tmp_data, 'rb') as fin:
            fout.write(hdr)
            remain = written * dt.itemsize
            while remain > 0:
                buf = fin.read(min(remain, 1 << 24))
                if not buf:
                    break
                fout.write(buf)
                remain -= len(buf)
        os.remove(tmp_data)

    print('保留 %d 颗（丢弃 %d 颗离群, |Z|>%.0fm）' % (written, dropped, args.clip_height))
    print('变换后范围(米):  X(东) %.1f .. %.1f   Y(北) %.1f .. %.1f   Z(上) %.1f .. %.1f'
          % (xmin, xmax, ymin, ymax, zmin, zmax))
    if out_path is not None:
        print('写出: %s  (%.1f MB, 用时 %.1fs)' % (out_path, out_path.stat().st_size / 1e6, time.time() - t0))


if __name__ == '__main__':
    main()
