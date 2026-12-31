--- 
title: 3DGS 航拍全流程 06｜空三分块：加宽边界、保留中心、种子 halo
date: 2026-12-31 14:00:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - 分块
 - k-means
publish: true
---

大场景单模型训不密：3M 高斯摊到 4.8 km² 只有 1 颗/m²，厂房有 14 颗/m²。切块是唯一解，但直接按矩形切会有接缝。这篇记最后定下来的分法：**保留中心 + 图片加宽边界 + 种子 halo 出血**，合并时再按原分界线裁回。
<!-- more -->

## **1. 为什么要分块**

+ 单模型 3M 上限下：厂房 0.2 km² 有 14.2 颗/m²；4.8 km² 只有 0.94~1.36 颗/m²（差 10~15 倍）
+ 整景要达到厂房密度需 32~45M 高斯（≥ 48 GB 显存）→ 8G 卡只能分块，每块 3M
+ 经验切法：**每块 ≈ 0.15~0.25 km²、15~24 ha、核心图 400~650 张、3M 高斯**

## **2. 分块规则（三要素）**

### 2.1 核心：保留中心，归属依据

+ 对所有相机中心 (x, z) 做 **k-means++，K = 块数，seed 固定**（实测 K=15、seed=42）→ 空间连续、图数平衡的块核心
+ 空聚类重初始化防死锁
+ 块编号按坐标排序（先 z 降序再 x 升序），编号无先后依赖

### 2.2 图片：加宽边界

+ 每块的图 = 本块核心相机 + 距核心相机 ≤ `--margin`（默认 1.1 单位 ≈ 50 m）的**邻块边界相机**
+ 实测每块 517~865 张（核心 384~630），重叠占核心图 14%~37%；每张图至少 1 块、最多 3 块
+ 作用：分界线两侧都有相机监督

### 2.3 种子：Voronoi 核心 + halo 出血

+ 核心种子按最近聚类中心 **Voronoi 严格划分**（不重叠，合计 = 整景种子数）
+ `--seed-halo`（默认 0.5 单位 ≈ 22.6 m）：**分界线外 halo 宽的邻格种子也复制给本块**（判据：最近中心 = 邻块、次近中心 = 本块、margin < halo）
+ 实测每块种子 +11%~26%，15 块合计 5,028,519（重复部分只用于训练，合并时裁掉）

## **3. 为什么加 halo（出血线思路）**

量化接缝时发现：

+ 分界线 7 m 内核心种子中位 61~69 个可见视角（块内部 80~103），其中 **21%~29% 来自线外相机**
+ 线外仍有本块可用相机（中位 15~23 m、p90 32~41 m、最远 38~48 m）
+ 种子只到分界线时，线外靠 densify 迁移，长出来容易虚
+ 加 halo 后两侧各有 22.6 m 种子，实测 halo 种子被本块相机看到中位 62 个视角（p10=36），训得动
+ 合并时沿原分界线裁回 → **裁切线两侧都是块内部质量**，像印刷出血线：多印一圈再裁齐

## **4. 坐标约定**

**不做任何归一化/平移**，15 块全在同一坐标系 → 直接原位合并，各块 `cameras.bin/images.bin` 保留原编号。

## **5. 操作步骤**

```bash
# 1) 分块（不动图片）
python split_blocks.py --sparse-dir <dataset_3200/sparse/0> --out <blocks> \
    --blocks 15 --margin 1.1 --seed-halo 0.5
```

**图片不拆，Junction 共享完整图目录**：

```powershell
New-Item -ItemType Junction -Path E:\gis\images\blocks\block_01\images `
  -Target "E:\gis\images\新塘村三维数据（3200压缩版）\images"
```

+ 实测 DIVSHOT 只加载 `images.bin` 里登记的相机（目录放 845 张只读 545 张），完整目录不会多读图
+ 同盘硬链接备选：`split_blocks.py --out <blocks> --images-src <images> --link-mode hardlink --only-images block_01`
+ 跨盘用 `mklink /D`（需管理员/开发者模式）
+ 目标已存在会失败：先确认再建；旧实体目录先删

每块最终结构：

```
blocks/block_01/
  images/             ← Junction 指向完整图目录
  sparse/0/
    cameras.bin       545 个相机内参
    images.bin        545 个位姿（与整景同一坐标系）
    sparse_pc.ply     311,850 个种子（核心 281,894 + halo 29,956）
  images.txt          本块需要读取的文件名清单
  core_images.txt     仅核心图
```

`blocks_index.json` 关键字段：`seed_points`（= DIVSHOT Init Splats，核心 + halo）、`seed_points_core` / `seed_points_halo`、`camera_cluster_centroid_units`（15 个聚类中心 xz，全精度，合并用）、`core_xz_p005_p995_units`（核心范围，输出校验用）。

## **6. 关键参数**

| 参数 | 默认 | 说明 |
|------|------|------|
| `--blocks` | 按面积定（实测 15） | 每块 ≈ 厂房大小 |
| `--margin` | 1.1 单位（50 m） | 邻块边界相机加宽 |
| `--seed-halo` | 0.5 单位（22.6 m） | 线外种子出血；0 = 关闭 |
| `--seed` | 42 | k-means 可复现 |
| `--meters-per-unit` | 45.29 | 校验/换算 |

脚本见同目录 [`files/split_blocks.py`](./files/split_blocks.py)。

## **7. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| 某块图特别少/多 | k-means 只看相机数、面积不均 | 看块面积与图数表；必要时换 K（实测 517~865 可接受） |
| k-means 空聚类死锁 | 随机中心落空 | 脚本内置空聚类重初始化（已修） |
| Junction 建失败 | 目标已存在/权限 | 确认目标不存在；同盘 Junction、跨盘 `mklink /D` |
| 块输出范围超出核心很多 | 有 halo 正常 | 输出应 ≈ 核心 ± 0.5 单位；合并自动裁 |
| 分界线接缝明显 | 没开 margin/halo，或合并乱裁 | 开 margin + halo；合并严格按归属（编号 08） |
| 解析 `cameras.bin` 出错 | 模型 ID 不同参数个数不同 | 按 `model_id` 查参数个数（PINHOLE=4；SIMPLE_RADIAL=4） |
| 每块要拷一份图？ | 不需要 | Junction 共享完整目录 |

::: tip 验证
核心种子合计 == 整景种子数（严格不重叠）；含 halo 合计 == `sum(seed_points)`。不同运行间 `cameras.bin`/`images.bin` 的 md5 应一致。抽 1200 个核心种子/块：≥ 99.3% 被本块 ≥ 5 图看到、平均 71~89 视角。落盘后在 DIVSHOT 打开 `block_XX`，相机数 = 该块图数（如 545）而非全量 7768。
:::
