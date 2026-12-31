#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把整景 dataset_3200（dense5m 种子）切成若干"厂房大小"的分块：
  每个分块 = 一个独立 DIVSHOT 数据集 (images/ + sparse/0/{cameras.bin, images.bin, sparse_pc.ply})

做法:
  1. 对所有相机中心 (x, z) 做 k-means++，分成 --blocks 个空间连续、图片数平衡的聚类（块核心）。
  2. 每个块的相机 = 本聚类相机 + 距本聚类相机 <= --margin 单位的邻块边界相机（训练时的重叠边）。
  3. 种子点按最近聚类中心做 Voronoi 划分作为核心（严格不重叠、覆盖全部点）；
     另给每块加 --seed-halo 单位宽的种子 halo：分界线外 <= halo 的邻格种子也复制给本块，
     让每块在分界线两侧都有种子可长（训练完按原分界线裁回，见 merge_blocks.py）。
     --seed-halo 0 即关闭，回到严格不重叠的种子划分。
  4. 坐标保持原样、不做任何归一化/平移 -> 所有块在同一坐标系，合并时按聚类中心归属裁剪即可。

用法:
  # 1) 生成 15 个分块的 sparse/0 + 清单 (不碰图片)
  python split_blocks.py --sparse-dir "E:/gis/images/新塘村三维数据（3200压缩版）/sparse/0" --out "E:/gis/images/blocks"

  # 2) 在训练机上加 --images-src 把 3200 压缩图放进各块（同盘硬链接，不占额外空间）
  python split_blocks.py --sparse-dir "..." --out "E:/gis/images/blocks" ^
      --images-src "E:/gis/images/新塘村三维数据（3200压缩版）/images" --link-mode hardlink

  # 只给指定块补图（不重算 sparse）:
  python split_blocks.py --out "E:/gis/images/blocks" --images-src "..." --only-images block_01,block_02
