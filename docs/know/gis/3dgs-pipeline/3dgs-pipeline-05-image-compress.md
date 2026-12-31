--- 
title: 3DGS 航拍全流程 05｜图片压缩：原图压到 3200
date: 2026-12-31 14:10:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - 图片压缩
publish: true
---

四十多 MP 的原图直接训练不现实：几十 GB 到几百 GB，8G 显存也吃不下。DIVSHOT 的 Max Resolution 只会下采样，原图进去了还是费内存。这篇记怎么把图压到长边 3200、为什么选这个档位，以及脚本怎么做到"单文件自包含"。
<!-- more -->

## **1. 为什么要压缩、选多大**

+ 43MP PNG 整套 500~700 GB；原图直接训练 8G 显存吃不消
+ 1600 档明显丢细节；**3200 档**（长边 3200、约 6.7 MP/张、GSD ≈ 3.9 cm/px）是 8G 卡的实用平衡
+ 分辨率只影响渲染清晰度，不影响空三位姿/内参精度（空三用缩图也能算准）

## **2. 输入输出**

+ 输入：原图目录（`00000.png … NNNNN.png` 或统一 5 位编号）
+ 输出：`dataset_3200/images/00000.jpg …`，JPEG q92，宽 3200、高逐张 1660~2444

## **3. 操作步骤**

```bash
pip install pillow
python resize_3200.py --src <原图目录> --out <dataset_3200/images> --workers 12
```

+ 脚本在博客同目录 [`files/resize_3200.py`](./files/resize_3200.py)（也是 `divshot_ready_fix/resize_3200.py`）
+ 按 5 位编号映射尺寸；**缺号会列出缺失样本并退出**
+ 默认跳过已存在（`--overwrite` 强制重缩）
+ 若要别的长边：用 `prepare_divshot.py --max-side N` 生成对应 manifest，再配通用缩图脚本——注意要连 manifest 一起拷

**为什么强调"自包含"**：之前通用脚本要读 `resize_manifest_3200.tsv`，训练机只拷了脚本没拷 manifest → `FileNotFoundError`。`resize_3200.py` 把 7768 张的目标高度表（宽恒 3200）打包内嵌（zlib+base64，uint16 大端，压缩后 14,248 字符），已与 manifest 逐行校验一致，单文件拷过去就能跑。

## **4. 必须配套的两件事**

1. 内参：`dataset_3200/sparse/0`（按同样 max-side 缩放的 `cameras.bin`），缩图与内参必须同档位
2. 图名：统一 `.jpg`，与 `images.bin` 登记的文件名一致（如 `05024.jpg`）
3. 不拆图：后续分块不用复制 15 份，Junction 指向这个完整目录即可（见 [编号 06](./3dgs-pipeline-06-split-blocks.md)）

## **5. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| `FileNotFoundError: resize_manifest_3200.tsv` | 用旧脚本没拷 manifest | 换 `resize_3200.py`（自包含）或把 manifest 一起拷 |
| 缺号报错退出 | 原图编号不连续 | 补齐缺号图或改映射；别硬跳过（会错位） |
| 已缩过想重做 | 默认跳过已存在 | 加 `--overwrite` |
| 缩完训练报尺寸不符 | 缩图档位与 sparse 内参档位不一致 | 确认 images 与 `sparse/0` 都是 3200 档 |
| 8G 显存还是不够 | 3200 档单张 6.8 MP 仍大 | 降 Max Splats 到 1~1.5M，或改 2400 档，或分块（编号 06、07） |
| 个别图旋转 90°/倒了 | 相机带 EXIF 方向 | 缩图时按 EXIF 旋转或统一方向（航片一般无此问题，先抽查） |

::: tip 验证
输出文件数 = 输入文件数；随机抽 3 张看尺寸与内容正常；manifest 行数与图数一致、宽高与实测一致；原图/缩图对比无明显压缩块。
:::
