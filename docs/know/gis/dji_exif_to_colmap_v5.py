#!/usr/bin/env python3
"""
DJI EXIF/XMP → COLMAP Binary Converter (v5)
=============================================
从大疆航拍照片中提取 RTK GPS 坐标 + 云台/飞行姿态（XMP），
生成 COLMAP 二进制格式的 cameras.bin + images.bin + points3D.bin，
供 DIVSHOT "External Camera Pose" 直接使用。

v5 改动:
  - **修复相机航向 BUG**: DJI 的 GimbalYawDegree 已是世界系(指北)的绝对航向，
    v4 用 `FlightYawDegree + GimbalYawDegree` 叠加，导致每张图绕竖轴多转了约 90°
    (M3E 下视: FlightYaw=83°, GimbalYaw=-97°, GimbalRoll=180°；只有直接用云台
    yaw/pitch/roll 才能还原正确朝向)。现改为 yaw=gimbal_yaw(缺失才回退 flight_yaw)
  - **优先使用 XMP 自标定内参**: CalibratedFocalLength / CalibratedOpticalCenterX/Y
    (像素单位)，替代 24mm 等效换算的近似焦距 (本样本 3725.15px vs 旧 3520px，视场差 5.8%)

v4 改动:
  - **坐标归一化**: 默认自动将 GPS ENU 坐标平移到原点 + 统一缩放到 ~10m 范围
    (对标 COLMAP SfM 输出的紧凑坐标, 大幅提升 DIVSHOT 训练质量)
  - 新增 --no-normalize 禁用归一化, --target-extent 控制目标范围

v3 改动:
  - **修复 images.bin t 字段 BUG**: 正确计算 t = -R*C (世界→相机平移)，
    而不是直接把 ENU 位置 C 写入 t 字段

v2 改动:
  - 用 piexif 替代 Pillow（纯 Python，无编译依赖）
  - 优先读取 XMP RTK 坐标（厘米级），EXIF GPS 作为后备
  - 读取 GimbalPitch/Yaw/Roll（不再硬编码 -90°）
  - 总姿态 = 机身姿态 + 云台偏转
  - 用 ENU 局部坐标系替代 UTM（更精确，无跨带问题）

用法:
    python dji_exif_to_colmap_v5.py -i D:\\photos\\ -o D:\\output\\
    python dji_exif_to_colmap_v5.py -i D:\\photos\\ -o D:\\output\\ -j 16
    python dji_exif_to_colmap_v5.py -i D:\\photos\\ -o D:\\output\\ --no-normalize

依赖: pip install piexif numpy
"""

import os
import re
import sys
import struct
import argparse
import math
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import piexif

# ────────────────────────────────────────────
#  COLMAP 相机模型编号
# ────────────────────────────────────────────
SIMPLE_PINHOLE = 0
PINHOLE = 1
SIMPLE_RADIAL = 2     # f, cx, cy, k
RADIAL = 3
OPENCV = 4


# ════════════════════════════════════════════
#  坐标转换: WGS84 → ECEF → ENU
# ════════════════════════════════════════════

_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = _WGS84_F * (2 - _WGS84_F)


def latlonalt_to_ecef(lat, lon, alt):
    """WGS84 经纬度高程 → ECEF (x, y, z)"""
    lat_r = math.radians(lat)
    lon_r = math.radians(lon)
    sl, cl = math.sin(lat_r), math.cos(lat_r)
    N = _WGS84_A / math.sqrt(1 - _WGS84_E2 * sl * sl)
    x = (N + alt) * cl * math.cos(lon_r)
    y = (N + alt) * cl * math.sin(lon_r)
    z = (N * (1 - _WGS84_E2) + alt) * sl
    return x, y, z


