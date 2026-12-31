--- 
title: 3DGS 航拍全流程 11｜坐标地理化、LOD 切片与发布服务
date: 2026-12-31 13:10:00
author: 'Mr.Lan'
sidebar: 'auto'
categories: 
 - GIS
 - 3DGS全流程
tags: 
 - 3DGS全流程
 - 3DGS
 - 3D Tiles
 - Cesium
 - SPZ
 - LOD
publish: true
---

最后一步最容易翻车的地方有两个：**坐标轴不对**（模型小 45 倍、竖着立起来）和**没有 LOD**（一加载就把 2600 万颗高斯全塞进显存，卡死）。这篇记 `ply_geo.py` 的换算、为什么放弃 CesiumLab 的 3DGS 切片器、以及用 `3dgs-ply-3dtiles-converter` 切出 2432 个带 LOD 瓦片并实测的参数。
<!-- more -->

## **1. 全流程**

```
merged_sh0.ply（局部坐标、Y 向下、1 单位=45.29 m）
   │  ply_geo.py      ← 转米制 Z-up（位置×45.29，scale +ln(45.29)）
   ▼
merged_sh0_geo.ply
   │  3dgs-ply-3dtiles-converter 0.6.5（kd 树 LOD + SPZ v3 GLB）
   ▼
merged_lod_tiles/（tileset.json + tiles/*.glb）
   │  静态 HTTP 服务（nginx / CesiumLab 分发 / python -m http.server）
   ▼
CesiumJS ≥1.148 加载（modelMatrix 定位）
```

## **2. 第 1 步：坐标地理化 ply_geo.py**

### 2.1 为什么要转

实测 `blocks/block_01/sparse/0/images.bin`：相机中心 y ≈ -0.05 恒定（x/z 变化），光轴平均 (0.07, 0.78, -0.11) → **PLY 竖直轴是 Y 且向下（up = -y）**；地面 y ≈ 2.6（= 118 m，符合航高）；1 单位 = 45.29 m。

而 CesiumLab 等切片器默认把 PLY 当 **Z-up + 米**（x→东、y→北、z→上）→ 直接切会"小 45.29 倍 + 竖着"。

### 2.2 换算

```
X(东) = x * s
Y(北) = z * s
Z(上) = (y0 - y) * s          y0 默认 median(y)，地表 → 0
scale_0..2 = scale_0..2 + ln(s)    ← 关键！
```

其中 s = 45.29（`--scale` 可改），默认丢弃 `|Z| > 400 m` 飞点（`--clip-height` 可调）。

```bash
python ply_geo.py merged_pup25_sh0.ply -o merged_pup25_sh0_geo.ply --clip-height 80
python ply_geo.py in.ply --stats-only     # 只看范围不写文件
```

脚本见 [`files/ply_geo.py`](./files/ply_geo.py)，只依赖 numpy，仅改 x/y/z/scale 四组列。

::: danger 最坑的一点
位置 ×45.29 时，`scale` 是 log 值也必须 `+ln(45.29)`；否则 splat 相对场景小 45 倍 → 亚像素 → 在 Cesium 里**整片空白**。之前一度误以为是 GLB 扩展问题，实际就是这里。
:::

## **3. 第 2 步：LOD 切片（切片器对比）**

| 工具 | 结果 | 问题 |
|------|------|------|
| CesiumLab 3DGS 切片器 | 能发布；两块 5.37M → tileset + 233 个 glb（82 MB，gzip 包裹 SPZ NGSP v3） | **无 LOD**：root(无 content) → mid → 233 个 leaf 全是内容，渲染即全量；root 定位默认北京（要手填经纬度）；全量 26.5M 吃满内存/卡死；需 CesiumJS ≥ 1.130.1 |
| **3dgs-ply-3dtiles-converter 0.6.5**（npm，Node CLI） | **推荐**：自适应 kd 树 LOD，SPZ v3 GLB；26.5M 颗 → 2432 瓦片、11 级、root 25,887 颗、leaf ~2.2 万/瓦片；887 MB | 需 Node；本机 60 GB 内存跑通，约 2.4 分钟 |

```bash
node 3dgs-ply-3dtiles-converter.js merged_pup25_sh0_geo.ply out \
  --sh 0 --opacity-filter 0 --memory-budget 12 --no-open-inspector --no-ext-splat-opacity
```

默认参数（要调时看这些）：

| 参数 | 默认值 | 作用 |
|------|--------|------|
| `sampling_rate_per_level` | 0.5 | 每级抽稀到上一级 50% |
| `coverage_boost_scale` | 0.75 | 父级覆盖补偿 |
| `lod_multiplier` | 1.65（high preset） | LOD 切换激进程度 |
| `tiling_strategy` | kd_tree | 空间划分 |
| `max_depth_source` | auto | 目标叶 50000 颗（min 5000 / max 50000） |
| `content_codec` | spz_stream | SPZ v3、压缩级 6 |
| `source_coordinate_system` | z_up | 输入必须 Z-up |
| `invalid_splat_filter` | remove_invalid_v1 | 清非法点 |

