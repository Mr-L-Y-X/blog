--- 
title: RealityScan 2.2 空三 + DIVSHOT：高精度 3DGS 航拍方案
date: 2026-12-25 16:30:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
tags: 
 - DIVSHOT
 - 3DGS
 - 无人机
 - RealityScan
 - COLMAP
 - 空中三角测量
publish: true
# autoGroup-2: 知识点
# autoPrev: 
---

用 Epic 的 RealityScan（原 RealityCapture）2.2 做软件空三，再把对齐结果导出成 COLMAP 格式喂给 DIVSHOT 训练，是目前大疆航拍转 3DGS 效果最好的一条路线：**软件空三有完整的特征匹配 + 光束法平差，比 Python 脚本直接搬 EXIF/XMP 先验更精准**。脚本路线仍保留，作为秒级出结果或没装软件时的备选。
<!-- more -->

## **1. 结论：两条路线怎么选**

| 场景 | 推荐路线 | 说明 |
|------|---------|------|
| **追求精度 / 默认首选** | **RealityScan 2.2 对齐 → 导出 COLMAP → DIVSHOT** | 视觉 SfM + 平差，位姿、内参、畸变一起优化，还附带稀疏点云做初始化 |
| 秒级出结果 / 批处理 / 无软件环境 | `dji_exif_to_colmap_v5.py` → DIVSHOT | 直接吃 RTK GPS + 云台姿态，7000 张几秒跑完，精度够用但逊于软件空三 |
| 不想用闭源软件 | COLMAP GUI / WebODM | 同属视觉空三，工程化与易用性不如 RealityScan |

**为什么软件空三更准：**

+ Python 脚本本质是"搬运先验"——把照片自带的 GPS 坐标和云台角直接换算成相机位姿，**没有联合平差**，内参/畸变用固定值，也没有 3D 点云
+ RealityScan 做的是真正的多视几何：特征检测 → 匹配 → 光束法平差，同时优化每张图的位姿、相机内参、镜头畸变，并三角化出稀疏点云
+ 这组稀疏点云直接作为 DIVSHOT 的初始高斯，收敛更快、场景结构更稳；对弱纹理、漏图、个别定位跳变的航片，软件空三的鲁棒性明显更好

> 两条路线的最终产物都走 DIVSHOT 的 **External Camera Pose** 入口，区别只在位姿由谁算出来。

---

## **2. RealityScan 简介与安装**

RealityScan 是 Epic 旗下的摄影测量软件，2.0 之前叫 RealityCapture（移动端 App 现在叫 RealityScan 移动版）。2.1.1 起 COLMAP 导出支持标准目录结构、二进制/文本可选、自动过滤低精度点；**2.2 补齐了完整的 AMD GPU 支持**（RDNA 3/3.5/4 的 Radeon 与 Ryzen AI Max），并且可以和 NVIDIA 显卡混插，同时把任务拆给两张卡并行跑。

### 2.1 许可条件

| 用户类型 | 费用 |
|---------|------|
| 个人、年收入低于 100 万美元的企业 | 免费（全部功能） |
| 教育工作者、学校 | 免费（无收入限制） |
| 年收入超过 100 万美元的企业 | 需购买 RealityScan 席位 |

### 2.2 安装

1. 安装 **Epic Games Launcher** 并登录 Epic 账号
2. Launcher 左侧进入 **Unreal Engine** → **RealityScan** 标签页
3. 选择版本（默认最新 2.2）→ Install，按向导完成安装

::: tip 硬件建议
+ 显卡：NVIDIA 或 AMD 独显（2.2 两家都加速，可混插并行）
+ 内存：航拍大项目建议 32 GB 起步
+ 硬盘：SSD，照片、工程、导出文件放同一块盘
:::

---

## **3. 完整流程：对齐 → 导出 → DIVSHOT 训练**

### 3.1 整理目录

拍完的原始航片**改名前先复制进去**，整个流程都不能改文件名：