def ecef_to_enu(x, y, z, ref_lat, ref_lon, ref_alt):
    """ECEF → 局部 ENU (East-North-Up)，以 ref 点为原点"""
    rl = math.radians(ref_lat)
    ro = math.radians(ref_lon)
    sl, cl = math.sin(rl), math.cos(rl)
    so, co = math.sin(ro), math.cos(ro)

    # 参考点 ECEF
    N = _WGS84_A / math.sqrt(1 - _WGS84_E2 * sl * sl)
    xr = (N + ref_alt) * cl * co
    yr = (N + ref_alt) * cl * so
    zr = (N * (1 - _WGS84_E2) + ref_alt) * sl

    dx, dy, dz = x - xr, y - yr, z - zr
    e = -so * dx + co * dy
    n = -sl * co * dx - sl * so * dy + cl * dz
    u = cl * co * dx + cl * so * dy + sl * dz
    return e, n, u


def gps_to_enu(lat, lon, alt, ref_lat, ref_lon, ref_alt):
    """一步: WGS84 lat/lon/alt → 局部 ENU (米)"""
    x, y, z = latlonalt_to_ecef(lat, lon, alt)
    return ecef_to_enu(x, y, z, ref_lat, ref_lon, ref_alt)


# ════════════════════════════════════════════
#  EXIF / XMP 提取
# ════════════════════════════════════════════

def _gps_to_decimal(values, ref):
    """EXIF GPS 三元组 → 十进制度"""
    d = float(values[0][0]) / float(values[0][1]) if isinstance(values[0], tuple) else float(values[0])
    m = float(values[1][0]) / float(values[1][1]) if isinstance(values[1], tuple) else float(values[1])
    s = float(values[2][0]) / float(values[2][1]) if isinstance(values[2], tuple) else float(values[2])
    dec = d + m / 60.0 + s / 3600.0
    return -dec if ref in (b'S', b'W') else dec


def _read_jpeg_size(path):
    """从 JPEG 文件头读取宽高（不依赖 Pillow）"""
    with open(path, 'rb') as f:
        data = f.read(min(os.path.getsize(path), 1024 * 1024))
    i = 0
    while i < len(data) - 9:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB):
            h = struct.unpack('>H', data[i + 5:i + 7])[0]
            w = struct.unpack('>H', data[i + 7:i + 9])[0]
            return w, h
        elif marker in (0xD8, 0xD9):
            i += 2
        elif marker == 0x00 or marker == 0x01:
            i += 2
        else:
            if i + 3 < len(data):
                seg_len = struct.unpack('>H', data[i + 2:i + 4])[0]
                i += 2 + seg_len
            else:
                break
    return 0, 0


def _parse_xmp_dji(raw_bytes):
    """
    从 JPEG 原始字节中提取 DJI XMP 数据。
    返回 dict: {Field: value}
    """
    result = {}
    # 找 XMP 数据 (<?xpacket ... ?> 包裹)
    start = raw_bytes.find(b'<x:xmpmeta')
    if start < 0:
        start = raw_bytes.find(b'<?xpacket')
    if start < 0:
        return result

    end = raw_bytes.find(b'</x:xmpmeta>', start)
    if end < 0:
        end = raw_bytes.find(b'<?xpacket end=', start)
    if end < 0:
        end = len(raw_bytes)
    else:
        end += 20

    xmp_str = raw_bytes[start:end].decode('utf-8', errors='replace')

    # DJI 字段: drone-dji:FieldName="value" 或 rdf:Description 属性
    # 模式1: drone-dji:Field="value"
    for m in re.finditer(r'drone-dji:(\w+)="([^"]+)"', xmp_str):
        result[m.group(1)] = m.group(2)
    # 模式2: Field（无命名空间前缀，在 rdf:Description 里）
    for m in re.finditer(r'(\w+:?\w*)="(.[^"]*)"', xmp_str):
        key = m.group(1)
        if key not in result and any(k in key for k in
                ('Gps', 'Rtk', 'Gimbal', 'Flight', 'Focal', 'Dewarp')):
            result[key] = m.group(2)

    return result