产物：`out/`（`tileset.json` + `tiles/{0..10}/*.glb` + `build_summary.json`），可打包 zip。0.6.5 的 GLB 带 `KHR_gaussian_splatting:OPACITY` 与 `SH_DEGREE_0_COEF_0`，CesiumJS 1.148 实测正常渲染（去掉也能渲染，非必需）。

## **4. 第 3 步：静态发布**

+ 整个目录放 HTTP 静态目录即可：nginx（拷到 html/ 下）；CesiumLab 分发服务**只当静态资源**（不走它的 3DGS 切片器）；本地验证 `python -m http.server 8080` 打开 `demo.html`
+ 跨域：响应加 `Access-Control-Allow-Origin: *`
+ 最小预览页见 [`files/demo.html`](./files/demo.html)

## **5. 第 4 步：CesiumJS 加载（1.148.1 实测）**

```js
const tileset = await Cesium.Cesium3DTileset.fromUrl('http://host/xxx/tileset.json');
// 地理定位：改成真实经纬度 + 地面高程；有真北偏角再加绕 Z 轴 heading
tileset.modelMatrix = Cesium.Transforms.eastNorthUpToFixedFrame(
  Cesium.Cartesian3.fromDegrees(lon, lat, height)
);
tileset.maximumScreenSpaceError = 24;   // 画质优先 8~16；性能优先 24~32
tileset.maximumMemoryUsage = 256;       // 瓦片缓存 MB
viewer.scene.primitives.add(tileset);
await viewer.zoomTo(tileset);
```

root.transform 为空 = ENU 局部米制，所以需要 `modelMatrix`；把经纬度/高程/heading 写进 `root.transform` 则前端可省这一步。

## **6. 实测表现与调参（260 m 视角，RTX 4060 Ti，1280×800）**

| 设置 | 选中瓦片/高斯 | 说明 |
|------|--------------|------|
| 总览 865 m，SSE 24 | 10 瓦片 / 281,388 颗（加载 20/2432） | 不再全量 |
| 近景 184 m，SSE 24 | 19 瓦片 / 500,789 颗（加载 56/2432） | |
| SSE 24（260 m） | 选中 40.4 万 / 加载 115 万（depth 4~7） | demo 默认 |
| SSE 8 | 选中 101 万 / 加载 274 万（depth 5~9） | **推荐默认** |
| SSE 4 | 选中 192 万 / 加载 506 万（depth 5~10） | 巡检级 |
| 110 m + SSE 8 | 选中 122.5 万（含 depth 10 叶子） | 最清晰 |

+ 模糊主因是 SSE 选到**低采样父级 LOD**（每级 50% + coverage boost），不是 SPZ/合并丢细节（叶子保留 26.35M/26.51M = 99.4%）
+ 前端建议：`maximumScreenSpaceError = 8`（巡检 4），`maximumMemoryUsage 512~1024`
+ 如需默认 SSE 24 也清晰：重切 `--sampling-rate-per-level 0.65~0.7 --coverage-boost-scale 0.3~0.5 --lod-multiplier extra-high`

::: warning 容量上限（必读）
单瓦片 26.5M 颗在 Cesium 1.148 会触发 SPZ 解码 1.6 GB WASM 上限（按此规模估算 2.97 GB），且 32 B/颗 GPU 纹理 ≈ 850 MB + 排序缓冲 → **不能发无 LOD / 无压缩的大块**。SPZ 只省带宽，不省显存；大场景必须靠 LOD 让同一时刻只加载一小部分。
:::

## **7. 常见问题**

| 问题 | 原因 | 解决 |
|------|------|------|
| 模型小 45 倍、竖着 | 没做 ply_geo 或切片器当 Z-up 米制 | 先 `ply_geo.py` |
| 加载后整片空白 | ply_geo 忘了给 scale `+ln(45.29)` | 检查 scale 列，重转 |
| 位置跑到北京/默认位 | 切片器默认经纬度没填 | 前端 `modelMatrix` 定位；或写进 root.transform |
| 全量 26M 卡死/OOM | 切片器没 LOD 或单瓦片太大 | 换带 LOD 的转换器 |
| 默认画面模糊 | SSE 24 选到父级 LOD | 前端 SSE=8/4 或重切提高采样率 |
| 加载器不认内容 | CesiumJS 版本旧 | 需 ≥ 1.130.1 支持 `KHR_gaussian_splatting`；CustomShader 要 ≥ 1.148 |
| 某块缺失/发黑 | 合并漏块或 tile 掉落 | 查转换器瓦片数与原始 PLY 点数 |

::: tip 验证
`ply_geo.py --stats-only`：转换前后坐标范围/ Z 分布合理（地表 ≈ 0、过滤后无超阈值飞点）。`build_summary.json`：`input_splats == converted_splats`、`removed_splats == 0`、`max_depth`、`sh_degree 0`、`content_codec spz_stream`。浏览器实测总览/近景各看一次，记录"选中瓦片/选中高斯/已加载瓦片"，确认不是全量加载。
:::

> 下游做 3DGS 单体化（点击高亮/区域切割）时注意：Cesium 1.148 起才正式支持 3DGS CustomShader，ClassificationPrimitive / clippingPlanes 对 3DGS 都无效。
