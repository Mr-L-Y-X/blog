--- 
title: 3DGS 航拍全流程 10｜产物 SH 去属性
date: 2026-12-31 13:20:00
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
 - 球谐函数
publish: true
---

零成本瘦身，也是最值得做的一步：DIVSHOT 输出的 PLY 每颗 59 个 float（236 字节），其中 45 个是 SH 高阶项。实测航拍漫反射下高阶能量只有基础颜色的 4.1%，删掉后 **236 → 56 字节/颗**，体积约 1/4.2，几乎无损。
<!-- more -->

## **1. 59 个属性是什么**

标准 3DGS PLY，59 个 float：

+ `x, y, z`：位置
+ `f_dc_0..2`：SH 0 阶（基础颜色）
+ `f_rest_0..44`：SH 1~3 阶（45 个）
+ `opacity`：**logit 值**，真实不透明度 = sigmoid(opacity)
+ `scale_0..2`：**log 值**（米制换算要 `+ln(s)`，见编号 11）
+ `rot_0..3`：四元数

实测（merged_01_02，DIVSHOT 输出）：`f_rest` RMS 只有 `f_dc` 的 4.1%；`opacity` sigmoid < 0.05 占 13.3%、< 0.02 占 4.6%。

## **2. 命令**

```bash
# 只看统计
python splat_opt.py merged.ply --stats

# SH 截断到 degree 0（删 f_rest，必做）
python splat_opt.py merged.ply -o merged_sh0.ply --sh-degree 0

# SH 截断 + 剪掉 sigmoid(opacity) < 0.05
python splat_opt.py merged.ply -o merged_sh0_op05.ply --sh-degree 0 --min-opacity 0.05

# PUP 输出（62 属性带法线）→ 去法线回 14 属性
python splat_opt.py merged_pup.ply -o merged_pup_sh0.ply --sh-degree 0 --drop-normals

# 抽样预览（约 100 万颗）
python splat_opt.py merged.ply -o preview.ply --sh-degree 0 --sample 1000000
```

脚本见 [`files/splat_opt.py`](./files/splat_opt.py)；批量脚本 [`files/optimize_blocks.bat`](./files/optimize_blocks.bat) 放 blocks 根目录（与 `splat_opt.py` 同目录），遍历 `block_*` 每块产出 `splats_sh0.ply` 和 `splats_sh0_op05.ply`（`-o` 写同目录，不覆盖 `splats.ply`；纯 ASCII 避免中文编码问题；15 块×2 约半分钟）。

实测产出：`merged_01_02_sh0.ply` 0.30 GB（省 76%）；`merged_01_02_sh0_op05.ply` 4,658,199 颗 0.26 GB（省 79%）。

## **3. 怎么选参数**

| 参数 | 建议 | 依据 |
|------|------|------|
| `--sh-degree 0` | 必做 | 航拍漫反射高阶 SH 基本为空 |
| `--min-opacity 0.02~0.05` | 可选 | 剪掉透明雾；**别 > 0.1**，半透明叠加面会被删 |
| `--drop-normals` | PUP 产物必加 | 62 → 14 属性逐位一致 |
| `--sample N` | 仅预览 | Bernoulli 均匀抽样，别交付 |

## **4. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| 输出文件大小没变 | numpy 多字段索引返回保留原 offsets 的视图，`tobytes()` 仍 236 B/行 | 必须按新 dtype 逐字段拷贝（脚本已处理） |
| PUP 加载 14 属性 PLY 失败 | 官方 `load_ply` 断言 `f_rest` 个数 == 45 | PUP 阶段用原 `splats.ply` 或 62 属性输出；SH 截断放 PUP 之后 |
| 别的工具不认 14 属性 | 个别工具假设 59 属性 | CesiumLab 实测认 14 属性；遇到不认就保留 59 属性、把 `f_rest` 置 0 |
| 剪太狠画面变透明/缺块 | `--min-opacity` 太大 | 用 0.02~0.05，拿不准只做 SH 截断不预剪 |
| 抽样预览不完整 | 抽样本来就只抽样 | 只用于快速看效果 |

::: tip 验证
`--stats` 看截断后行字节 ≈ 56；抽 500 行比对 x/y/z、f_dc、opacity、scale、rot 与源逐位一致；剪枝行数 = 预期（5,372,130 → 4,658,199）；查看器打开与原版对比颜色轮廓一致。
:::