def extract_metadata(image_path):
    """
    从单张 DJI 照片中提取：
    - 图像尺寸
    - GPS (优先 XMP RTK, 后备 EXIF)
    - 云台姿态 (GimbalYaw/Pitch/Roll)
    - 机身姿态 (FlightYaw/Pitch/Roll)
    - 焦距
    """
    result = {
        'image_name': os.path.basename(image_path),
        'width': 0, 'height': 0,
        'lat': None, 'lon': None, 'alt': None,
        'gps_source': None,
        'flight_yaw': None, 'flight_pitch': None, 'flight_roll': None,
        'gimbal_yaw': None, 'gimbal_pitch': None, 'gimbal_roll': None,
        'focal_35mm': None, 'focal_mm': None,
        'cal_f_px': None, 'cal_cx': None, 'cal_cy': None,
        'rtk_std_lat': None, 'rtk_std_lon': None, 'rtk_std_hgt': None,
        'gps_status': None,
        'error': None,
    }

    try:
        with open(image_path, 'rb') as f:
            raw = f.read()
    except Exception as e:
        result['error'] = f"Cannot read file: {e}"
        return result

    # 图像尺寸
    w, h = _read_jpeg_size(image_path)
    result['width'] = w
    result['height'] = h

    # ── XMP (DJI 专用数据) ──
    xmp = _parse_xmp_dji(raw)

    if 'GpsStatus' in xmp:
        result['gps_status'] = xmp['GpsStatus']
    if 'RtkStdLat' in xmp:
        result['rtk_std_lat'] = float(xmp['RtkStdLat'])
    if 'RtkStdLon' in xmp:
        result['rtk_std_lon'] = float(xmp['RtkStdLon'])
    if 'RtkStdHgt' in xmp:
        result['rtk_std_hgt'] = float(xmp['RtkStdHgt'])

    # XMP RTK GPS (厘米级精度，优先)
    if 'GpsLatitude' in xmp:
        try:
            result['lat'] = float(xmp['GpsLatitude'])
            result['lon'] = float(xmp['GpsLongitude'])
            result['alt'] = float(xmp['AbsoluteAltitude'])
            result['gps_source'] = 'XMP_RTK'
        except (ValueError, KeyError):
            pass

    # 飞行姿态 (机身)
    if 'FlightYawDegree' in xmp:
        try: result['flight_yaw'] = float(xmp['FlightYawDegree'])
        except ValueError: pass
    if 'FlightPitchDegree' in xmp:
        try: result['flight_pitch'] = float(xmp['FlightPitchDegree'])
        except ValueError: pass
    if 'FlightRollDegree' in xmp:
        try: result['flight_roll'] = float(xmp['FlightRollDegree'])
        except ValueError: pass

    # 云台姿态 (相机实际朝向)
    if 'GimbalYawDegree' in xmp:
        try: result['gimbal_yaw'] = float(xmp['GimbalYawDegree'])
        except ValueError: pass
    if 'GimbalPitchDegree' in xmp:
        try: result['gimbal_pitch'] = float(xmp['GimbalPitchDegree'])
        except ValueError: pass
    if 'GimbalRollDegree' in xmp:
        try: result['gimbal_roll'] = float(xmp['GimbalRollDegree'])
        except ValueError: pass

    # 注意: XMP 的 FocalLength 是像素焦距(同 CalibratedFocalLength)，不是毫米，别再塞进 focal_mm

    # XMP 自标定内参 (像素单位，DJI 直接写入)
    if 'CalibratedFocalLength' in xmp:
        try: result['cal_f_px'] = float(xmp['CalibratedFocalLength'])
        except ValueError: pass
    if 'CalibratedOpticalCenterX' in xmp:
        try: result['cal_cx'] = float(xmp['CalibratedOpticalCenterX'])
        except ValueError: pass
    if 'CalibratedOpticalCenterY' in xmp:
        try: result['cal_cy'] = float(xmp['CalibratedOpticalCenterY'])
        except ValueError: pass

    # ── EXIF (后备 GPS + 焦距) ──
    try:
        exif_dict = piexif.load(image_path)
    except Exception:
        exif_dict = {}

    # EXIF GPS (后备)
    if result['lat'] is None:
        gps = exif_dict.get('GPS', {})
        if gps:
            try:
                lat_val = gps.get(piexif.GPSIFD.GPSLatitude)
                lat_ref = gps.get(piexif.GPSIFD.GPSLatitudeRef)
                lon_val = gps.get(piexif.GPSIFD.GPSLongitude)
                lon_ref = gps.get(piexif.GPSIFD.GPSLongitudeRef)
                if lat_val and lat_ref and lon_val and lon_ref:
                    result['lat'] = _gps_to_decimal(lat_val, lat_ref)
                    result['lon'] = _gps_to_decimal(lon_val, lon_ref)
                    result['gps_source'] = 'EXIF'
            except Exception:
                pass
        if result['alt'] is None:
            alt_val = gps.get(piexif.GPSIFD.GPSAltitude)
            alt_ref = gps.get(piexif.GPSIFD.GPSAltitudeRef)
            if alt_val:
                try:
                    alt = float(alt_val[0][0]) / float(alt_val[0][1])
                    if alt_ref and int(alt_ref[0]) == 1:
                        alt = -alt
                    result['alt'] = alt
                except Exception:
                    pass

    # EXIF 焦距 (后备)
    if result['focal_35mm'] is None:
        exif_ifd = exif_dict.get('Exif', {})
        fl35 = exif_ifd.get(piexif.ExifIFD.FocalLengthIn35mmFilm)
        if fl35:
            result['focal_35mm'] = float(fl35[0]) / float(fl35[1]) if isinstance(fl35, tuple) else float(fl35)
        fl = exif_ifd.get(piexif.ExifIFD.FocalLength)
        if fl and result['focal_mm'] is None:
            result['focal_mm'] = float(fl[0]) / float(fl[1]) if isinstance(fl, tuple) else float(fl)

    return result