```
D:\project\
├── images\                         原始航片（DJI_*.JPG，文件名保持原样）
├── project.rsproj                  RealityScan 工程文件
└── colmap\                         导出目录
    └── sparse\
        └── 0\
            ├── cameras.txt        相机内参
            ├── images.txt         ★ 每张图的位姿
            └── points3D.txt       稀疏点云（可选但推荐）
```

### 3.2 导入并对齐

1. 启动 RealityScan，保存工程为 `project.rsproj`
2. 把 `images` 文件夹直接拖进窗口（或顶部 `WORKFLOW` → `Folder`）
3. 进入 `ALIGNMENT` 标签 → 点击 **Align Images**，等待对齐完成

对齐完成后在 3D 视图确认：

+ 相机轨迹连续、大致落在同一航高面
+ 稀疏点云能勾勒出地物轮廓
+ 左侧 Component 里相机数量接近总张数；有多个 Component 时，**选相机数最多的那个**再导出

### 3.3 GPU 加速设置

对齐有 GPU 加速且默认开启，确认方式：

+ `ALIGNMENT` → `Registration` → **Alignment Settings** → `Advanced` → **GPU acceleration = Enable**
+ 多卡时在 `App Settings` → `GPUs to use` 选择参与计算的显卡
+ 环境变量 `CR_ENABLE_CUDA` 默认 1（设成 0 会识别到 0 个 CUDA 设备）；`CR_CUDA_DEVICES` 可限定使用的卡

::: warning 对齐时 CPU 占满、GPU 只有一阵忙是正常的
SfM 与平差本身是 CPU 多线程计算，GPU 只加速特征检测/匹配环节。对齐慢先看 CPU 和内存，而不是显卡。
:::

**降内存 / 提速参数**（`Alignment Settings` 里）：

| 参数 | 作用 |
|------|------|
| Feature detection quality | 特征检测质量，降低可显著省内存 |
| Max features per mpx / per image | 每百万像素 / 每张图的最大特征点数 |
| Image downscale factor | 图像降采样系数 |
| Draft mode | 草稿模式，先快速检查连通性 |

内存粗略估算：**特征数 × 图片数 × 200 字节**。默认 40k 特征/图时，2000 张大约 16 GB 内存。

**漏图处理**：如果部分图没被对齐（Registered = No），到 Alignment Settings 里**临时放宽误差容忍度**（比如 2 → 10）重新对齐，把漏掉的图纳入同一个 Component；纳入后再收紧精度重新对齐一次即可。

### 3.4 导出 COLMAP 格式

选中相机数最多的 Component 后：

1. `ALIGNMENT` 标签 → `Output` 区域点击 **Export**
2. 格式列表里选 **Registration** → **COLMAP**（COLMAP Text Format）
3. 在 **Export Registration** 对话框里按下表设置：

