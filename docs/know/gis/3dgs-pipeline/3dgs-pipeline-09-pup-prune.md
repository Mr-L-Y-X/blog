--- 
title: 3DGS 航拍全流程 09｜PUP 剪枝压缩（可选）
date: 2026-12-31 13:30:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - DIVSHOT
 - PUP
 - 剪枝
publish: true
---

必做的是编号 10 的 SH 去属性；PUP 是"还想再砍点数"时的可选项：用 Fisher 信息剪掉贡献小的高斯，保留 75% 肉眼基本无感。代价是环境麻烦、每块要重新渲染一遍。实测保留 50% 也能看，最终定在保留 75%。
<!-- more -->

## **1. 什么时候用**

+ 可选步骤。每块点数/体积太大、显存带宽吃紧时做
+ 实测保留 75%（`--prune_percent 0.25`）效果可接受；50% 更小但能看出损失，按场景定
+ 仓库：`https://github.com/j-alex-hanson/gaussian-splatting-pup`（4.0 分支 main），脚本 `prune_finetune.py`

## **2. 环境准备（一次）**

+ conda 环境注意是**系统级**安装：`Set-ExecutionPolicy LocalMachine RemoteSigned` + `conda init powershell`
+ CUDA Toolkit 11.8：`CUDA_HOME` 要指到实际安装目录（`C:\Program Files` 下可能是空壳，实测真实在 `E:\CUDA\V118`）
+ torch 用 **pip 装 cu118 wheel**（conda `pytorch=2.4.1` 会解析成 CPU 版；清华源缺 nvidia 频道依赖）
+ 子模块依赖 g-truc/glm（3 个 rasterization 子模块同 commit）→ 直接下 GitHub archive zip（约 3 MB）解压到 `third_party\glm`（内含 `glm\glm.hpp`），跳过 git 克隆（ghproxy.com 会 429、ghfast.top DNS 不通）
+ 编译 4 个扩展，**在项目环境内**（不是 base）：
  ```bash
  pip install --no-build-isolation submodules\<x>
  ```
  包：`simple_knn` / `diff_gaussian_rasterization` / `rasterization_and_pup_fisher` / `compress_diff_gaussian_rasterization`；装 ninja 用 ninja 后端

## **3. 数据准备（prepare_pup.py）**

每块做两件事（幂等，已做跳过）：

1. 生成 `block_XX/sparse/0/points3D.ply`：补零法线的 `x,y,z,nx,ny,nz,red,green,blue`（3DGS 场景加载器要 points3D.ply，DIVSHOT 只有没有法线的 `sparse_pc.ply`）
2. 建硬链接 `pup_work/block_XX/pretrained/iteration_30000/point_cloud.ply → block_XX/splats.ply`（`--start_pointcloud` 从路径倒数第二段目录名解析 iteration 号，必须形如 `iteration_30000` 且正斜杠；硬链接不占双份空间，失败退化为复制）

```bash
python prepare_pup.py --blocks-dir <blocks目录>
```

脚本见 [`files/prepare_pup.py`](./files/prepare_pup.py)。

## **4. 运行**

```bash
python train.py -s <block_XX目录> -m <输出目录> \
  --start_pointcloud <.../iteration_30000/point_cloud.ply> \
  --prune_type fisher --prune_percent 0.25 --fisher_resolution 2 \
  --prune_iterations 30001 --iterations 30002 --save_iterations 30002 \
  --data_device cpu -r 4
```

+ 纯剪枝设置：`--prune_iterations 30001 --iterations 30002 --save_iterations 30002`（官方默认剪完还会精修 5k 步；保存发生在剪枝 iteration 之前，这是等价的"纯剪枝"写法）
+ `-r 4 --fisher_resolution 2`：图像 800 宽（RAM 4~5 GB/块）、Fisher 渲染 400×267
+ 不加 `--eval` 用全部相机算 Fisher

## **5. 源码坑（必看）**

| 坑 | 表现 | 解决 |
|----|------|------|
| `Camera.__init__` 把原图放 GPU | 545~865 张 1600 宽图要 11~18 GB 显存，8G 必 OOM | 加 `--data_device cpu`（Fisher 渲染不读原图，训练步单张 `.cuda()`） |
| 缺 `sparse/0/points3D.ply` | readColmapSceneInfo 报错 | 跑 `prepare_pup.py` |
| `--start_pointcloud` 路径解析 | iteration 号解析错 | 正斜杠 + 目录名 `iteration_30000/point_cloud.ply` |
| 输出 PLY 62 属性带法线 | 248 B/颗，后续流程不认 | `splat_opt.py --drop-normals`（62→14 逐位一致） |
| 块缺 `images` | 逐张 `Image.open` 失败 | Junction 指向 3200 图目录（同编号 06） |

## **6. 产物与验证**

+ 输出：`iteration_30002/point_cloud.ply`（62 属性，248 B/颗）
+ 实测 block_01：2,976,486 → 1,488,243 颗（保留 50%）；后定保留 75%（`--prune_percent 0.25`）批量 15 块
+ 验证：输出点数 ≈ 输入 ×（1 - prune_percent）；`splat_opt.py --stats` 看属性；查看器对比前后结构纹理无变化

::: warning 顺序别搞反
PUP 用的 3DGS `load_ply` 会断言 `f_rest` 个数 == 45，所以 **SH 截断放在 PUP 之后**（PUP 输入用原 59/62 属性 PLY）。
:::