# ════════════════════════════════════════════
#  旋转: DJI 姿态角 → COLMAP 四元数
# ════════════════════════════════════════════

def angles_to_w2c_quat(total_yaw_deg, total_pitch_deg, total_roll_deg):
    """
    将 DJI 总姿态角转换为 COLMAP 世界→相机旋转四元数。

    世界坐标系: ENU (X=East, Y=North, Z=Up)
    相机坐标系: COLMAP (X=right, Y=down, Z=forward)

    DJI 姿态定义:
      - Yaw:   0°=正北, 顺时针为正 (罗盘航向)
      - Pitch: 0°=水平, 负值=朝下, -90°=正射
      - Roll:  0°=水平, 正值=右侧下沉

    三轴云台: pitch/roll 由云台稳定(独立于机身),
             yaw = FlightYaw + GimbalYaw (云台偏航相对机身)
    """
    yaw = math.radians(total_yaw_deg)
    pitch = math.radians(total_pitch_deg)
    roll = math.radians(total_roll_deg)

    # ── 相机前向 (look direction) in ENU ──
    # yaw=0,pitch=0 → North [0,1,0]
    # yaw=90,pitch=0 → East [1,0,0]
    # pitch=-90 → Down [0,0,-1]
    forward = np.array([
        math.sin(yaw) * math.cos(pitch),
        math.cos(yaw) * math.cos(pitch),
        math.sin(pitch),
    ])

    # ── 相机 up (before roll) ──
    # pitch=0 → [0,0,1] (Up)
    # pitch=-90 → [sin(yaw), cos(yaw), 0] (水平, 朝航向方向)
    up = np.array([
        -math.sin(yaw) * math.sin(pitch),
        -math.cos(yaw) * math.sin(pitch),
        math.cos(pitch),
    ])

    # 归一化
    fn = np.linalg.norm(forward)
    if fn < 1e-10:
        forward = np.array([0, 1, 0])
    else:
        forward /= fn

    un = np.linalg.norm(up)
    if un < 1e-10:
        # 万向锁: pitch 接近 ±90°, 用 yaw 方向作为 up
        up = np.array([math.sin(yaw), math.cos(yaw), 0])
    else:
        up /= un

    # ── right = forward × up (ENU 右手系) ──
    right = np.cross(forward, up)
    rn = np.linalg.norm(right)
    if rn < 1e-10:
        right = np.array([1, 0, 0])
    else:
        right /= rn
    # 重新正交化 up
    up = np.cross(right, forward)

    # ── 应用 roll (绕 forward 轴旋转) ──
    cr, sr = math.cos(roll), math.sin(roll)
    right_r = cr * right - sr * up
    up_r = sr * right + cr * up

    # ── 构建 camera-to-world 旋转矩阵 ──
    # COLMAP: X=right, Y=down, Z=forward
    # 列向量 = 相机轴在世界坐标系中的方向
    R_c2w = np.column_stack([right_r, -up_r, forward])

    # 世界→相机 = 相机→世界的转置
    R_w2c = R_c2w.T

    # ── 旋转矩阵 → 四元数 (Hamilton 约定) ──
    qw, qx, qy, qz = rotmat_to_quat(R_w2c)
    return qw, qx, qy, qz, R_w2c


