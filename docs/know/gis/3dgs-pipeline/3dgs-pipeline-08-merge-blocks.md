--- 
title: 3DGS 航拍全流程 08｜合并分块结果：按归属裁剪
date: 2026-12-31 13:40:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - PLY
publish: true
---

每块训练时都往外长了一圈（halo），合并时就要沿原分界线裁回去。原则只有一句：**按高斯中心离哪个聚类中心最近来定归属，只留自己的，每颗恰好出现一次。**
<!-- more -->

## **1. 原理**

+ 读 `blocks_index.json` 里每块的聚类中心（xz）
+ 按每颗高斯的中心 (x, z) 找**最近的聚类中心** → 判定归属块
+ 只保留 `owner == 本块号` 的高斯 → halo 区、越界漂移、块间重复自动丢弃
+ 裁剪线就是分块时的原 Voronoi 分界线；各块同坐标系，直接拼
+ 只依赖 x/y/z 三列，流式两遍（memmap），内存占用小

## **2. 输入输出**

+ 输入：15 块 `splats.ply`（或先训完的部分块 PLY）+ `blocks_index.json`
+ 输出：一份合并 PLY（保留第一块 header 属性布局，只改 vertex 数）

## **3. 用法**

```bash
# ① 15 块齐全，每目录一个 .ply 自动识别
python merge_blocks.py --index blocks/blocks_index.json --inputs-dir out -o merged.ply

# ② 显式按 index 块顺序给 15 个 PLY
python merge_blocks.py --index blocks/blocks_index.json out/block_01/result.ply ... -o merged.ply

# ③ 目录内文件名固定
python merge_blocks.py --index blocks/blocks_index.json --inputs-dir out --ply-name splats.ply -o merged.ply

# ④ 只合并部分块（先训完的几块预览）
python merge_blocks.py --index blocks/blocks_index.json splats01.ply splats02.ply -o merged_01_02.ply
```

**④ 的机制**：显式给的输入 < 15 个时，按每份高斯的归属做**多数票**识别所属块（要求 ≥ 50%，同一块出现两次报错），只保留这些块 owner 的高斯。脚本见 [`files/merge_blocks.py`](./files/merge_blocks.py)。

实测：`merged_01_02.ply` 5,372,130 颗（block_01 留 2,723,652 / 91.5%，block_02 留 2,648,478 / 88.4%），1.27 GB，3.6 s。

## **4. 关键参数**

| 参数 | 说明 |
|------|------|
| `--index` | `blocks_index.json`（用全精度 `camera_cluster_centroid_units`） |
| `--inputs-dir` / `--ply-name` | 每块一个目录时 |
| `-o / --output` | 输出 PLY |
| 位置参数 | 显式 PLY 路径（15 个按块序；< 15 个自动多数票） |

## **5. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| 合并后有重影/双层墙 | 按 bbox 裁或按透明度交叉淡化 | **禁止**这两种；必须按中心归属硬裁，每颗只留一份 |
| 接缝有缝/带缺口 | 没开 margin/halo，或缺某块 | 回编号 06；确认 15 块齐全 |
| 某块保留比例 < 40%（告警） | 输出越界/归属错/块号配错 | 看告警；多数票会报重复块 |
| halo 区高斯没了 | 正常：halo 只用于训练，合并裁掉了 | 无需处理 |
| 边界归属差 1~22 个点 | 聚类中心被四舍五入 | 用全精度 `camera_cluster_centroid_units`（已改） |
| 15 个路径顺序错 | 与 index 块序不一致 | 按 index 顺序给；或用 < 15 的多数票 |

::: tip 验证
种子模拟：合并后行数 == 核心种子合计（5,028,519 → 4,297,332），逐块保留 == 该块 `seed_points_core`。随机抽 1000 颗核对归属 == 最近聚类中心。接缝两侧密度接近（如 3109 vs 4652，抽样比例一致）。两种输入方式输出 md5 一致。15 块 1.2 GB 合成测试 ~3.5 s。
:::