| 设置项 | 推荐值 | 说明 |
|--------|--------|------|
| 目录结构 | **Standard COLMAP directory layout** | 自动生成 `sparse/0/`，DIVSHOT 直接识别；不要选 flat |
| 文件格式 | **Text / ASCII** | 输出 `cameras.txt / images.txt / points3D.txt`，DIVSHOT 解析的是文本版，不要选 Binary |
| Export images | **No**（推荐）或 Yes | 选 No 时 `images.txt` 里的文件名就是原始航片名，DIVSHOT 图片目录指向 `images\` 原图即可，零拷贝不二次压缩；选 Yes 则 DIVSHOT 图片目录指向导出图片文件夹 |
| Distortion settings | 保持默认，与所选图片对应 | 用原图就按原图畸变导出；选导出图时按导出设置走 |
| 点云过滤 | 开启（默认） | 自动剔除低精度点 |

导出完成后检查 `colmap\sparse\0\` 下有 `cameras.txt`、`images.txt`、`points3D.txt` 三个文件。

::: danger 别选错导出项
+ 两个 **Comma-separated ...（Omega/Phi/Kappa 或 Yaw/Pitch/Roll）** 只有 7 列，没有焦距和畸变参数，DIVSHOT 的 RealityCapture 解析器读不到 `f` 会直接报错，**不要选**
+ **Radiance Fields Transformation File**（`transforms.json`）能被 DIVSHOT 的 nerfstudio 解析器识别，可作备选，但点云得另行导出，不如 COLMAP 一步到位
:::

### 3.5 导入 DIVSHOT 训练

1. 打开 DIVSHOT，把 `images` 文件夹拖进去 → 弹出新建训练对话框
2. 勾选 **External Camera Pose**
3. 文件对应关系：

| DIVSHOT 输入框 | 填什么 |
|---------------|--------|
| **Camera Pose** | `colmap\sparse\0\` 文件夹（含 `cameras.txt` + `images.txt`） |
| **Point Cloud** | `colmap\sparse\0\points3D.txt`（推荐；留空也能训练，只是退回随机初始化） |

4. 其他训练参数按需设置，开始训练

::: tip DIVSHOT 的读取逻辑
按 `images.txt` 里的 `name` 到图片目录找同名文件，找不到时尝试 `.jpg` / `.png` 等扩展名，但**文件名主干必须一致**。所以 `images.txt` 里的名字和图片目录里的文件名对不上，就会报错或漏图。
:::

---

## **4. 踩坑清单**

1. **格式选成 CSV**：7 列的 Camera Alignment CSV 缺内参/畸变，DIVSHOT 解析报错。首选 COLMAP Text。
2. **导出 Binary**：DIVSHOT 的 COLMAP 解析走的是文本文件，导出时选 Text / ASCII。
3. **多个 Component 混用**：位姿和点云必须来自同一个 Component，别把不同 Component 的导出一起丢进去。
4. **改了图片文件名**：整个链路靠文件名把位姿和图片对上，任何重命名/移动都会断链。
5. **只导位姿不导点云**：能训练但收敛慢、初始高斯散乱，建议连 `points3D.txt` 一起给。
6. **对齐时怀疑 GPU 没干活**：对齐主计算在 CPU，显卡只在特征阶段忙一段，属正常现象；把 Feature detection quality / 最大特征数调低才是提速正解。

---

## **5. 与 Python 脚本方案对比**

| | RealityScan 2.2 空三 | `dji_exif_to_colmap_v5.py` |
|--|---------------------|---------------------------|
| 原理 | 特征匹配 + 光束法平差 | 直接读取 RTK GPS + 云台姿态当位姿 |
| 几何精度 | **最高**（位姿/内参/畸变联合优化） | 够用（依赖照片先验，无平差） |
| 耗时（7000 张） | 数小时级 | **秒级** |
| 依赖 | Epic 账号 + RealityScan（年收入 < 100 万美元免费） | Python + `piexif` / `numpy` |
| 输出 | cameras / images / points3D（txt） | cameras / images / points3D（bin，点云为空） |
| 适用 | 默认首选，出图质量优先 | 批量预处理、应急、无软件环境、RTK 机型快速验证 |

> 自带 RTK 厘米级定位的航片，两条路线的起点位姿很接近；但软件空三会在此基础上继续平差，并且提供稀疏点云，整体效果更稳。**能装 RealityScan 就优先用软件空三，脚本留作兜底。**

Python 脚本的详细说明与踩坑见上一篇：[大疆航片空三方案：为 DIVSHOT 提供精确相机位姿](./3dgs-DJItodivshot.md)；脚本文件为同目录下的 `dji_exif_to_colmap_v5.py`（v5 修复了云台航向叠加 BUG，内参优先取 XMP 自标定值）。

---

## **6. 参考**

+ [RealityScan 官网](https://www.realityscan.com/) / [2.2 发布说明](https://www.realityscan.com/news/realityscan-2-2-is-here-with-full-amd-gpu-support-download-today)
+ [RealityScan 2.1.1 更新日志（COLMAP 导入导出改进）](https://dev.epicgames.com/documentation/realityscan/realityscan-2-1-1)
+ [DIVSHOT 介绍](./3dgs-divshot.md)
+ [3DGS 总览](./3dgs.md)