def rotmat_to_quat(R):
    """旋转矩阵 → Hamilton 四元数 (w, x, y, z)"""
    trace = R[0, 0] + R[1, 1] + R[2, 2]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        qw = 0.25 * s
        qx = (R[2, 1] - R[1, 2]) / s
        qy = (R[0, 2] - R[2, 0]) / s
        qz = (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        qw = (R[2, 1] - R[1, 2]) / s
        qx = 0.25 * s
        qy = (R[0, 1] + R[1, 0]) / s
        qz = (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        qw = (R[0, 2] - R[2, 0]) / s
        qx = (R[0, 1] + R[1, 0]) / s
        qy = 0.25 * s
        qz = (R[1, 2] + R[2, 1]) / s
    else:
        s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        qw = (R[1, 0] - R[0, 1]) / s
        qx = (R[0, 2] + R[2, 0]) / s
        qy = (R[1, 2] + R[2, 1]) / s
        qz = 0.25 * s
    return qw, qx, qy, qz


# ════════════════════════════════════════════
#  COLMAP Binary 格式写入
# ════════════════════════════════════════════

def write_cameras_bin(path, cameras):
    """写入 cameras.bin — cameras: [(cam_id, model_id, w, h, params)]"""
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(cameras)))
        for cam_id, model_id, w, h, params in cameras:
            f.write(struct.pack('<I', cam_id))
            f.write(struct.pack('<I', model_id))
            f.write(struct.pack('<Q', w))
            f.write(struct.pack('<Q', h))
            for p in params:
                f.write(struct.pack('<d', p))


def write_images_bin(path, images):
    """写入 images.bin — images: [(img_id, qw, qx, qy, qz, tx, ty, tz, cam_id, name)]"""
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(images)))
        for img_id, qw, qx, qy, qz, tx, ty, tz, cam_id, name in images:
            f.write(struct.pack('<I', img_id))
            f.write(struct.pack('<dddd', qw, qx, qy, qz))
            f.write(struct.pack('<ddd', tx, ty, tz))
            f.write(struct.pack('<I', cam_id))
            f.write(name.encode('utf-8') + b'\x00')
            f.write(struct.pack('<Q', 0))  # 0 个 2D 特征点


def write_empty_points3d_bin(path):
    """写入空点云 (DIVSHOT 兼容)"""
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', 0))


# ════════════════════════════════════════════
#  主处理流程
# ════════════════════════════════════════════

PROGRESS_INTERVAL = 200


