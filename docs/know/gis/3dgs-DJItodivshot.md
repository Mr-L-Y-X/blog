--- 
title: 大疆航片空三方案：为DIVSHOT提供精确相机位姿
date: 2026-09-14 00:00:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
tags: 
 - DIVSHOT
 - 3DGS
 - 无人机
 - COLMAP
 - Python
 - 大疆
 - EXIF
 - 空中三角测量
publish: true
---

DIVSHOT内置空三为纯视觉算法、不读取EXIF GPS，导致航拍场景下大量照片丢失（如7000+张仅识别1030个相机位置）。本文整理外部空三方案：首选 RealityScan 2.2 做软件空三导出 COLMAP；轻量方案用 Python 脚本（v5）直接从 DJI EXIF/XMP 生成位姿（秒级完成）；另附 COLMAP GUI、WebODM。
<!-- more -->

> **2026-12 更新**：软件空三（RealityScan 2.2 对齐 → 导出 COLMAP → DIVSHOT）实测比脚本方案更精准，已作为默认首选，详见 [RealityScan 2.2 空三 + DIVSHOT 方案](./3dgs-realityscan.md)。本文脚本已升级到 **v5**（修复了云台航向叠加 BUG、内参改用 XMP 自标定值），作为秒级备选保留。

## **1. 问题背景**

DIVSHOT 内置的空三（SfM）为**纯视觉算法**：完全靠图像特征匹配反算相机位置，**不读取照片 EXIF 中的 GPS 信息**。

这导致航拍场景下大量照片丢失（例如 7000+ 张仅识别出 1030 个相机位置），原因：

+ 农田、植被、水面等重复弱纹理区域特征匹配失败
+ 多架次数据缺乏全局坐标约束，无法正确对齐
+ SfM 在无先验信息时只能丢弃无法定位的照片

## **2. 解决思路**

**核心：直接利用照片自带的 GIS 信息（RTK/EXIF GPS + 云台姿态）生成相机位姿，绕过 DIVSHOT 内置空三。**

```
DJI 航片（EXIF 自带 GPS；RTK 机型 XMP 含厘米级坐标 + 云台姿态）
        │
        ├──► 方案零：RealityScan 2.2 软件空三导出 COLMAP ──┐
        │        （视觉 SfM + 平差，精度最高，首选）        │
        │                                                  ▼
        ├──► 方案一：dji_exif_to_colmap_v5.py 脚本直接生成 ─┐
        │        （无需软件，秒级完成）                     │
        │                                                  ▼
        │                                  COLMAP 格式 cameras / images / points3D
        │        ┌─────────────────────────────────────────┘
        ├──► 方案二/三：COLMAP GUI / WebODM 空三 ──────────┘
        │        （视觉 + GPS 约束，产出 sparse/0/）
        │
        ▼
  DIVSHOT 勾选 "External Camera Pose" 导入
        │
        ▼
  高斯泼溅训练
```

**路径选择：**

+ **追求精度 / 默认首选** → RealityScan 2.2 软件空三导出 COLMAP（见 [专文](./3dgs-realityscan.md)）
+ **RTK 机型、追求秒级出结果 / 无软件环境** → 方案一（Python 脚本 v5）
+ **普通 GPS 机型、需要更高几何精度** → 方案二（COLMAP GUI）或 RealityScan
+ **想要 Web 界面 / 已有 WebODM 环境** → 方案三（WebODM）

**可选升级（PPK 路线）：**

```
PPKRAW.BIN + timestamp.MRK + PPLOBS.OBS + PPKANV.NAV + 基站RINEX
        │
        ▼
  RTKLIB PPK 解算 → 厘米级 POS
        │
        ▼
  exiftool 写回 EXIF（替换默认 GPS）
        │
        ▼
  再走方案一 / 方案二
```

---

## **3. 方案一：Python 脚本直接生成（最快，备选）**

**原理**：直接从每张大疆照片的 EXIF + XMP 中提取 RTK GPS 坐标和云台姿态角，转换成 COLMAP 的 `cameras.bin` / `images.bin`，**完全跳过 COLMAP 的视觉空三**——因为没有特征匹配，7000 张图几秒钟就能跑完。

> 脚本当前版本为 `dji_exif_to_colmap_v5.py`（同目录提供）。v5 修复了 v4 的航向叠加 BUG、内参改用 XMP 自标定值，务必用新版。

