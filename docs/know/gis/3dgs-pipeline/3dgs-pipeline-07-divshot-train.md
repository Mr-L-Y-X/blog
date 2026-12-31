--- 
title: 3DGS 航拍全流程 07｜DIVSHOT 分块训练
date: 2026-12-31 13:50:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
publish: true
---

每个 `block_XX` 就是一个独立的 DIVSHOT 数据集，用 GUI 逐块训练即可。这一篇记要填的参数、为什么"步数要除以图数算遍数"，以及那个排查了很久的崩溃报错。
<!-- more -->

## **1. 输入输出**

+ 输入：`block_XX/`（`images` Junction + `sparse/0/{cameras.bin, images.bin, sparse_pc.ply}`）
+ 输出：`splats.ply`（标准 3DGS PLY，59 float 属性，236 B/颗，SH degree 3）

## **2. 操作步骤（GUI）**

1. 打开 DIVSHOT（实测 v2.2.0 GUI），导入 `block_XX` 目录
2. 确认读取到正确张数（如 545）、点云 = 块种子（`sparse_pc.ply`）
3. 填参数（每块统一）：

| 参数 | 值 |
|------|----|
| Max Resolution | 3200 |
| Init Splats | 该块 `seed_points`（如 311,850 / 509,428） |
| Max Splats | 3,000,000 |
| Max Steps | 100,000 |
| Stop Refine | 65,000 |
| Gradient Threshold | 0.001 |
| Grow Fraction | 0.5 |
| Refine Every | 100 |
| SH degree | 3（顶） |

4. 开始训练，等结束，保存输出 `splats.ply` 到各块目录
5. **坐标校验**：输出高斯包围盒应与该块核心范围 ± 0.5 单位一致（飞点不算）
6. 下一块重复，共 15 块

## **3. 核心认知：步数按迭代算，不按张数**

DIVSHOT 每步只随机取 1 张图，**步数 ÷ 图数 = 每张图被看几遍**：

+ 厂房 264 张 × 30k 步 = **113 遍/图**（所以很清晰）
+ 村子 7768 张 × 15k 步 = **1.9 遍/图**（刚热身就结束，糊）
+ 分块后每块 500~800 张 × 100k 步 = 130~190 遍/图 → 与厂房同量级

整景不分的代价：要 100k~300k 步，而且 3M 高斯摊到 4.8 km² 密度仍只有 1 颗/m²。

## **4. 参数怎么调（精度优先，不计性能）**

| 想改善 | 调什么 | 说明 |
|--------|--------|------|
| 上限/密度 | Max Splats ↑（8~12M） | 受显存限制；8G 卡 3M 封顶 |
| 每图遍数 | Max Steps ↑（150k~300k） | 步数 ÷ 图数 = 遍数 |
| 收敛质量 | Stop Refine ≈ 0.6~0.65 × Steps | |
| 精细度 | Refine Every ↓（100）、Gradient Threshold ↓（0.001）、Grow Fraction ↑（0.5） | |
| 空洞 | 密种子（编号 04）或分块（编号 06） | 种子/梯度不足才是空洞主因 |
| 初始化 | `--random-points true` 才是随机；默认读 sparse_pc.ply | 随机不适合大场景补洞 |

## **5. CLI 参考（验证用；GUI 才有断点续训）**

```bash
divshot-studio.exe --input <目录> --output <FILE.ply> --steps 100000 --max-splats 3000000 \
  --max-resolution 3200 --init-splats <块种子数> --sh-degree-end 3 --antialiased --use-gpu
```

+ `--input` 需含 `images` 子目录；**必须绝对路径**（相对路径有 bug：base_path 与 image_path 各拼一次，全加载失败）
+ `--camera-poses-path`（cameras.bin/txt）、`--sparse-points-path`（points3D/ply）
+ 日志会打印 `Found N images in COLMAP dataset` / `Loaded N training views`

## **6. 踩过的坑**

| 问题 | 原因 | 解决 |
|------|------|------|
| 训练崩溃 `panic: called Result::unwrap() on an Err value: CallError` | 驱动/显存/版本/权限 | 顺序：降负载（MaxSplats/分辨率/关 QualityMode）→ 切训练后端 CUDA↔Vulkan → 回退 2.1.0-pre.3 / 2.0.4 / 1.3.1 → 升驱动 → 换卡。官方门槛 RTX 20 系及以上（SM 7.0+） |
| 加载不到图/张数不对 | 相对路径 bug、Junction 失效、图名不符 | 用绝对路径；检查 `images` 与 `images.bin` 一致 |
| 结果又小又扁 | 编号 04 单位错（归一化） | 回编号 04 重新生成数据集 |
| 很糊、农田空 | 每图遍数少 / 种子稀 / 上限小 | 分块 + 步数给够 + 密种子一起看 |
| 分界线处发虚 | 没开 halo/margin | 回编号 06 重分块 |
| 显存 OOM（8G） | 3200 档 + 高 MaxSplats | 降 MaxSplats 到 1~1.5M，或降到 2400 档 |
| 想中止续训 | CLI 无断点参数 | 用 GUI 的断点续训 |

::: tip 验证
`splats.ply` 点数 ≤ MaxSplats；属性 59 个；坐标范围 ≈ 核心 ± 0.5 单位。用查看器看单块无明显飞点、无缺口；前两块可先合并预览（编号 08）。
:::