def process_images(image_dir, output_dir, num_workers=8, existing_points=None,
                   do_normalize=True, target_extent=10.0):
    """
    主处理:
    1. 扫描所有图片
    2. 多线程提取 EXIF/XMP
    3. GPS → ENU 局部坐标, 姿态 → 四元数
    4. 坐标归一化 (居中+缩放)
    5. 写入 COLMAP 二进制文件
    """
    image_dir = Path(image_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # ── 扫描图片 ──
    exts = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.dng'}
    image_files = sorted([
        f for f in image_dir.iterdir()
        if f.suffix.lower() in exts and not f.name.startswith('.')
    ])
    if not image_files:
        print(f"[ERROR] 在 {image_dir} 中未找到图片")
        return

    print(f"[INFO] 找到 {len(image_files)} 张图片")

    # ── 多线程提取元数据 ──
    all_meta = []
    failed = []
    processed = 0

    print(f"[INFO] 使用 {num_workers} 线程提取 EXIF/XMP ...")
    with ThreadPoolExecutor(max_workers=num_workers) as pool:
        futures = {pool.submit(extract_metadata, str(p)): p for p in image_files}
        for fut in as_completed(futures):
            meta = fut.result()
            processed += 1
            if meta['error']:
                failed.append((meta['image_name'], meta['error']))
            else:
                all_meta.append(meta)
            if processed % PROGRESS_INTERVAL == 0:
                print(f"  EXIF 进度: {processed}/{len(image_files)}")

    print(f"[INFO] 成功提取 {len(all_meta)} 张, 失败 {len(failed)} 张")
    if failed:
        for name, err in failed[:5]:
            print(f"  [WARN] {name}: {err}")
        if len(failed) > 5:
            print(f"  ... 等 {len(failed) - 5} 条")

    # ── 过滤有效数据 ──
    valid = []
    no_gps = 0
    no_attitude = 0

    for m in all_meta:
        if m['lat'] is None or m['lon'] is None:
            no_gps += 1
            continue
        # 云台姿态必须 (pitch 至少要有)
        if m['gimbal_pitch'] is None and m['flight_pitch'] is None:
            no_attitude += 1
            continue
        valid.append(m)

    print(f"[INFO] 有效数据: {len(valid)} 张")
    if no_gps:
        print(f"  - 缺少 GPS: {no_gps}")
    if no_attitude:
        print(f"  - 缺少姿态: {no_attitude}")

    if not valid:
        print("[ERROR] 无有效数据")
        return

    # ── GPS 统计 ──
    rtk_count = sum(1 for m in valid if m['gps_source'] == 'XMP_RTK')
    print(f"[INFO] GPS 来源: RTK={rtk_count}, EXIF={len(valid) - rtk_count}")
    if rtk_count > 0:
        sample = next(m for m in valid if m['rtk_std_lat'] is not None)
        print(f"  RTK 精度: Lat±{sample['rtk_std_lat']:.4f}m, "
              f"Lon±{sample['rtk_std_lon']:.4f}m, "
              f"Hgt±{sample['rtk_std_hgt']:.4f}m")

    # ── ENU 原点 (第一张有效照片) ──
    first = valid[0]
    ref_lat = first['lat']
    ref_lon = first['lon']
    ref_alt = first['alt'] if first['alt'] is not None else 0.0

    print(f"[INFO] ENU 原点: lat={ref_lat:.8f}, lon={ref_lon:.8f}, alt={ref_alt:.2f}m")

    # ── 相机内参 ──
    w, h = first['width'], first['height']
    focal_35 = first['focal_35mm']
    focal_mm = first['focal_mm']
    cal_f_px = first['cal_f_px']

    # 计算 pixel focal length (优先 XMP 自标定值，像素单位)
    if cal_f_px is not None and cal_f_px > 0:
        f_px = cal_f_px
        cam_source = f"XMP CalibratedFocalLength={cal_f_px:.2f}px"
    elif focal_35 is not None and w > 0:
        f_px = w * focal_35 / 36.0
        cam_source = f"35mm等效={focal_35}mm"
    elif focal_mm is not None and w > 0:
        # 传感器宽度推算: DJI M3E 主摄传感器 17.3mm 宽
        # 通用后备: 用 36mm * focal_mm / focal_35
        sensor_w = 17.3  # 常见 1 英寸传感器
        f_px = w * focal_mm / sensor_w
        cam_source = f"实际焦距={focal_mm}mm, 传感器宽={sensor_w}mm"
    else:
        # 最后后备: 用图像对角线估算
        f_px = max(w, h) * 1.2
        cam_source = "估算(对角线×1.2)"

    cx = first['cal_cx'] if first['cal_cx'] is not None else w / 2.0
    cy = first['cal_cy'] if first['cal_cy'] is not None else h / 2.0
    k = 0.0

    print(f"[INFO] 相机内参: f={f_px:.1f}px, cx={cx:.1f}, cy={cy:.1f}, "
          f"({w}x{h}, {cam_source})")

    # ── 构建 COLMAP 数据 ──
    camera_id = 1
    cameras = [(camera_id, SIMPLE_RADIAL, w, h, [f_px, cx, cy, k])]

    # Pass 1: 计算所有 ENU 位置 + 姿态
    print(f"[INFO] 计算 ENU 位置和姿态 ...")
    pose_data = []  # [(e, n, u, qw, qx, qy, qz, R_w2c, meta), ...]

    for idx, m in enumerate(valid):
        alt = m['alt'] if m['alt'] is not None else ref_alt
        e, n, u = gps_to_enu(m['lat'], m['lon'], alt, ref_lat, ref_lon, ref_alt)

        if m['gimbal_pitch'] is not None:
            total_pitch = m['gimbal_pitch']
        else:
            total_pitch = m['flight_pitch'] if m['flight_pitch'] is not None else -90.0

        if m['gimbal_roll'] is not None:
            total_roll = m['gimbal_roll']
        else:
            total_roll = m['flight_roll'] if m['flight_roll'] is not None else 0.0

        # v5: DJI GimbalYawDegree 是世界系绝对航向(带 roll=180 翻转)，不能与 FlightYaw 相加
        if m['gimbal_yaw'] is not None:
            total_yaw = m['gimbal_yaw']
        else:
            total_yaw = m['flight_yaw'] if m['flight_yaw'] is not None else 0.0

        qw, qx, qy, qz, R_w2c = angles_to_w2c_quat(total_yaw, total_pitch, total_roll)

        pose_data.append({
            'enu': np.array([e, n, u]),
            'qw': qw, 'qx': qx, 'qy': qy, 'qz': qz,
            'R_w2c': R_w2c,
            'name': m['image_name'],
        })

        if (idx + 1) % PROGRESS_INTERVAL == 0:
            print(f"  ENU 进度: {idx + 1}/{len(valid)}")

    # ── 坐标归一化: 居中 + 缩放到紧凑范围 (对标 COLMAP SfM 输出) ──
    all_enu = np.array([d['enu'] for d in pose_data])
    centroid = np.mean(all_enu, axis=0)
    raw_extent = np.max(np.max(all_enu, axis=0) - np.min(all_enu, axis=0))

    if do_normalize and raw_extent > 0:
        scale = target_extent / raw_extent
        print(f"[INFO] 坐标归一化:")
        print(f"  原始范围: {raw_extent:.1f}m → 目标范围: {target_extent:.1f}m")
        print(f"  缩放因子: {scale:.4f}")
        print(f"  质心 ENU: ({centroid[0]:.1f}, {centroid[1]:.1f}, {centroid[2]:.3f})")
    else:
        scale = 1.0
        centroid = np.zeros(3)
        print(f"[INFO] 跳过坐标归一化 (保持原始 ENU 坐标)")

    # Pass 2: 归一化后计算 t = -R*C, 构建 images_out
    print(f"[INFO] 计算位姿 (t = -R*C) ...")
    images_out = []

    for idx, d in enumerate(pose_data):
        # 归一化 ENU 位置
        enu_norm = (d['enu'] - centroid) * scale

        # t = -R * C (COLMAP 世界→相机平移)
        t_vec = -d['R_w2c'] @ enu_norm

        image_id = idx + 1
        images_out.append((
            image_id,
            d['qw'], d['qx'], d['qy'], d['qz'],
            float(t_vec[0]), float(t_vec[1]), float(t_vec[2]),
            camera_id,
            d['name'],
        ))

        if (idx + 1) % PROGRESS_INTERVAL == 0:
            print(f"  位姿进度: {idx + 1}/{len(valid)}")

    # ── 写入文件 ──
    cameras_path = output_dir / 'cameras.bin'
    images_path = output_dir / 'images.bin'
    points_path = output_dir / 'points3D.bin'

    print(f"[INFO] 写入 cameras.bin ...")
    write_cameras_bin(str(cameras_path), cameras)

    print(f"[INFO] 写入 images.bin ({len(images_out)} 张)...")
    write_images_bin(str(images_path), images_out)

    # 点云: 优先复制已有的 COLMAP 模型点云, 否则写空
    if existing_points and Path(existing_points).exists():
        import shutil
        shutil.copy2(existing_points, str(points_path))
        psize = points_path.stat().st_size
        print(f"[INFO] 复制点云: {existing_points} ({psize / 1024:.0f} KB)")
    else:
        print(f"[INFO] 写入空 points3D.bin (DIVSHOT 随机初始化高斯球)...")
        write_empty_points3d_bin(str(points_path))

    # ── 汇总 ──
    total_size = (
        cameras_path.stat().st_size +
        images_path.stat().st_size +
        points_path.stat().st_size
    )

    # 坐标范围统计 (t = -R*C, 注意 t ≠ 相机位置)
    xs = [img[5] for img in images_out]
    ys = [img[6] for img in images_out]
    zs = [img[7] for img in images_out]

    print(f"\n{'=' * 60}")
    print(f"[完成] 输出目录: {output_dir}")
    print(f"  总图片: {len(image_files)}")
    print(f"  成功导出: {len(valid)} 张")
    print(f"  RTK 定位: {rtk_count} 张")
    print(f"  文件大小: {total_size / 1024:.1f} KB")
    if do_normalize:
        print(f"  坐标归一化: 原 {raw_extent:.0f}m → 目标 {target_extent:.0f}m, 缩放 {scale:.4f}x")
    print(f"  t 向量范围 (世界→相机平移):")
    print(f"    X: {min(xs):.2f} ~ {max(xs):.2f}")
    print(f"    Y: {min(ys):.2f} ~ {max(ys):.2f}")
    print(f"    Z: {min(zs):.2f} ~ {max(zs):.2f}")
    print(f"\n  DIVSHOT 用法:")
    print(f"    1. 新建训练 → 勾选 External Camera Pose")
    print(f"    2. Camera Pose → 拖入文件夹或选 images.bin")
    print(f"    3. Point Cloud → 留空 或 选 points3D.bin")
    print(f"{'=' * 60}")


def main():
    parser = argparse.ArgumentParser(
        description='DJI EXIF/XMP → COLMAP Binary (v5)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python dji_exif_to_colmap_v5.py -i D:/photos/ -o D:/output/
  python dji_exif_to_colmap_v5.py -i D:/photos/ -o D:/output/ -j 16
  python dji_exif_to_colmap_v5.py -i D:/photos/ -o D:/output/ -p D:/colmap/sparse/0/points3D.bin
  python dji_exif_to_colmap_v5.py -i D:/photos/ -o D:/output/ --no-normalize
  python dji_exif_to_colmap_v5.py -i D:/photos/ -o D:/output/ --target-extent 5.0
        """
    )
    parser.add_argument('-i', '--input', required=True,
                        help='输入图片文件夹')
    parser.add_argument('-o', '--output', required=True,
                        help='输出 COLMAP 文件目录')
    parser.add_argument('-j', '--jobs', type=int, default=8,
                        help='并行线程数 (默认 8)')
    parser.add_argument('-p', '--points', default=None,
                        help='已有的 points3D.bin (可选, 加速 DIVSHOT 初始化)')
    parser.add_argument('--no-normalize', action='store_true',
                        help='禁用坐标归一化 (保持原始 GPS 尺度)')
    parser.add_argument('--target-extent', type=float, default=10.0,
                        help='归一化目标范围 (米), 默认 10.0')

    args = parser.parse_args()
    process_images(args.input, args.output, num_workers=args.jobs,
                   existing_points=args.points,
                   do_normalize=not args.no_normalize,
                   target_extent=args.target_extent)


if __name__ == '__main__':
    main()