### 3.1 前置条件

+ 照片带有 GPS（RTK 机型精度可达厘米级，普通机型 ~2-5m）
+ 照片带有云台姿态角（GimbalPitch/Yaw/Roll，绝大多数 DJI 机型都有）

### 3.2 安装依赖

```bash
pip install piexif numpy
```

> `piexif` 是纯 Python 库，无需编译环境，任何电脑都能装。

### 3.3 运行

```bash
python dji_exif_to_colmap_v5.py -i D:\photos\ -o D:\output\
```

多线程加速（7000 张图建议开 16 线程）：

```bash
python dji_exif_to_colmap_v5.py -i D:\photos\ -o D:\output\ -j 16
```

### 3.4 参数说明

| 参数 | 默认 | 说明 |
|------|------|------|
| `-i` / `--input` | 必填 | 输入图片文件夹 |
| `-o` / `--output` | 必填 | 输出 COLMAP 文件目录 |
| `-j` / `--jobs` | 8 | 并行线程数 |
| `-p` / `--points` | 无 | 复用已有 `points3D.bin`（可选，加速 DIVSHOT 初始化） |
| `--no-normalize` | 关 | 禁用坐标归一化，保持原始 GPS 尺度 |
| `--target-extent` | 10.0 | 归一化目标范围（米）。RTK 机型建议 `5.0`，普通 GPS 用 `10.0` |

### 3.5 输出文件

```
D:\output\
    cameras.bin    相机内参（SIMPLE_RADIAL，焦距优先取 XMP 自标定值）
    images.bin     ★ 每张图的位姿（四元数 + t = -R·C），最关键
    points3D.bin   空点云（DIVSHOT 随机初始化高斯球）
```

### 3.6 导入 DIVSHOT

1. 打开 DIVSHOT，拖入图片文件夹 → 弹出新建训练对话框
2. 勾选 **External Camera Pose**（会展开 Camera Pose 和 Point Cloud 两个入口）

| DIVSHOT 输入框 | 放什么 |
|---------------|--------|
| **Camera Pose** | 选 **`images.bin`**，或直接把整个 `output` 文件夹拖进去 |
| **Point Cloud** | **留空**，或选 `points3D.bin` |

::: warning "Camera Pose 只能选一个文件"的坑
`images.bin` 单看没用，它必须和**同目录**的 `cameras.bin` 一起被读取。两种做法：

+ **推荐**：把整个 `output` **文件夹**拖进 Camera Pose 框，DIVSHOT 自动读同目录的 `cameras.bin` + `images.bin`
+ 若界面只让选文件（类型选"所有"）：选 `images.bin`，它会在同一目录找 `cameras.bin`
:::

::: tip Point Cloud 留空即可
脚本不含 3D 点云，DIVSHOT 会随机初始化高斯球；若手头有 COLMAP 那份 `points3D.bin`，可用 `-p` 参数复用，初始化更快。
:::

3. 配置其他参数，开始训练

一句话记法：**Camera Pose 给 `images.bin`（连同文件夹里的 `cameras.bin`），Point Cloud 可留空。**

### 3.7 关键技术点（踩过的坑）

1. **`t` 字段必须写 `-R·C`**：COLMAP 的 `images.bin` 存的是**世界→相机**平移，即 `t = -R_w2c · C`，而不是相机位置 `C` 本身。直接写 `C` 会导致 DIVSHOT 反算出被错误旋转的相机位置，出现"相机乱飞、不在一个平面"的现象。

2. **坐标归一化**：COLMAP 的 SfM 输出坐标系是紧凑的（±5m 量级），而 GPS ENU 坐标动辄几百米。脚本会自动**居中（减去质心）+ 缩放到目标范围**，对齐 COLMAP 输出的紧凑尺度，DIVSHOT 训练质量明显更好。

3. **云台航向是绝对航向，不能再叠加飞行航向**：DJI 的 `GimbalYawDegree` 已经是世界系（指北）的绝对航向。v4 错写成 `FlightYawDegree + GimbalYawDegree`，导致每张图绕竖轴多转约 90°（实测画面朝向与航迹方向中位偏差 **98.3°**）；v5 改为直接取云台 `yaw/pitch/roll`，同一份数据中位偏差降到 **0.7°**。`GimbalRollDegree` 常为 `180°`（相机倒装），照常参与旋转即可。

