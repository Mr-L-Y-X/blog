--- 
title: 3DGS 航拍全流程 03｜空三方案 B：EXIF 脚本伪造 COLMAP
date: 2026-12-31 14:30:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - COLMAP
 - Python
 - 大疆
 - EXIF
 - 空中三角测量
publish: true
---

不想开软件、或者只有带 RTK 的规则航带时，可以用 Python 脚本直接读 DJI 照片的 XMP（RTK 位置、云台姿态、自标定内参），**伪造一套完整 COLMAP 空三结果**。实测 264 张 1.44 秒跑完。但这条路踩过 4 个大坑，这篇把它们说清楚。
<!-- more -->

## **1. 原理：脚本到底在做什么**

不是"导出点坐标"，而是直接写出 COLMAP 的 `cameras.bin` / `images.bin` / `points3D.bin`（空），跳过 SfM：

+ **位置**：XMP 经纬高（RTK）→ 局部 ENU 坐标 → 相机中心 C
+ **姿态**：`GimbalYawDegree / GimbalPitchDegree / GimbalRollDegree` → 旋转 R_w2c
+ **内参**：`CalibratedFocalLength`（像素）/ `CalibratedOpticalCenterX/Y`
+ **平移**：`t = -R_w2c · C`（关键公式）
+ 点云写空（8 字节），让 DIVSHOT 用稀疏点/随机初始化

主脚本：`dji_exif_to_colmap_v5.py`（SDK 仓库同目录提供，历史版本看 git）。

## **2. 操作步骤**

```bash
pip install -r requirements.txt
python dji_exif_to_colmap_v5.py <图片目录> -o <输出目录>
```

输出 `cameras.bin` / `images.bin` / `points3D.bin`，之后交给 [编号 04](./3dgs-pipeline-04-divshot-dataset-unit.md) 的 `prepare_divshot.py`。

## **3. 四个必看的坑**

| # | 坑 | 表现 | 修复 |
|---|----|------|------|
| 1 | `images.bin` 的 t 直接写 ENU 坐标 | 相机全乱 | 必须 `t = -R_w2c · C` |
| 2 | 坐标归一化到 ~10 m（v4） | 与 DIVSHOT 单位不一致，整体缩放错 | **不要归一化**，用 `--meters-per-unit 45.29` 固定尺度（编号 04） |
| 3 | **航向叠加**：`total_yaw = flight_yaw + gimbal_yaw` | 每张图绕竖轴多转 ~90°，位置对但画面不重叠、高斯糊成一团 | `GimbalYawDegree` 本身是**绝对航向，不能相加**；直接取 gimbal yaw/pitch/roll。下视 `GimbalRoll=180` 是相机倒装，属正常 |
| 4 | 用 35mm 等效算焦距（3520px） | 视场差 5.8% | 优先用 XMP `CalibratedFocalLength`（实测 3725.15px）与 `CalibratedOpticalCenterX/Y`（2640/1978） |

> 实测样本（264 张）：245 张下视 pitch=-90/roll=180，19 张倾斜 pitch=-45/roll=0；高度变化仅 0.67 m——高度没病，别先怀疑高度。

## **4. 怎么验证位姿是对的**

1. **图像上方方向 vs 相邻 RTK 航迹方向**：中位误差应 < 1°（v4 实测 98.3° 一眼错；v5 为 0.7°）
2. **与 DIVSHOT 原生 SfM 对齐**（1 DIVSHOT 单位 = 45.29 m）：
   + 水平位置残差中位 0.41 m / p90 0.61 m（很准）
   + 航向中位 0.45° 级、roll 0.45°
   + 高度残差有 ~2 m 级抖动（SfM 高程本身如此，可接受）
   + 焦距差约 -1.55%
   + SfM 点云几何正常（地面在相机下约 70 m、水平范围合理）
3. 首张图 2D 观测重投影中位误差 < 0.1 px 级

## **5. 常见问题**

| 问题 | 解决 |
|------|------|
| 图片不重叠/成图乱糊 | 先查航向是否叠加（坑 3），再查 t 公式（坑 1） |
| 视场不对/边缘拉伸 | 查内参是否用了 XMP `Calibrated*`（坑 4） |
| 模型尺度不对 | 查是否被归一化（坑 2），见编号 04 |
| 个别图无 XMP | 跳过/报错：检查混入的非 DJI 图或损坏图 |
| 找不到脚本 | SDK 仓库 `tools/dji-exif-to-colmap/dji_exif_to_colmap_v5.py`，只留最新版 |

::: warning 什么时候别用脚本
无 RTK、RTK 漂移、上千张大场景 → 用 [RealityScan（编号 02）](./3dgs-pipeline-02-colmap-realityscan.md)。脚本给的是相机位姿，没有真实稀疏点云；RTK 系统误差（如高程 2 m 抖动）在正射场景影响小，精细建模时要评估。
:::
