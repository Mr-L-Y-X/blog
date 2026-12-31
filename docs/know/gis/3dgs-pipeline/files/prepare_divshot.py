#!/usr/bin/env python3
"""
COLMAP text (cameras.txt / images.txt / points3D.txt)
  -> DIVSHOT (External Camera Pose) 可直接读取的轻量数据包

产出:
  divshot_ready/
    dataset_original/   cameras.bin + images.bin + sparse_pc.ply   # 原始分辨率内参，图片名 .png
    dataset_<max_side>/ cameras.bin + images.bin + sparse_pc.ply   # 内参按 max-side 缩放，图片名 .jpg
    resize_manifest_<max_side>.tsv / resize_manifest.tsv           # resize_images.py 用（后者对应 1600）
    resize_images.py

特性:
  - 丢弃 images.txt 中巨大的 POINTS2D 行（原来 1.48GB -> images.bin 约 1MB）
  - 丢弃 points3D.txt 的 TRACK 列表，只保留 XYZ/RGB
  - 坐标归一化：相机中心质心居中，最大范围缩放到 target_extent（默认 10m，与 DIVSHOT 友好）
  - 过滤离群点 + 体素均匀抽稀到约 init_points 个点 -> sparse_pc.ply
"""
import argparse
import struct
from pathlib import Path

import numpy as np


# ----------------------------------------------------------------------------
# COLMAP text parsers
# ----------------------------------------------------------------------------
def qvec_to_rotmat(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * y * y - 2 * z * z, 2 * x * y - 2 * w * z, 2 * x * z + 2 * w * y],
        [2 * x * y + 2 * w * z, 1 - 2 * x * x - 2 * z * z, 2 * y * z - 2 * w * x],
        [2 * x * z - 2 * w * y, 2 * y * z + 2 * w * x, 1 - 2 * x * x - 2 * y * y],
    ], dtype=np.float64)


MODEL_IDS = {
    'SIMPLE_PINHOLE': 0,
    'PINHOLE': 1,
    'SIMPLE_RADIAL': 2,
    'RADIAL': 3,
    'OPENCV': 4,
    'OPENCV_FISHEYE': 5,
    'FULL_OPENCV': 6,
    'FOV': 7,
    'SIMPLE_RADIAL_FISHEYE': 8,
    'RADIAL_FISHEYE': 9,
    'THIN_PRISM_FISHEYE': 10,
}


def parse_cameras(path):
    cameras = []
    with open(path, 'r', errors='ignore') as f:
        for line in f:
            if line.startswith('#') or not line.strip():
                continue
            p = line.split()
            cam_id = int(p[0])
            model = p[1]
            w, h = int(p[2]), int(p[3])
            params = [float(v) for v in p[4:]]
            cameras.append(dict(cam_id=cam_id, model=model, model_id=MODEL_IDS[model],
                                w=w, h=h, params=params))
    return cameras


def parse_images(path):
    """返回列表; 每张图只有 qvec/tvec/cam_id/name，跳过巨大的 POINTS2D 行"""
    images = []
    with open(path, 'r', errors='ignore') as f:
        while True:
            line = f.readline()
            if not line:
                break
            if line.startswith('#') or not line.strip():
                continue
            p = line.split()
            if len(p) < 10:
                continue
            img_id = int(p[0])
            q = [float(v) for v in p[1:5]]
            t = np.array([float(v) for v in p[5:8]], dtype=np.float64)
            cam_id = int(p[8])
            name = p[9]
            images.append(dict(img_id=img_id, q=q, t=t, cam_id=cam_id, name=name))
            f.readline()  # POINTS2D 行（千~万级观测，直接跳过）
    return images