"""
import argparse
import json
import os
import shutil
import struct
import sys
import time
from pathlib import Path

import numpy as np

MPU_DEFAULT = 45.29  # 单位: 米 / 场景单位


# ----------------------------------------------------------------------------
# 读写 COLMAP 二进制 / PLY
# ----------------------------------------------------------------------------
def read_cameras_bin(path):
    out = []
    with open(path, 'rb') as f:
        n = struct.unpack('<Q', f.read(8))[0]
        for _ in range(n):
            cid, mid = struct.unpack('<II', f.read(8))
            w, h = struct.unpack('<QQ', f.read(16))
            # 本数据集是 PINHOLE(1, 4 参数)；顺带兼容几种常见 COLMAP 模型
            nparam = {0: 3, 1: 4, 2: 4, 3: 5, 4: 8, 5: 8, 6: 12, 7: 5, 8: 4, 9: 5, 10: 12}.get(mid)
            if nparam is None:
                raise ValueError('不支持的相机模型 model_id=%d' % mid)
            params = struct.unpack('<%dd' % nparam, f.read(8 * nparam))
            out.append({'cam_id': cid, 'model_id': mid, 'w': w, 'h': h, 'params': params})
    return out


def write_cameras_bin(path, cams):
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(cams)))
        for c in cams:
            f.write(struct.pack('<II', c['cam_id'], c['model_id']))
            f.write(struct.pack('<QQ', c['w'], c['h']))
            for p in c['params']:
                f.write(struct.pack('<d', p))


def read_images_bin(path):
    out = []
    with open(path, 'rb') as f:
        n = struct.unpack('<Q', f.read(8))[0]
        for _ in range(n):
            iid = struct.unpack('<I', f.read(4))[0]
            q = struct.unpack('<4d', f.read(32))
            t = struct.unpack('<3d', f.read(24))
            cid = struct.unpack('<I', f.read(4))[0]
            buf = bytearray()
            while True:
                ch = f.read(1)
                if ch == b'\x00' or ch == b'':
                    break
                buf += ch
            f.read(8)  # num_points2D (0)
            out.append({'img_id': iid, 'q': q, 't': t, 'cam_id': cid,
                        'name': buf.decode('utf-8')})
    return out


def write_images_bin(path, imgs):
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(imgs)))
        for im in imgs:
            f.write(struct.pack('<I', im['img_id']))
            f.write(struct.pack('<dddd', *im['q']))
            f.write(struct.pack('<ddd', *im['t']))
            f.write(struct.pack('<I', im['cam_id']))
            f.write(im['name'].encode('utf-8') + b'\x00')
            f.write(struct.pack('<Q', 0))


def read_ply_xyzrgb(path):
    with open(path, 'rb') as f:
        hdr = b''
        while b'end_header' not in hdr:
            chunk = f.readline()
            if not chunk:
                raise RuntimeError('PLY 头不完整: %s' % path)
            hdr += chunk
        text = hdr.decode('ascii', 'replace')
        n, names, types = 0, [], []
        for line in text.splitlines():
            p = line.split()
            if not p:
                continue
            if p[0] == 'element' and p[1] == 'vertex':
                n = int(p[2])
            elif p[0] == 'property':
                types.append(p[1])
                names.append(p[-1])
        if n == 0:
            raise RuntimeError('PLY 没有 vertex: %s' % path)
        tmap = {'float': '<f4', 'float32': '<f4', 'double': '<f8', 'uchar': 'u1', 'uint8': 'u1'}
        dt = np.dtype([(nm, tmap.get(t, '<f4')) for nm, t in zip(names, types)])
        data = np.frombuffer(f.read(n * dt.itemsize), dtype=dt)
    assert len(data) == n, 'PLY 顶点数不符'
    return data


def write_ply_xyzrgb(path, arr, rgb_names=('red', 'green', 'blue')):
    n = len(arr)
    xyz = arr[['x', 'y', 'z']]
    rgb = np.empty(n, dtype=[('red', 'u1'), ('green', 'u1'), ('blue', 'u1')])
    for i, nm in enumerate(rgb_names):
        rgb[nm] = arr[nm]
    header = (
        'ply\n'
        'format binary_little_endian 1.0\n'
        'comment generated for DIVSHOT sparse point cloud\n'
        'element vertex %d\n'
        'property float x\nproperty float y\nproperty float z\n'
        'property uchar red\nproperty uchar green\nproperty uchar blue\n'
        'end_header\n' % n
    )
    dtype = np.dtype([('x', '<f4'), ('y', '<f4'), ('z', '<f4'),
                      ('red', 'u1'), ('green', 'u1'), ('blue', 'u1')])
    out = np.empty(n, dtype=dtype)
    for k in ('x', 'y', 'z'):
        out[k] = xyz[k]
    out['red'] = rgb['red']; out['green'] = rgb['green']; out['blue'] = rgb['blue']
    with open(path, 'wb') as f:
        f.write(header.encode('ascii'))
        f.write(out.tobytes())


# ----------------------------------------------------------------------------
# 位姿
# ----------------------------------------------------------------------------
def qvec_to_rotmat(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * y * y - 2 * z * z, 2 * x * y - 2 * w * z, 2 * x * z + 2 * w * y],
        [2 * x * y + 2 * w * z, 1 - 2 * x * x - 2 * z * z, 2 * y * z - 2 * w * x],
        [2 * x * z - 2 * w * y, 2 * y * z + 2 * w * x, 1 - 2 * x * x - 2 * y * y],
    ])


def camera_centers(imgs):
    C = np.empty((len(imgs), 3), dtype=np.float64)
    for i, im in enumerate(imgs):
        R = qvec_to_rotmat(im['q'])
        C[i] = -R.T @ np.asarray(im['t'], dtype=np.float64)
    return C


# ----------------------------------------------------------------------------
# k-means++ (2D, 普通 numpy 实现)
# ----------------------------------------------------------------------------
def kmeans(X, k, seed=42, iters=200):
    rng = np.random.default_rng(seed)
    n = len(X)
    cen = [X[rng.integers(n)]]
    d2 = np.full(n, np.inf)
    for _ in range(k - 1):
        d2 = np.minimum(d2, ((X - cen[-1]) ** 2).sum(1))
        if d2.sum() <= 0:
            cen.append(X[rng.integers(n)])
        else:
            cen.append(X[rng.choice(n, p=d2 / d2.sum())])
    cen = np.array(cen, dtype=np.float64)
    lab = None
    for _ in range(iters):
        # 分块算距离，避免 7768x7768x2 的中间数组过大
        d2all = np.empty((n, k), dtype=np.float64)
        for s in range(0, n, 2048):
            blk = X[s:s + 2048]
            d2all[s:s + 2048] = ((blk[:, None, :] - cen[None, :, :]) ** 2).sum(2)
        new_lab = d2all.argmin(1)
        if lab is not None and np.array_equal(new_lab, lab):
            break
        lab = new_lab
        for j in range(k):
            m = lab == j
            if m.any():
                cen[j] = X[m].mean(0)
            else:
                # 空聚类：挪到当前离自己中心最远的点上，避免死锁
                d2 = ((X - cen[lab]) ** 2).sum(1)
                cen[j] = X[int(d2.argmax())]
    return cen, lab


def assign_nearest2(X, cen, chunk=4096):
    """返回每个点到最近 / 次近聚类中心的编号与距离（单位同 X）。"""
    n, k = len(X), len(cen)
    if k < 2:
        raise ValueError('至少需要 2 个聚类中心才能计算种子 halo')
    near = np.empty(n, dtype=np.int32)
    second = np.empty(n, dtype=np.int32)
    d1 = np.empty(n, dtype=np.float64)
    d2 = np.empty(n, dtype=np.float64)
    for s in range(0, n, chunk):
        blk = X[s:s + chunk]
        dd = ((blk[:, None, :] - cen[None, :, :]) ** 2).sum(2)
        idx = np.argsort(dd, axis=1)[:, :2]
        rows = np.arange(len(blk))
        near[s:s + chunk] = idx[:, 0]
        second[s:s + chunk] = idx[:, 1]
        d1[s:s + chunk] = np.sqrt(dd[rows, idx[:, 0]])
        d2[s:s + chunk] = np.sqrt(dd[rows, idx[:, 1]])
    return near, second, d1, d2


# ----------------------------------------------------------------------------
# 图片落盘：硬链接 / 复制 / 仅清单
# ----------------------------------------------------------------------------
def place_images(src_dir, dst_dir, names, mode='hardlink', overwrite=False):
    src_dir, dst_dir = Path(src_dir), Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    missing = [n for n in names if not (src_dir / n).is_file()]
    if missing:
        raise FileNotFoundError(
            '原图目录缺少 %d 个文件，例如 %s\n  请在 --images-src 指向放 00000.jpg…07767.jpg 的目录'
            % (len(missing), ', '.join(missing[:5])))
    linked = copied = skipped = 0
    for n in names:
        dst = dst_dir / n
        if dst.exists() and not overwrite:
            skipped += 1
            continue
        if dst.exists():
            dst.unlink()
        if mode == 'hardlink':
            try:
                os.link(src_dir / n, dst)
                linked += 1
                continue
            except OSError:
                pass  # 跨盘等情况退回复制
        shutil.copy2(src_dir / n, dst)
        copied += 1
    return linked, copied, skipped


# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description='把整景 3200 数据集切成厂房大小的若干分块')
    ap.add_argument('--sparse-dir', default=None,
                    help='源 sparse/0 目录（含 cameras.bin / images.bin / sparse_pc.ply）')
    ap.add_argument('--out', default='blocks', help='输出根目录（默认 ./blocks）')
    ap.add_argument('--blocks', type=int, default=15, help='分块数量（默认 15）')
    ap.add_argument('--margin', type=float, default=1.1,
                    help='邻块边界相机的重叠余量，单位: 场景单位（1 单位=45.29m；默认 1.1≈50m）')
    ap.add_argument('--seed-halo', type=float, default=0.5,
                    help='种子 halo 宽度，单位: 场景单位（默认 0.5≈22.6m；分界线外该宽度内的邻格种子也归本块；0=关闭）')
    ap.add_argument('--seed', type=int, default=42, help='k-means 随机种子（默认 42，结果可复现）')
    ap.add_argument('--mpu', type=float, default=MPU_DEFAULT, help='米/单位（默认 45.29）')
    # 仅补图模式
    ap.add_argument('--images-src', default=None, help='原图目录（00000.jpg…）；给出后把每块图片放进 block_XX/images/')
    ap.add_argument('--link-mode', choices=['hardlink', 'copy'], default='hardlink',
                    help='图片落盘方式：同盘用硬链接（不占空间），跨盘自动退回复制')
    ap.add_argument('--only-images', default=None, help='只给这些块补图，逗号分隔，如 block_01,block_03')
    ap.add_argument('--overwrite', action='store_true', help='覆盖已存在的输出文件')
    args = ap.parse_args()

    out = Path(args.out)
    if args.only_images:
        # 仅补图：读取已有 blocks_index.json
        idx_path = out / 'blocks_index.json'
        if not idx_path.is_file():
            sys.exit('缺少 %s，请先不带 --only-images 运行一次生成分块' % idx_path)
        idx = json.loads(idx_path.read_text(encoding='utf-8'))
        want = [x.strip() for x in args.only_images.split(',') if x.strip()]
        for b in idx['blocks_meta']:
            if b['name'] not in want:
                continue
            names = (out / b['name'] / 'images.txt').read_text(encoding='utf-8').split()
            l, c, s = place_images(args.images_src, out / b['name'] / 'images', names,
                                   args.link_mode, args.overwrite)
            print('%s: %d 张 (硬链接 %d / 复制 %d / 跳过 %d)' % (b['name'], len(names), l, c, s))
        return

    if not args.sparse_dir:
        sys.exit('需要 --sparse-dir（或用 --only-images 给已有分块补图）')
    sd = Path(args.sparse_dir)
    t0 = time.time()
    print('[1/4] 读取 %s' % sd)
    cams = read_cameras_bin(sd / 'cameras.bin')
    imgs = read_images_bin(sd / 'images.bin')
    pdata = read_ply_xyzrgb(sd / 'sparse_pc.ply')
    if len(imgs) == 0:
        sys.exit('images.bin 里没有图片')
    cam_by_id = {c['cam_id']: c for c in cams}
    C = camera_centers(imgs)
    X = C[:, [0, 2]]                         # 平面投影 (x, z)
    P = np.stack([pdata['x'], pdata['z']], 1).astype(np.float64)
    print('  相机 %d，种子点 %d' % (len(imgs), len(pdata)))

    K = min(args.blocks, len(imgs))
    print('[2/4] 相机位置 k-means++  K=%d (seed=%d) ...' % (K, args.seed))
    cen, lab = kmeans(X, K, seed=args.seed)

    # 按空间位置给聚类编号：先 z 从北到南(大->小)，再 x 从左到右
    order = sorted(range(K), key=lambda j: (-round(float(cen[j][1]), 3), float(cen[j][0])))
    remap = {old: new for new, old in enumerate(order)}
    cen = cen[order]
    lab = np.array([remap[int(v)] for v in lab], dtype=np.int32)

    # 种子核心按最近聚类中心划分（Voronoi，互不重叠、覆盖全部点）；
    # halo = 分界线外 <= seed_halo 的邻格种子复制给本块（近邻是邻块、次近是本块、且距分界线 < halo）
    near, second, sd1, sd2 = assign_nearest2(P, cen)
    vmargin = (sd2 - sd1) / 2.0
    halo = max(0.0, args.seed_halo)

    # 每块的图片 = 本聚类 + 距离本聚类任意相机 <= margin 的相机
    marg2 = args.margin * args.margin
    block_img_idx = []
    for j in range(K):
        core = np.where(lab == j)[0]
        ck = X[core]
        dmin = np.full(len(X), np.inf)
        for s in range(0, len(ck), 256):
            b = ck[s:s + 256]
            dd = ((X[:, None, :] - b[None, :, :]) ** 2).sum(2).min(1)
            dmin = np.minimum(dmin, dd)
        sel = np.where(dmin <= marg2)[0]
        block_img_idx.append(sel)

    print('[3/4] 写出各分块 sparse/0 + 清单 ...')
    out.mkdir(parents=True, exist_ok=True)
    blocks_meta = []
    for j in range(K):
        name = 'block_%02d' % (j + 1)
        bdir = out / name
        sdir = bdir / 'sparse' / '0'
        sdir.mkdir(parents=True, exist_ok=True)

        idx = np.sort(block_img_idx[j])
        core_idx = np.where(lab == j)[0]
        b_imgs = [imgs[i] for i in idx]
        used_cams = sorted({im['cam_id'] for im in b_imgs})
        # 相机按原 cam_id 顺序写出（保持原编号，images.bin 里的 camera_id 引用不变）
        b_cams = [cam_by_id[cid] for cid in used_cams if cid in cam_by_id]
        if len(b_cams) != len(used_cams):
            miss = set(used_cams) - set(cam_by_id)
            sys.exit('cameras.bin 缺少相机 id: %s' % sorted(miss)[:5])
        write_cameras_bin(sdir / 'cameras.bin', b_cams)
        write_images_bin(sdir / 'images.bin', b_imgs)

        # 训练用种子 = 本格核心 + 线外 halo（按原 PLY 顺序交错写出，保持确定性）
        core_mask = near == j
        if halo > 0:
            halo_mask = (second == j) & (~core_mask) & (vmargin < halo)
        else:
            halo_mask = np.zeros(len(pdata), dtype=bool)
        sub_core = pdata[core_mask]
        sub_all = pdata[core_mask | halo_mask]
        write_ply_xyzrgb(sdir / 'sparse_pc.ply', sub_all)

        names = [im['name'] for im in b_imgs]
        (bdir / 'images.txt').write_text('\n'.join(names) + '\n', encoding='utf-8')
        core_names = [imgs[i]['name'] for i in core_idx]
        (bdir / 'core_images.txt').write_text('\n'.join(sorted(core_names)) + '\n', encoding='utf-8')

        # 核心范围按核心种子统计（= 合并后的输出范围；halo 在范围外被裁掉）
        xs, zs = sub_core['x'].astype(np.float64), sub_core['z'].astype(np.float64)
        if len(sub_core) > 0:
            # 去掉极端飞点后的核心范围（0.5%–99.5%）
            lo = [float(np.percentile(xs, 0.5)), float(np.percentile(zs, 0.5))]
            hi = [float(np.percentile(xs, 99.5)), float(np.percentile(zs, 99.5))]
        else:
            print('  [警告] %s 没有分到核心种子点，检查种子覆盖范围' % name)
            lo = [float(X[lab == j, 0].min()), float(X[lab == j, 1].min())]
            hi = [float(X[lab == j, 0].max()), float(X[lab == j, 1].max())]
        cext = [float(X[lab == j, 0].min()), float(X[lab == j, 0].max()),
                float(X[lab == j, 1].min()), float(X[lab == j, 1].max())]
        meta = {
            'name': name,
            'images_total': int(len(names)),
            'images_core': int(len(core_names)),
            'images_overlap': int(len(names) - len(core_names)),
            'seed_points': int(len(sub_all)),
            'seed_points_core': int(core_mask.sum()),
            'seed_points_halo': int(halo_mask.sum()),
            'core_xz_p005_p995_units': lo + hi,
            'core_xz_p005_p995_m': [round(v * args.mpu, 1) for v in lo + hi],
            'camera_xz_bbox_units': cext,
            'camera_cluster_centroid_units': [float(cen[j][0]), float(cen[j][1])],
            'core_bbox_area_ha': round((hi[0] - lo[0]) * (hi[1] - lo[1]) * args.mpu ** 2 / 1e4, 1),
        }
        blocks_meta.append(meta)
        print('  %s  图 %3d(核心%3d+重叠%3d)  种子 %6d(核心%6d+halo%5d)  核心范围 %.1f×%.1f 单位 (%.0f×%.0f m, %.1f ha)'
              % (name, meta['images_total'], meta['images_core'], meta['images_overlap'],
                 meta['seed_points'], meta['seed_points_core'], meta['seed_points_halo'],
                 hi[0] - lo[0], hi[1] - lo[1],
                 (hi[0] - lo[0]) * args.mpu, (hi[1] - lo[1]) * args.mpu, meta['core_bbox_area_ha']))

    idx_obj = {
        'sparse_dir': str(sd.resolve()),
        'blocks': K,
        'margin_units': args.margin,
        'margin_m': round(args.margin * args.mpu, 1),
        'seed_halo_units': halo,
        'seed_halo_m': round(halo * args.mpu, 1),
        'mpu': args.mpu,
        'seed': args.seed,
        'total_images_core': int(len(imgs)),
        'total_seed_points': int(len(pdata)),
        'total_seed_points_with_halo': int(sum(m['seed_points'] for m in blocks_meta)),
        'blocks_meta': blocks_meta,
    }
    (out / 'blocks_index.json').write_text(json.dumps(idx_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    print('  已写 %d 块 -> %s  (%.1fs)' % (K, out.resolve(), time.time() - t0))

    if args.images_src:
        print('[4/4] 放入图片: %s (%s)' % (args.images_src, args.link_mode))
        for meta in blocks_meta:
            bdir = out / meta['name']
            names = (bdir / 'images.txt').read_text(encoding='utf-8').split()
            l, c, s = place_images(args.images_src, bdir / 'images', names,
                                   args.link_mode, args.overwrite)
            print('  %s: %d 张 (硬链接 %d / 复制 %d / 跳过 %d)' % (meta['name'], len(names), l, c, s))
    else:
        print('[4/4] 未提供 --images-src，跳过图片落盘（images.txt 已列出每块需要的图片名）')


if __name__ == '__main__':
    main()