4. **内参优先用 XMP 自标定值**：大疆 XMP 自带 `CalibratedFocalLength` 与 `CalibratedOpticalCenterX/Y`（像素单位），比按 35mm 等效焦距换算更准。以 M3E 样本为例：自标定 `3725.15px`，旧版 24mm 等效算出 `3520px`，视场差 5.8%。v5 已改为优先读取自标定值，缺失时才回退 EXIF 换算。

5. **姿态/畸变来源的局限**：脚本的位姿直接来自云台角，没有联合平差；畸变固定 `k=0`（内参取自标定值）。这已经够 DIVSHOT 训练用，但论几何精度仍不如软件空三——能装 RealityScan 就优先用软件空三（见[专文](./3dgs-realityscan.md)）。

### 3.8 与软件空三输出的对比

| 维度 | 软件空三（COLMAP / RealityScan） | Python 脚本 v5 输出 |
|------|-------------------------------|--------------------|
| 耗时（7000 张） | 数小时级 | **几秒** |
| 坐标系 | 紧凑（±5m） | ✅ 归一化后一致 |
| `t = -R·C` | ✅ | ✅ |
| 相机内参 | BA 联合优化 | XMP 自标定值（DIVSHOT 会继续优化） |
| 姿态精度 | SfM 平差，亚像素级 | 云台角直出：与 DIVSHOT 自带 SfM 实测航向中位差 0.47°、俯仰系统偏 ~2°、焦距差 1.55% |
| 畸变模型 | BA 优化 | `k=0`（固定） |
| 3D 点云 | 有（可用于高斯初始化） | 无（DIVSHOT 随机初始化） |
| 输出文件 | cameras / images / points3D | cameras / images / points3D |

> **结论**：RTK 航片用 v5 脚本，位姿与软件空三高度吻合（航向 ~0.5°），胜在秒级、零依赖；但软件空三多了平差和稀疏点云，出图更稳、更准。**默认走 RealityScan 2.2 空三，脚本作为快速通道兜底。**

---

## **4. 方案二：COLMAP GUI（免费，几何精度更高）**

如果照片是普通 GPS 机型、或需要 SfM 级别的几何精度，走 COLMAP。

### 4.1 安装

