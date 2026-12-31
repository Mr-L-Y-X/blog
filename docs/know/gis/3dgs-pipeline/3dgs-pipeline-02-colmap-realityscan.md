--- 
title: 3DGS 航拍全流程 02｜空三方案 A：RealityScan 2.2 软件空三
date: 2026-12-31 14:40:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - RealityScan
 - COLMAP
 - 空中三角测量
 - DIVSHOT
publish: true
---

空三有两条路：软件 SfM 和 EXIF 脚本。**精度优先选软件空三**——RealityScan 2.2 做真正的多视几何 + 光束法平差，位姿、内参、畸变一起优化，还附带稀疏点云当初始高斯。这篇只记从对齐到导出 COLMAP 的操作与踩坑。
<!-- more -->

## **1. 结论与适用**

+ 无 RTK / RTK 漂移 / 大场景 / 要真实点云 → **RealityScan 2.2，首选**
+ 几十~几百张带 RTK 的规则航带 → 可以走 [编号 03 的 EXIF 脚本](./3dgs-pipeline-03-colmap-exif-script.md)，秒级出位姿
+ 软件安装与许可：Epic Launcher 安装；年收入 < 100 万美元免费；2.2 新增 AMD HIP 支持（NVIDIA/AMD 可混插并行）

## **2. 操作步骤**

### 2.1 建工程与导入

RealityScan → 新建工程 → 导入全部图片，确认张数 = 图片总数。

### 2.2 对齐（Alignment）设置

+ `ALIGNMENT → Alignment Settings → Advanced → GPU acceleration = Enable`（GPU 只加速特征检测/匹配）
+ 多卡：`App Settings → GPUs to use` 选择
+ 环境变量：`CR_ENABLE_CUDA` 默认 1（设 0 会报 0 个 CUDA 设备）；`CR_CUDA_DEVICES` 限制卡
+ 内存估算 ≈ `特征数 × 图数 × 200B`（默认 40k 特征/图，2000 张 ≈ 16 GB）。不够就降：Feature detection quality / Max features per mpx / Max features per image / Image downscale factor；先用 Draft mode 验连通性

### 2.3 跑对齐并检查

对齐时 CPU 100%、GPU 只有开头一段忙是正常的——**SfM 平差本身是 CPU 多线程**。跑完后看相机数是否接近图片总数、相机网络形状是否和航带一致、有没有明显错位。

### 2.4 导出 COLMAP

导出面板选 **`COLMAP`**，得到标准 `sparse/0` 目录（Text/ASCII）：`cameras.txt`、`images.txt`、`points3D.txt`。

备选导出：

| 导出 | 走 DIVSHOT 哪个解析器 | 说明 |
|------|----------------------|------|
| **COLMAP（首选）** | `inputDataFromColmap` → txt 解析 | 在 `parent(imagePath)/sparse/0` 或 `/sparse` 找 `cameras.txt` + `images.txt`；`points3D` 缺失不报错 |
| Radiance Fields Transformation File | nerfstudio | `transforms.json`：`file_path` + `transform_matrix` + `fl_x/fx/cx/cy/k1..k6`，按 json 所在目录找图 |
| OpenCV-compliant Internal/External Camera Parameters | realitycapture | CSV 表头 `#name,x,y,alt,heading,pitch,roll,f,px,py,k1,k2,k3,k4,t1,t2`，文件名改 `transforms.csv`，`fx = f*max(w,h)/36` |

> 不要选只有 7 列的 Omega/Phi/Kappa、Yaw/Pitch/Roll CSV：缺焦距/畸变，DIVSHOT 解析器直接抛错。

### 2.5 整理给下一阶段

整理成 `dataset/sparse/0/{cameras.txt, images.txt}`，交给 [编号 04](./3dgs-pipeline-04-divshot-dataset-unit.md) 转 DIVSHOT bin。

## **3. 踩过的坑**

| 问题 | 原因 | 解决 |
|------|------|------|
| 找不到 "COLMAP Text" | 面板里名字就是 `COLMAP` | 选 `COLMAP`；实在没有再选 transforms.json / CSV |
| 选了 7 列姿态 CSV 后 DIVSHOT 报错 | 缺焦距/畸变 | 改用 COLMAP 或 OpenCV-compliant CSV |
| 对齐慢、CPU 100% 而 GPU 很闲 | SfM 平差是 CPU 多线程 | 正常；降特征数/降采样或换更快机器 |
| 内存爆 | 特征数×图数×200B | 降 max features、缩图、Draft mode、分批 |
| 对齐后相机数 < 图片数 | 航带稀疏/重叠不足/图糊 | 提高重叠、降质量门槛、剔除模糊过曝图 |
| 点云很稀（低纹理农田） | 空三在低纹理区本来就提不出点 | 正常现象，后期靠密种子/分块，不是空三失败 |

::: tip 验证
`cameras.txt` 内参数量 = 相机数；`images.txt` 条数 = 相机数（DIVSHOT 的 txt 解析按每 2 行一条、首行恰好 10 个 token）。抽一张核对相机中心范围与测区量级一致；点云包围盒覆盖测区。
:::

## **4. 用导出结果喂 DIVSHOT**

DIVSHOT 的 `inputDataFromColmap` 在 `parent(imagePath)/sparse/0` 或 `/sparse` 下找 `cameras.txt` + `images.txt`；`points3D` 缺失不报错；支持 SIMPLE_PINHOLE/PINHOLE/SIMPLE_RADIAL/OPENCV/FULL_OPENCV/OPENCV_FISHEYE/Radial 等模型。更推荐走编号 04 转成 bin，便于同步缩放内参与统一单位。
