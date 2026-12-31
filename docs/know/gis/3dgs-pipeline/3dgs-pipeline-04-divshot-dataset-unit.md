--- 
title: 3DGS 航拍全流程 04｜转 DIVSHOT 数据集与单位约定
date: 2026-12-31 14:20:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - COLMAP
 - 种子点
publish: true
---

空三做完只是半成品：要喂给 DIVSHOT 得转成它的 `sparse/0` 数据集，并且把**物理尺度钉死**。这一步最大的坑是单位——之前按相机范围归一化到 10 单位，导致村子模型比厂子小 6.55 倍，排查了好几轮。
<!-- more -->

## **1. 输入输出**

+ 输入：COLMAP 文本目录（`cameras.txt` / `images.txt` / `points3D.txt`）
+ 输出：

```
dataset_{N}/
  images/                     （空目录，缩图输出放这里）
  sparse/0/
    cameras.bin               内参（按长边 N 缩放，图名统一 .jpg）
    images.bin                位姿（保留原编号，同一坐标系）
    sparse_pc.ply             过滤+抽稀后的种子点（xyz float + rgb uchar）
resize_manifest_{N}.tsv       每张图的目标宽高
```

## **2. 操作步骤**

```bash
python prepare_divshot.py --colmap <colmap_txt目录> --out dataset_3200 \
    --max-side 3200 --meters-per-unit 45.29 --init-points 6000000
```

+ `--max-side N`：目标长边（1600/2400/3200 各生成一份）
+ `--meters-per-unit 45.29`：**固定物理尺度**（关键）
+ `--init-points N`：种子点规模（内部按体素抽稀）

脚本做了 5 件事：

1. 读 COLMAP txt，**丢弃 images.txt 的 POINTS2D 和 track**（3DGS 用不到）
2. 内参按 `长边 / 原图长边` 缩放，图名统一 `.jpg`
3. 点云过滤：`track ≥ 3`、XZ 相机包围盒 ±300 m、`Y ∈ [-100, 60]` → 去飞点
4. 体素抽稀到 `--init-points` 规模 → `sparse_pc.ply`
5. 坐标按固定尺度写入 → `images.bin` 与 `sparse_pc.ply` 同坐标系

配套缩图见 [编号 05](./3dgs-pipeline-05-image-compress.md)。

## **3. 单位约定（最重要的一条规则）**

+ DIVSHOT 自己空三导出的隐含单位：**1 单位 = 45.29 m**（厂子 264 张，10.94 单位 = 495 m 航迹，相机到地面 1.82 单位 = 82 m）
+ **绝对不要按相机范围归一化到 10 单位**：2966 m 测区压成 10 单位 → 1 单位 = 296.6 m，模型在按 45.29 m/单位读的平台上只有 1/6.55 大、又扁又薄
+ 正确做法：`--meters-per-unit 45.29`，所有档位（1600/2400/3200）同尺度
+ 旧错误产物只需替换 `sparse/0`，已缩好的图和 manifest 不用重做

**实测对照（旧 10 单位 → 修复版）**

| 项目 | 旧 10 单位版 | 修复版 |
|------|------------|--------|
| 相机范围 | 10.0 单位 | 65.49 单位 |
| 1 单位 | 296.6 m | 45.29 m |
| 相机到地面 | 0.40 单位（薄 4.5 倍） | 2.61 单位（= 118 m，合理） |

## **4. 种子点档位怎么选**

| 档位 | 种子数（4.8 km² 实测） | 体素 | PLY | 用途 |
|------|----------------------|------|-----|------|
| 稀疏 | 282,225 | 3.29 m | ~5~10MB | 整景试跑 |
| 中密 | 1,715,462 | 1.03 m | 24.5 MB | 整景 |
| 稠密 | 4,297,332 | 0.19 m | 61.5 MB | **分块方案采用** |
| 更密 | 6,000,000（参数） | 更小 | 更大 | 更大面积/要求更密 |

经验：种子密度约为输出高斯密度的 1/10（厂房 0.2 km² 用 14.3 万种子即可；村庄要 430 万）。

## **5. DIVSHOT 读数据的规则**

+ 自动识别：`transforms.json/dvs_cameras.json` → nerfstudio；`sparse/` 或 `cameras.bin/txt` → COLMAP；`transforms.csv` → realitycapture；`transforms.xml` → MetaShape
+ 点云：同目录 `sparse_pc.ply`；x/y/z 必须 float，rgb 可选 uchar；也可 `--camera-poses-path` / `--sparse-points-path` 显式指定
+ 真正随机初始化：`--random-points true`（Point Cloud 留空仍会自动找 `sparse_pc.ply`）
+ 支持 SimplePinhole / Pinhole / SimpleRadial / Radial / OpenCV / FullOpenCV / OpenCVFisheye / RadialFisheye

## **6. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| 模型比厂房小很多 | 归一化到 10 单位 | `--meters-per-unit 45.29` 重新生成 |
| 找不到 `sparse_pc.ply` | 输出目录不对/点云为空 | 检查 `dataset_*/sparse/0/`，GUI 点云路径指到它 |
| 农田大片空白 | 低纹理区空三点本身极稀 | 不是调种子能救；换密种子 + 分块（编号 06） |
| 种子变多模型没变密 | MaxSplats 上限没给够 | 种子只是起点，MaxSplats 要一起提（编号 07） |
| 训练"一下结束" | 步数按迭代不按张数 | 见编号 07 的遍数计算 |

::: tip 验证
`cameras.bin` 与 `images.bin` 相机数一致；`sparse_pc.ply` 点数 = 目标种子数。旧版与修复版坐标比值 ≈ 6.549；不同种子档位间 `cameras.bin`/`images.bin` 的 md5 应相同（只点云变）。
:::