去 [COLMAP 官网](https://colmap.github.io/) 下载 Windows 安装包，**选带 CUDA 的版本**（GPU 加速比纯 CPU 快数倍），双击安装。

### 4.2 速度优化：重建参数调参

DIVSHOT 只需要相机位姿做初始化，后续几百轮梯度下降会自行修正——**不需要 COLMAP 算到极致精度**。以下参数专为快速出结果设计。

打开 `Reconstruction` → `Reconstruction options`，改下面两个标签：

**Bundle 标签（砍光束平差迭代）**

| 参数 | 默认 | 改后 | 说明 |
|------|------|------|------|
| `ba_global_max_num_iterations` | 50 | **20** | 全局 BA 迭代砍一半 |
| `ba_global_max_refinements` | 5 | **1** | 只做一轮全局精化 |
| `ba_local_max_num_iterations` | 25 | **10** | 局部 BA 也砍 |

**Priors 标签（GPS 约束开关）**

| 参数 | 值 | 说明 |
|------|-----|------|
| 确保 `use_priors` 或类似开关 | **勾上** | 启用 EXIF GPS 作为位置先验 |
| `prior_position_std_xy`（如有） | **5.0** | 机载 GPS 水平精度 ~5m |
| `prior_position_std_z`（如有） | **10.0** | 高程精度 ~10m |

> 其他标签（General、Init、Registration、Triangulation、Filter）保持默认，不动。

### 4.3 操作步骤

#### 1. 合并图片

将所有架次的照片复制到同一文件夹：

```
D:\project\images\
    DJI_20250101_001.JPG  （架次 1）
    DJI_20250101_002.JPG  （架次 1）
    DJI_20250102_001.JPG  （架次 2）
    ...                    （架次 2、3...）
```

#### 2. 新建项目

打开 COLMAP GUI → `File` → `New Project`

+ **Database**：点 `New`，在 `D:\project\` 下创建 `database.db`
+ **Images**：点 `Select`，选 `D:\project\images\` 文件夹
+ 点 `Save`

#### 3. 特征提取

`Processing` → `Feature extraction`

| 参数 | 值 | 说明 |
|------|-----|------|
| Camera model | SIMPLE_RADIAL | 简单径向畸变，航拍够用 |
| 其余 | 默认 | — |

点 `Extract`，等待完成。

> COLMAP 在此步骤自动读取每张照片 EXIF 中的 GPS 坐标存入数据库，**无需额外操作**。

#### 4. 特征匹配

`Processing` → `Sequential matching`

| 参数 | 值 | 说明 |
|------|-----|------|
| Overlap | 20 | 每张照片与后面 20 张匹配，航向重叠 80% 时足够 |

点 `Run`。

::: danger 匹配方案选择
务必使用 **Sequential matching**，不要换成 Exhaustive matching。COLMAP 默认的 Exhaustive 会对所有照片两两匹配（7000 张 → N×(N-1)/2 ≈ 2400 万对），极其耗时且无必要。Sequential 利用航拍顺序匹配相邻照片，大幅节省时间，方案完全正确。
:::

#### 5. 空三重建

之前已经在 Reconstruction options 里配好了 Bundle + Priors 参数，现在直接跑：

`Reconstruction` → `Start`

::: tip
对于 7000+ 张图片，增量重建大约 6-12 小时（取决于 CPU/GPU），如果中途弹窗提示"global bundle adjustment"看起来"卡住了"是正常的——实际上在求解大规模非线性优化，时间在走就是没崩。
:::

**可能遇到的问题：**

+ **重建中途点数骤降**（如从几百万点变成几十个点、只剩几张图）：说明 SfM 在某处崩了。解决方案：回退到崩之前的状态，或改用 `pose_prior_mapper`。
+ **导出得到十几个子模型**：正常现象，只保留**图像数量最多的那个模型**（通常是 `0`），其余忽略。

完成后 COLMAP 界面中会显示重建出的相机位姿和稀疏点云。

#### 6. 导出

`File` → `Export model` → 选择导出文件夹（如 `D:\project\sparse\`）

导出后得到：

```
sparse/0/
    cameras.bin
    images.bin
    points3D.bin
    rigs.bin      （多机/多传感器时）
    frames.bin    （多机/多传感器时）
```

> 如果导出多个模型，选图像最多的那个文件夹（通常是 `0`）。

#### 7. 导入 DIVSHOT

1. 打开 DIVSHOT，拖入图片文件夹 → 弹出新建训练对话框
2. 勾选 **External Camera Pose**
3. 将 `D:\project\sparse\0\` 文件夹拖入 CameraPose 路径
4. 配置其他参数，开始训练

---

## **5. 方案三：WebODM（免费，Web 界面）**

### 5.1 安装

**方式 A：Docker（免费）**

1. 安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)
2. 安装 [Git for Windows](https://git-scm.com/download/win)
3. 打开 Git Bash，执行：

```bash
git clone https://github.com/OpenDroneMap/WebODM --depth 1
cd WebODM
./webodm.sh start
```

4. 浏览器打开 `http://localhost:8000`，注册账号

**方式 B：原生安装器（2026 年已免费）**

直接去 [webodm.org](https://webodm.org) 下载 Windows Installer，双击安装。

### 5.2 操作步骤

#### 1. 创建项目

登录后点 `+ Add Project` → 输入项目名称 → 创建

#### 2. 上传图片

进入项目，点 `Select Images and GCP`，**将所有架次的图片一次性全选上传**。

> WebODM 自动读取 EXIF GPS，多架次图片会在同一坐标系下处理。

#### 3. 配置选项

点 `Edit` 配置参数：

| 参数 | 建议值 | 说明 |
|------|--------|------|
| feature-quality | high | 特征提取质量 |
| pc-quality | high | 点云质量 |
| min-num-features | 8000 | 最小特征数 |
| use-3dmesh | true | 生成三维网格 |

#### 4. 启动处理

点 `Start Processing`，等待完成（大量图片约需数小时）。

#### 5. 导出相机位姿供 DIVSHOT 使用

WebODM 默认输出 geotiff、点云等，不直接输出 COLMAP 格式。需要通过以下方式导出：

+ 下载任务 Assets 中的 `cameras.json`
+ 下载 `opensfm/` 目录下的重建结果
+ 使用社区工具（如 `odm_to_colmap` 或 Python 脚本）将 OpenSfM 格式转为 COLMAP 的 cameras.bin / images.bin / points3D.bin

::: warning
相对于 COLMAP GUI，WebODM 多一步格式转换。如果不想折腾格式转换，**优先选方案一或方案二**。
:::

---

## **6. 可选升级：PPK + exiftool 将精度提升至厘米级**

如果你有 PPK 四件套（PPKRAW.BIN、timestamp.MRK、PPLOBS.OBS、PPKANV.NAV）并获取了基站观测数据，可通过 PPK 解算获得厘米级坐标，替换照片 EXIF 中的默认 GPS。

### 操作流程

1. **RTKLIB 解算 PPK**：RTKCONV 转 RINEX → RTKPOST 解算 → 输出 POS 轨迹
2. **timestamp.MRK 插值**：用脚本或 REDtoolbox 将连续轨迹插值为每张照片的精确坐标，输出 CSV
3. **写回 EXIF**：

```bash
exiftool -csv=pos.csv -overwrite_original D:\project\images\
```

4. 之后按方案一或方案二正常走空三流程。若走 COLMAP，调整参数：

| 原值（机载 GPS） | PPK 后（厘米级） |
|:--:|:--:|
| `std_x/y = 5.0` | `std_x/y = 0.05` |
| `std_z = 10.0` | `std_z = 0.1` |

---

## **7. 方案对比**

> **默认首选是 [RealityScan 2.2 空三导出 COLMAP](./3dgs-realityscan.md)**（商业级 SfM + 平差，操作比 COLMAP GUI 简单）；下表保留三种不依赖 RealityScan 的备选。

| | 方案一 Python 脚本 | 方案二 COLMAP GUI | 方案三 WebODM |
|--|-----------------|------------------|--------------|
| 费用 | 免费 | 免费 | 免费 |
| 安装难度 | 装两个 pip 包 | 双击安装 | Docker / 安装器 |
| 耗时（7000 张） | **几秒** | 6-12 小时 | 数小时 |
| 界面 | 命令行 | 桌面 GUI | Web 浏览器 |
| 需要照片带 GPS | ✅ 必须 | ✅ 自动读取 | ✅ 自动读取 |
| 需要云台姿态角 | ✅ 必须 | 否 | 否 |
| 导出 COLMAP | ✅ 直接输出 | ✅ 原生导出 | 需额外转换 |
| 几何精度 | EXIF/云台角（够用） | SfM 亚像素（最高） | SfM 亚像素 |
| 适用场景 | RTK 机型、快速落地 | 普通 GPS、高精度 | Web 化部署 |

---

## **小结**

| 场景 | 推荐方案 |
|------|---------|
| **默认首选、追求精度** | **RealityScan 2.2 空三 → 导出 COLMAP → DIVSHOT**（[详见](./3dgs-realityscan.md)） |
| **RTK 机型、无软件环境、求快** | **方案一 Python 脚本 v5**（秒级） |
| 普通 GPS 机型、要更高几何精度 | 方案二 COLMAP GUI（或直接用 RealityScan） |
| 想要 Web 界面 | 方案三 WebODM（需额外格式转换） |
| 已有 PPK 数据 | 方案一/二 + PPK → exiftool 升级 EXIF 精度 |
| 已有 DJI Terra 授权 | DJI Terra 一体化（PPK + 空三 + GS 一条龙） |

**无论选哪条路，最终都是同一个终点：**COLMAP 格式的相机位姿（`cameras` + `images` + 可选 `points3D`，bin / txt 均可）→ DIVSHOT External Camera Pose → 高斯泼溅训练。

---

## **附录：脚本文件说明**

| 文件 | 作用 |
|------|------|
| `dji_exif_to_colmap_v5.py` | 主脚本（当前版本），DJI EXIF/XMP → COLMAP binary；v5 修复航向叠加 BUG、内参优先取 XMP 自标定值 |

> 对比诊断用的辅助脚本（`compare_bin.py`、`analyze_gold.py`、`analyze_plane.py`、`analyze_rotation.py`、`check_names.py` 等）已移到 `cesium-map-sdk/tools/dji-exif-to-colmap/diagnostics/`，仓库里不再随附。
