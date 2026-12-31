--- 
title: 3DGS 航拍全流程 00｜总览：从航拍照片到可发布 3D Tiles
date: 2026-12-31 15:00:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - 航拍
 - 3D Tiles
 - 高斯泼溅
publish: true
---

这套文档把之前零散踩过的坑收拢成一条可复用的流水线：**航拍照片 → 空三 → DIVSHOT 分块训练 → 瘦身 → 带 LOD 的 3D Tiles → 静态发布**。整套流程在新塘村 7768 张航片（4.8 km²）和厂房 264 张（0.2 km²）上实测跑通，参数与数字只作量级参考，换成自己的数据照着改即可。
<!-- more -->

## **1. 流程总图**

```
航拍原图
  │
  ├─ ① 图片准备                      编号 01
  │
  ├─ ② 空三（二选一）                 编号 02 / 03
  │       A. RealityScan 2.2（Epic，精度优先、首选）
  │       B. EXIF 脚本（带 RTK 时可用、秒级出位姿）
  │
  ├─ ③ 空三数据 → DIVSHOT 数据集        编号 04
  │       固定物理尺度（1 单位 = 45.29 m），绝不按相机范围归一化
  │
  ├─ ④ 图片压缩（长边 3200 / JPEG）       编号 05
  │
  ├─ ⑤ 空三分块：加宽边界 + 保留中心 + 种子 halo   编号 06
  │
  ├─ ⑥ DIVSHOT 分块训练（GUI）           编号 07
  │
  ├─ ⑦ 合并各块结果（按归属裁剪）         编号 08
  │
  ├─ ⑧ 【可选】PUP 剪枝压缩（保留 75%）    编号 09
  │
  ├─ ⑨ 产物 SH 去属性（236B → 56B/颗）    编号 10
  │
  └─ ⑩ 坐标地理化 + LOD 切片 + 静态发布    编号 11
```

> 一句话记住：**先空三，把单位钉死；图压到 3200；切成多个"厂房大小"的块，块边缘多给图和多给种子（出血）；逐块训练；合并只留各块自己的高斯；可选剪枝、SH 截断瘦身；转米制 Z-up、切 LOD、静态发布。**

## **2. 每一步做什么、为什么**

| # | 步骤 | 目的 | 输入 → 输出 |
|---|------|------|-------------|
| 1 | 图片准备 | 摸清张数、尺寸、命名、范围、是否带 RTK | 航拍原图 → 纯图片集 |
| 2 | 空三 | 解算相机位姿 + 内参 + 稀疏点云 | 图片 → COLMAP 格式 |
| 3 | 转 DIVSHOT 数据集 | 包成 DIVSHOT 能吃的 `sparse/0` + 点云，统一单位 | COLMAP → `dataset_*/sparse/0` |
| 4 | 图片压缩 | 显存有限，不能直接吃几十 MP 原图 | 原图 → 长边 3200 JPEG |
| 5 | 分块 | 单个 3M 高斯模型撑不起大场景密度 | 整景 → 15 块 `block_XX` |
| 6 | 训练 | 每块出一个高斯 PLY | 块数据集 → `splats.ply` |
| 7 | 合并 | 拼回整景且接缝无痕 | 多块 PLY → `merged.ply` |
| 8 | PUP 剪枝（可选） | 去掉贡献小的点 | `splats.ply` → 更小 PLY |
| 9 | SH 去属性 | 高阶球谐基本为空，删了几乎无损 | 59 属性 236B → 14 属性 56B |
| 10 | 地理化 + LOD + 发布 | 变成 Cesium 按视角加载的 3D Tiles | PLY → 静态 tileset + glb |

## **3. 关键概念速查**

+ **1 单位 = 45.29 m**：DIVSHOT 原生空三导出的隐含约定（实测 10.94 单位 = 495 m 航迹）。外部空三转进来必须保持这个尺度，否则模型大/小 6.55 倍。→ 编号 04
+ **三套坐标**：COLMAP/RealityScan 空三系（X/Z 水平、**Y 向下**、1 单位 45.29 m）→ DIVSHOT 沿用 → 进 Cesium 前用 `ply_geo.py` 转米制 Z-up。→ 编号 11
+ **分块三要素**：核心（Voronoi 严格不重叠，合并依据）、**图片加宽边界**（margin，训练多给邻块图）、**种子 halo**（分界线外再复制一圈种子，训完裁回）。→ 编号 06
+ **SH 去属性**：59 属性里 `f_rest` 45 个是 SH 高阶项，航拍漫反射能量仅 ~4%，删到 degree 0。→ 编号 10
+ **LOD 必须做**：无 LOD 的 3DGS 瓦片一加载就是全量高斯，几千万颗必卡死。→ 编号 11
+ **遍数而不是步数**：DIVSHOT 每步只随机取 1 张图，步数 ÷ 图数 = 每图被看几遍；大场景单模型极易"每图不到 2 遍"。→ 编号 07