def read_points3d(path, n_expected=None):
    """流式读取 points3D.txt: XYZ / RGB / track_len（不保留 track 列表）"""
    xs = np.empty(0 if n_expected is None else n_expected, dtype=np.float32)
    ys = np.empty_like(xs)
    zs = np.empty_like(xs)
    rgb = np.empty((0 if n_expected is None else n_expected, 3), dtype=np.uint8)
    trk = np.empty(0 if n_expected is None else n_expected, dtype=np.uint16)
    n = 0
    over = False
    with open(path, 'r', errors='ignore') as f:
        for line in f:
            if line.startswith('#'):
                if 'Number of points:' in line and n_expected is None:
                    try:
                        n_expected = int(line.strip().split(':')[-1])
                        xs = np.empty(n_expected, dtype=np.float32)
                        ys = np.empty_like(xs); zs = np.empty_like(xs)
                        rgb = np.empty((n_expected, 3), dtype=np.uint8)
                        trk = np.empty(n_expected, dtype=np.uint16)
                    except Exception:
                        pass
                continue
            p = line.split(' ', 8)
            if len(p) < 9:
                continue
            if n >= len(xs):
                over = True
                break
            xs[n] = float(p[1]); ys[n] = float(p[2]); zs[n] = float(p[3])
            rgb[n, 0] = int(p[4]); rgb[n, 1] = int(p[5]); rgb[n, 2] = int(p[6])
            rest = p[8]
            toks = rest.count(' ') + 1
            tl = toks // 2
            trk[n] = 65535 if tl > 65535 else tl
            n += 1
    return xs[:n], ys[:n], zs[:n], rgb[:n], trk[:n], over


# ----------------------------------------------------------------------------
# COLMAP binary writers (与 dji_exif_to_colmap_v5 验证过的 DIVSHOT 兼容写法一致)
# ----------------------------------------------------------------------------
def write_cameras_bin(path, cameras):
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(cameras)))
        for c in cameras:
            f.write(struct.pack('<I', c['cam_id']))
            f.write(struct.pack('<I', c['model_id']))
            f.write(struct.pack('<Q', c['w']))
            f.write(struct.pack('<Q', c['h']))
            for p in c['params']:
                f.write(struct.pack('<d', p))


def write_images_bin(path, images):
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(images)))
        for im in images:
            f.write(struct.pack('<I', im['img_id']))
            f.write(struct.pack('<dddd', *im['q']))
            f.write(struct.pack('<ddd', *im['t']))
            f.write(struct.pack('<I', im['cam_id']))
            f.write(im['name'].encode('utf-8') + b'\x00')
            f.write(struct.pack('<Q', 0))


def write_ply_xyzrgb(path, xyz, rgb):
    n = len(xyz)
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        "comment generated for DIVSHOT sparse point cloud\n"
        f"element vertex {n}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\n"
        "end_header\n"
    )
    dtype = np.dtype([('x', '<f4'), ('y', '<f4'), ('z', '<f4'),
                      ('red', 'u1'), ('green', 'u1'), ('blue', 'u1')])
    arr = np.empty(n, dtype=dtype)
    arr['x'] = xyz[:, 0]; arr['y'] = xyz[:, 1]; arr['z'] = xyz[:, 2]
    arr['red'] = rgb[:, 0]; arr['green'] = rgb[:, 1]; arr['blue'] = rgb[:, 2]
    with open(path, 'wb') as f:
        f.write(header.encode('ascii'))
        f.write(arr.tobytes())


# ----------------------------------------------------------------------------
# Point cloud filter + voxel downsample
# ----------------------------------------------------------------------------
def voxel_downsample(xyz, rgb, target, voxel0=2.0):
    v = float(voxel0)
    for _ in range(8):
        keys = np.floor(xyz / v).astype(np.int64)
        keys -= keys.min(axis=0)
        dims = keys.max(axis=0) + 1
        # 避免 int64 溢出（一般远达不到）
        lin = (keys[:, 0] * int(dims[1]) + keys[:, 1]) * int(dims[2]) + keys[:, 2]
        uniq, idx = np.unique(lin, return_index=True)
        n = len(uniq)
        if n <= target:
            # 若明显低于目标，缩小体素再试；否则直接返回
            if n >= int(target * 0.75) or v <= 0.05:
                return xyz[idx], rgb[idx], v, n
            v *= (n / target) ** (1 / 3) * 0.95
            continue
        v *= (n / target) ** (1 / 3) * 1.05
    return xyz[idx], rgb[idx], v, len(idx)