## **4. 通用决策表**

| 情况 | 选择 |
|------|------|
| 航片带 RTK、规则航带、几十~几百张 | EXIF 脚本（编号 03）就够，秒级出位姿 |
| 上千张、大场景、要精度、要真实点云 | RealityScan 2.2（编号 02），首选 |
| 没 RTK / RTK 漂 | RealityScan 或其它 SfM 软件 |
| 测区 < 0.3 km²、8G 显存 | 可尝试单模型（步数要给够）；面积大必须分块 |
| 场景 > 1 km² 或 ≥ 厂房 10 倍面积 | 分块（15 块 = 每块约 0.2 km²、3M 高斯的经验值） |
| 8G 显存 | 每块 MaxSplats 3M 封顶；更大考虑 16G+ |
| 想瘦身 | 先 SH 去属性（无损、必做）；再可选 PUP 保留 75% |
| 要在浏览器加载 | 必须 LOD（编号 11），别直接发全量 PLY |

## **5. 统一约定（所有步骤都遵守）**

+ **版本管理**：脚本用文件名后缀标版本（`xxx_v5.py`），目录只留最新版，历史交给 git
+ **坐标不归一化**：统一用「1 单位 = 45.29 m」固定物理尺度；分块后仍在同一坐标系，便于合并
+ **纯 numpy 流式**：处理大 PLY 分块读写（CHUNK = 500,000），不一次性加载
+ **参数可复现**：固定 seed（如 k-means seed = 42），同输入重复运行结果一致
+ **实测验证优先**：每个改动抽查行数、范围、md5、抽样对比后再往下走

## **6. 文章目录（按序号）**

| 编号 | 文章 | 内容 |
|------|------|------|
| 01 | [图片准备](./3dgs-pipeline-01-image-prep.md) | 航片清点、命名、范围、对照数据 |
| 02 | [空三方案 A：RealityScan 2.2](./3dgs-pipeline-02-colmap-realityscan.md) | 对齐设置、导 COLMAP、踩坑 |
| 03 | [空三方案 B：EXIF 脚本](./3dgs-pipeline-03-colmap-exif-script.md) | `dji_exif_to_colmap_v5.py` 原理、4 个坑、与 SfM 对比 |
| 04 | [转 DIVSHOT 数据集与单位约定](./3dgs-pipeline-04-divshot-dataset-unit.md) | COLMAP → datasets、45.29 m、密种子 |
| 05 | [图片压缩](./3dgs-pipeline-05-image-compress.md) | `resize_3200.py` 用法与显存考虑 |
| 06 | [空三分块：加宽边界、保留中心、种子 halo](./3dgs-pipeline-06-split-blocks.md) | k-means、margin、halo、Junction、接缝量化 |
| 07 | [DIVSHOT 分块训练](./3dgs-pipeline-07-divshot-train.md) | GUI 参数、遍数计算、崩溃排查 |
| 08 | [合并分块结果](./3dgs-pipeline-08-merge-blocks.md) | 归属裁剪、部分块合并 |
| 09 | [PUP 剪枝压缩（可选）](./3dgs-pipeline-09-pup-prune.md) | 环境、源码坑、参数、产物 |
| 10 | [产物 SH 去属性](./3dgs-pipeline-10-sh-optimize.md) | `splat_opt.py`、opacity 预剪、批量脚本 |
| 11 | [坐标地理化、LOD 切片与发布服务](./3dgs-pipeline-11-lod-publish.md) | `ply_geo.py`、切片器对比、静态发布、CesiumJS |

> 用到的脚本都放在本目录 [`files/`](./files/) 下（`prepare_divshot.py`、`resize_3200.py`、`split_blocks.py`、`merge_blocks.py`、`splat_opt.py`、`prepare_pup.py`、`ply_geo.py`、`optimize_blocks.bat`、`demo.html`）。

::: tip 前置阅读
DIVSHOT 是什么、3DGS 原理、RealityScan 空三基础操作，见 [探索3D高斯泼溅](../3dgs.md) 与 [RealityScan 2.2 空三 + DIVSHOT](../3dgs-realityscan.md)。
:::