def resized_cameras(cameras, max_side):
    """按 max_side 缩放内参；返回新相机列表与 name->(W,H) 映射（按 cam_id）"""
    out = []
    for c in cameras:
        s = min(1.0, max_side / max(c['w'], c['h']))
        w2 = max(1, int(round(c['w'] * s)))
        h2 = max(1, int(round(c['h'] * s)))
        params = list(c['params'])
        if c['model'] == 'PINHOLE':
            params = [params[0] * s, params[1] * s, params[2] * s, params[3] * s]
        elif c['model'] == 'SIMPLE_PINHOLE':
            params = [params[0] * s, params[1] * s, params[2] * s]
        elif c['model'] == 'SIMPLE_RADIAL':
            params = [params[0] * s, params[1] * s, params[2] * s, params[3]]
        elif c['model'] == 'OPENCV':
            params = [params[0] * s, params[1] * s, params[2] * s, params[3] * s] + params[4:]
        else:
            raise SystemExit(f"未处理的相机模型: {c['model']}")
        out.append(dict(c, w=w2, h=h2, params=params))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--colmap-dir', required=True, help='包含 cameras.txt/images.txt/points3D.txt 的目录')
    ap.add_argument('--out', required=True, help='输出目录')
    ap.add_argument('--target-extent', type=float, default=10.0)
    ap.add_argument('--meters-per-unit', type=float, default=None,
                    help='固定物理尺度：1 坐标单位 = N 米（如 45.29，与 DIVSHOT 厂子导出同单位）。给了它就不用 --target-extent')
    ap.add_argument('--max-side', type=int, default=1600)
    ap.add_argument('--init-points', type=int, default=300000)
    ap.add_argument('--keep-unresized', action='store_true', default=True)
    args = ap.parse_args()

    src = Path(args.colmap_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    print('[1/4] 读取 cameras.txt / images.txt ...')
    cameras = parse_cameras(src / 'cameras.txt')
    images = parse_images(src / 'images.txt')
    cam_by_id = {c['cam_id']: c for c in cameras}
    print(f'  cameras={len(cameras)}  images={len(images)}')

    # 相机中心 C = -R^T t
    Rs = [qvec_to_rotmat(im['q']) for im in images]
    centers = np.array([-R.T @ im['t'] for R, im in zip(Rs, images)], dtype=np.float64)
    centroid = centers.mean(axis=0)
    extent = centers.max(axis=0) - centers.min(axis=0)
    raw_extent = float(extent.max())
    if args.meters_per_unit:
        scale = 1.0 / args.meters_per_unit
        print(f'  固定尺度: 1 单位 = {args.meters_per_unit} m (scale={scale:.8f}), 质心={centroid.round(2)}')
    else:
        scale = args.target_extent / raw_extent if raw_extent > 0 else 1.0
        print(f'  归一化: 缩放 {scale:.6f} (目标 max extent={args.target_extent} m), 质心={centroid.round(2)}')
    print(f'  缩放后相机中心 max extent = {raw_extent * scale:.2f} 单位')

    images_norm = []
    for im, R, C in zip(images, Rs, centers):
        C2 = (C - centroid) * scale
        t2 = -R @ C2                      # t' = -R C'
        images_norm.append(dict(im, t=t2))
    cam_centers_norm = np.array([-qvec_to_rotmat(im['q']).T @ im['t'] for im in images_norm])

    # ---------------- 点云 ----------------
    print('[2/4] 读取 points3D.txt（流式，解析约需 1~3 分钟）...')
    xs, ys, zs, rgb, trk, over = read_points3d(src / 'points3D.txt')
    print(f'  读取 {len(xs)} 点' + ('（数组放不下，已截断）' if over else ''))
    xyz = np.stack([xs, ys, zs], axis=1).astype(np.float64)

    # 过滤: XZ 在相机 bbox 外扩 300m；Y（垂直向）放宽到 [-400, 300] 以保留建筑/地形并剔除飞点；
    #       track>=3 去掉只有两视图的噪声三角化点
    cmin, cmax = centers.min(axis=0), centers.max(axis=0)
    m = (np.isfinite(xyz).all(axis=1)
         & (xyz[:, 0] >= cmin[0] - 300) & (xyz[:, 0] <= cmax[0] + 300)
         & (xyz[:, 2] >= cmin[2] - 300) & (xyz[:, 2] <= cmax[2] + 300)
         & (xyz[:, 1] >= -100) & (xyz[:, 1] <= 60)
         & (trk >= 3))
    print(f'  过滤后 {int(m.sum())} 点 (track>=3 且位于场景包围盒内)')
    xyz_f, rgb_f = xyz[m], rgb[m]

    # 在原始米制坐标下做体素抽稀（归一化后再抽稀体素大小不好控）
    print(f'[3/4] 体素抽稀到 ~{args.init_points} 点 ...')
    xyz_s_raw, rgb_s, voxel, n = voxel_downsample(xyz_f.astype(np.float32), rgb_f, args.init_points,
                                                  voxel0=4.0)
    print(f'  体素边长约 {voxel:.2f} m -> {n} 点 (目标 {args.init_points})')
    xyz_s = ((xyz_s_raw.astype(np.float64) - centroid) * scale).astype(np.float32)

    # ---------------- 写出 ----------------
    print('[4/4] 写出 DIVSHOT 数据包 ...')
    ply_coords = xyz_s.astype(np.float32)

    variants = []
    if args.keep_unresized:
        variants.append(('dataset_original', cameras, '.png', False))
    cams_r = resized_cameras(cameras, args.max_side)
    variants.append((f'dataset_{args.max_side}', cams_r, '.jpg', True))

    for name, cams, ext, renamed in variants:
        d = out / name / 'sparse' / '0'
        d.mkdir(parents=True, exist_ok=True)
        (out / name / 'images').mkdir(parents=True, exist_ok=True)
        write_cameras_bin(d / 'cameras.bin', cams)
        ims = []
        for im in images_norm:
            nm = im['name']
            if renamed:
                nm = nm.rsplit('.', 1)[0] + ext
            ims.append(dict(im, name=nm))
        write_images_bin(d / 'images.bin', ims)
        write_ply_xyzrgb(d / 'sparse_pc.ply', ply_coords, rgb_s)
        print(f'  {name}/sparse/0: cameras.bin={(d / "cameras.bin").stat().st_size/1024:.0f}KB, '
              f'images.bin={(d / "images.bin").stat().st_size/1024:.0f}KB, '
              f'sparse_pc.ply={(d / "sparse_pc.ply").stat().st_size/1048576:.1f}MB')

    # resize manifest
    cam_map = {c['cam_id']: c for c in cams_r}
    lines = ['name\ttarget_w\ttarget_h']
    for im in images:
        c = cam_map[im['cam_id']]
        base = im['name'].rsplit('.', 1)[0]
        lines.append(f'{im["name"]}\t{c["w"]}\t{c["h"]}')
    mf_name = f'resize_manifest_{args.max_side}.tsv'
    (out / mf_name).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    if args.max_side == 1600:
        # 默认 1600 版本仍写一份 resize_manifest.tsv，resize_images.py 可直接用
        (out / 'resize_manifest.tsv').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'完成: {out.resolve()}  (manifest: {mf_name})')


if __name__ == '__main__':
    main()
