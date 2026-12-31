#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新塘村 7768 张航片 -> 长边 3200 的 JPEG(q92)。单文件自包含，不需要额外的清单文件。

用法（训练机上，先 pip install pillow）:
  python resize_3200.py ^
    --src "E:/gis/images/新塘村三维数据ALL_colmap/images" ^
    --out "E:/gis/images/新塘村三维数据ALL_colmap/dataset_3200/images" ^
    --workers 12

- 目标尺寸来自脚本内嵌的尺寸表：宽固定 3200，高度逐张不同（每张图独立内参，宽高比不一）。
  与 divshot_ready_fix/dataset_3200/sparse/0/cameras.bin 严格对应，不能自己统一改成 16:9 之类的尺寸。
- 源目录文件名需为 00000.png ... 07767.png（与 images.txt 一致）。
- 输出 00000.jpg ... 07767.jpg；重复运行会自动跳过已完成的文件（--overwrite 强制重缩）。
"""
import argparse
import base64
import struct
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

MAX_SIDE = 3200
# zlib(大端 uint16 高度数组, 7768 个) -> base64，由 resize_manifest_3200.tsv 生成
_H_PAYLOAD = (
    "eNot2wWYX8X1N3B8JlC0RYtL8EBDQtyz2WzcPdm4hwgx4rpx1427KwkxIiQkWHAo7looFGmLlMr7mft/n3127/3NvTNz5Hu+55z7uxvbxobxgbgiro5TYkEc"
    "H+fERc63xx1xW1xrfIHRYXFoHBR7xeaxSawba4ZlYWGYGqbERrFl7Ba7xt6xVRwea8eBMTc+bKRnWByXh4Xx6TArngzD4+PxZHwqvhy/LXJNkenxy7g5no5/"
    "jf+Nn8bX4sG4OXweV4b34obwQdwbPokHw1/irvCt3x/jtvBE+Icr34ff4urwfvh3PIOcJeL02DpOjA3ihHhDvCpeHx+Jd8fb4wi/d8SH4n2uliRteT8V3F0m"
    "PhgmhzmhMCzxuzA2CstiHh3mxAfjiDAq5seHwmT6DQwT6PJwGB9HxY5hrL/lQ3/63xYGxYvimNgkdHb169gpziRrszgyvB47xnbhNTaoF16y8yPhuTg6tgh7"
    "Y0FYGWdbdWEYEo+HJvGdcE/8T7gjfhMuj1/FT9hkJztvYJWvWOJfRqbESfSaGtfHE+zyTnzX36NxY5gbC8N86yyMj4WlcQ/Zj4U11lsTHwjrWLJKWB8P2XMd"
    "z90dNtr/7rAhLoulwzZ71A27eLJ72B1etH6t8Fh4OQ6JOeFQeD/2IPUTLN8qNgtPh88goWl4hvU70f7l8FXsRNeh7NzWeW926BV/F9tbvzMvNI8jY41YIfwn"
    "9ov3x/PMaRHPiR3i+bF/vNjPlfEP8Y+xWNgStvt51L674qiwMy4LW+LQkBA2CErWxT6xV9hEztdjjzCN9qfYc6bRQ7EL9PQhe/3YOCzg+XbxUR5ay/J9497Y"
    "JqwO75LmaGzOq+/EOnFfbB+2hbdiVXNbhx1mbTE+I1YPK8MrbF2Nx1+PW1lkSnjGsWWYG56Ku2LlMD28EJ8g62azX4qXhQ9Jc0X4Mr7Nhp/zQ9HwRjwMQ0/y"
    "ze2k3WdkDm/M9juPd6bE+WGY3y5xaagT1/L0DJoMZ+du7DaSBcf5OyT73DeuEVOzIPcRKG3PYh1EUbL8ytjAirXCdBE2NeaGSbSdbsVZcavxJXFcGGGl3FDA"
    "djmQtSsWd98WfyeTKMf4zjg2jGHF3Tw2ISyPT1p1RDgan7bKzPCszwPDLLbYKEIXsePseD+bPB3nx3PD0nBa9H0fFkPEh6LkBAvtj1PDpnCA7RbEeWF5OIkV"
    "escB7j0Z34zdY6swL+yOx+iSoulxms2GqOXhVBwMa63CRms3ho/mYZ3dK8amvLYlvAk3jUm4gwdecGdrnnpX7AyL+WQYLiZak3FGQnAsHgNU3xhvjXP47iZo"
    "vI4ERYyGeHa8hG+/Dh+Et8Mr4Xg4EkuQoWs4FheLwmFxkohsD6sNwx5If4pH99jlEJ03YYrVxpfD6srYJXbAaB+4dztJC521xFC9wjgR0QbSOoahUN4uHiDX"
    "YKhoxb5tQvPwEy7cJXIGiJgW5B0RRocvnI2H4NHhO56eHyuFaeEbFjhg5VnmzjK3JRu/yge7+XI1BO6379JwOL4FXaPDm2Ef3EEPXdqHfSJmV/xT2CC6t7PT"
    "PMxykmVnG98p+iaz/0vxnjDM5/32eFhk7XIchS1m8f5U8x7Gd7PM6wxpHR1b89EqsVwCkwyJ54eh7qiABXvEqmE0PisaFoj8HbTYa8c97LTL+frYOazIYrJL"
    "7EmjgeaOiJMheyxb94DM5XTaxXIreG4uxupPhlZ26p7NW8Mza3h9rXhby5q5/naL5cKjfFCPzoPItg1qxouDMeasYeNV8ffWrSe+7rZXRWi/LQ6I/TBzdH8b"
    "uaJz7AZ5L/FTPbY5bMXbeHADHv5rmB8K+WKV8cIUc2ywlmQjsc5k9/Artp1j9jISrMfVM8Ry77iHnJPE3hBMNCuMg+099pgeL6PXWkhZFIvC0gZ5YDMsvk7n"
    "2WLkI9afZN094W2MNRAb74Dh8ezUTRQcjoXQUN/YyvgCv5TCxgV4ZWysE14Qr9toM9LZIhw7hK0eD0vExQCW2gaDk7FgOVH5GYx1xw374W2Qq7kkOCcxh7/N"
    "kgXiFeKqm+i6DJab8XOIc30egzt7hl9l2trhX3Emf/5mnzPY6L/xTMdz4qXi6CCGPhielQeew5TvQMAH5HwPTkphv3w59V74bU/f+7B9Q95uzjuN7dAZ17eh"
    "a2eM316evJjWhbFYPE/+7h+nxbLOPoGZSTjqq/CLrL0DIjfwaS3o6YTti9JhKdSOkY/b8HgOD98ppx6Gy2Hxcl55MpYNj4j7AfFZXDNFHuohSzbE/P9jnd3m"
    "rg//ZJUFMLyOvnPE+XVhK5utwn5XiZfn7Po8HywO+3n0FX7ZijGetEofmp/CYnvxzxHs9Arma8reL8dX8fvbmOUdHkqRfjo8ASmPicuPeHKlfcuEH7BygbMW"
    "4Vsx1Ma+FcPfSdjNvjWwU4rCr+Cpp6z8qWhMTP8Ju9bkl/dJX8dqz+DG2iTaT+tm/LKNFfNkg1V0rx2H4ak/+NxKDJ6nAhsgZn7v2If3BvDK31j+kvBXcfst"
    "9rwnfA+LV2HHjeE7/h7OGmN4eqaRnfFC8p2DSc6UN85hkf1s/Hz8OP5Ahw1qiVdwz+mwPZ7CkUdk6p34ZQcO2O24FCNVZ4FNWO0VEVUHu8vf4WO26UeKfWq+"
    "H0VYa57oji1+hZv62PIsTEkbOebfPnVxz9WqhSbxLNq2VTHGWJ0VmkBvKdo2wvLlYxXYyKPlffJmTV77VS5YCCU1aVSBDo0x01fx3ngE1hrLLfdB90jIOGLN"
    "IyKmLO6phimnwsM4e+/FKRX5JxdeO8mCM9WHkzDZHJ65GU+3wg+T4gWs1A5vTbbLIqzYWaXwXkwV1fXY4Vk5Y2K8EK88C7eTWH45jIxh8/phFdzMIEE1qHoZ"
    "5vrE38PNX43lx4vCq7LpGra4I7zBro/HnHhL+BwDvEnbNuHfoasqsBbPXxImxuPql4rmrGTbHPLeHG8hVR4bXcIqqhrXLzLvBbFWh8TlVUBdXTmDvgugrgW7"
    "1iVxU7Y8w6xe7FeN7+ELQ7SCuPKu12PFZs4q+akHkz2yvwWu5Dg+ZuUqRsrRtwJphrtzqCp6sL3zMknbQOfn4ePwhd/XxccQbDEMzr+Bwb5qmF9k2vqY6Gwc"
    "29Gss8jWVzT/D1bHsf0l5HuEv8vy9hnuGEiOy/FAZ3fl4a1a2KW3eb8jUR6P5fFIeZI1J9+lWSXRCmLuoFs+javFyjRtbZ2aLFKN9SfjkBP2GWj/ynJjN5xd"
    "kk1z2GMf5lxCr5Zs3UZOuN/MXcbWsHU7dVYl8XatdSfFu2SOovSYiMEKsVw5fcq3Kqe/kmWfaN4qj5dlrSLhgAz2oAxxYTgcHnPfPLxwNGxlxRnq89PhENnn"
    "Yam3xW4L3NlF7O81RjIWfJU994unn1mypQjqECM89ZYfqsZbk2X5o6o670eeSP7JZaFB/jbJuL6zYxneugk2WrFEJfVSY/KXouPNdmtppCrL9MqwU91ZAxrX"
    "sG4N9lzAUs+6s6HdaonyByGlP3w1IX2Kx2asUdq6uTJ6JVm4gTipgd9rOubi2U56o4rQ3QgqquKSpmRZbafb4Lc6mbazbynjtazyul6sCv88Y+YGaw93vonE"
    "bXi5AQ3yeW4YfMyKk4rcGT9QET0D3cdVv2+FyUXOkgvekSOewa6n/J4U2Ufk7KOy40L1+wad0iG90WpWbcnXJ6FmKzZoh/uPGHlV9n5HF3SIH76Doid56Vc9"
    "ykv0PQ/SviDbJc7quna2sRdY7jo27wEJ3eh+MXmHYaxUkxbSoArNLs26oEr0utKV+nBRkS2bZzitkrFaPXrWY4lBjnXYvpTYbODavfEue9THqO+zWFv31MD7"
    "dXmmA1uzL9R3Y93p1swjQ0c6Jtt1pO0CY8njPVnmQat11b+OMNYvYcHZvXyZr88ZZo9BENAc19wkEtrowOYYW2afMSx0GW5rGafLShfSqCvm3hzPlbE74tQd"
    "at7pvNkXor+B7K5i5T3d0H4SVsPt78fv+bwkxL9W5Cb4uC/eGN4sUoEMlVTYvxS5i8x5bHWefr+DKCkpzusZqw0HiY1aQ1wZeSovs09VKKiZMVWOvy1Ytxht"
    "ayTGd18llks9UmP2ShmirbvruNpAnqlqTq5rHcT5z642ztjitHntWL+0jCCD+i3qrp4irwQP9RKVrVmuhazfh+SdIaaDeqRVvEcX3tnZ4Hg7DrksLmaPi6Hi"
    "Uva7Qj66lKXOx2JnuHopK18m1q6BgbIibQhGbqtTmWbtmvA/RgR35YuOOK04rXOx5NexPLtWkhnLk96o3F8ni88HZJr2rFGT5pdap6nRkqzRmlTl+Kw0TLWF"
    "rdIQlCPWUnRX58d8GlWwRj3ZrEyGlXr2q+S8ptFOGR4rs1W+u0uanUenWnYuaa56KD7gWCUxITTXtPIR8lZ2rCtPdWDbEtY7TvbkkRzcWc7dtxnf5lg5O1vK"
    "umXYt5r+vJH8myx9gjRFWTblknvVAzeTZA+Ev2NGO6v0xcl/sucm2NxrpWFxFLy+ZaV1apo27FQKC7SOvSHuvJRRIPILFctwmjUO/1DBJva5M55h7YEseWMM"
    "qozu9CnBJ5emnpJ/r+LPjtkzqwtJ04PVOsHeteKuM1l+livGkqEa/rvCKk1w2gvxBoio7eo687eZXRKrVNTVjMHj6nV8KY5wXlUV70xdwFhWmGpsqPq0rNhO"
    "z1h6yUwF1i6qX/zNKuPMmK5eecWM7mF8eJ4eFcMgfdVU9dMI3fRsdpistkrPpZaI/+0QmCcau2RdUWfstZ/8ldiqj6r3Hdn1JjgaCHuP0GIwrSax2VwrrsN/"
    "h7Hk236+xqFPsfZpzPsiLj2MsxNjHsMgR/Q9B/HHAf3QIXXHKZ3TbPEwMSxVuZ7EGE+paybi1V54ZJ8KrwCvp6cP94Q5IR/K/6CL6kuTix1HYJI6uuhhLFVb"
    "hpyaqlf31jCnufEhWZXeO6yQHadYeYR6fTwtnopTVd+jsMYrWfU9jMUPs+VneqbWZrQOP6k+2+GfsjLh4/C1R3V1vWzbEBP1Cf/VR9QkXQl5eQE/LVHbPSaL"
    "tUwIDLtgpj2MVYO263l6rhrlMFR2I3UP9cEVWcS2VcfeKcra4eLnIKYS3A+UHW+Cyw4Y82PoaeRqZ1mjCKzVgdTv8UJnaHpQJX0BPDURRzfJJQMgtbvYugYS"
    "qmW54SI+r2ikuhq+IKumqkPoPPrkweXNGClFZ02cs8bOuSKpMhsmNqzizrXuT7xYy9yqGQ/UYr9S4ryYFZbZP0V6BVFbwiol3bHcSEXXqsBnJUh+wLwJRvLE"
    "fnl4q5ZdrUjSmtl5KV6oaYUHrJWe7xY3kpfFTAW2yKV5o8ToJGrAGlVYqgokdiXb7XZ7CP5K07y6a+10Nl9aqzHea87y9a3RFVqfIHNbV6vyWl0s2VL1e5gV"
    "h6cKMazAdCn7DzcvL4v6ppnuC1g31TqFPFPG52J4ppQsO1+duIAtp8bz8cHv2PeP8PB42BcOhZPhOdV3A/HR3v6T1KJd1C+/4Y8mdj2fxzra9wr79cZq19mp"
    "tyu3wIMuF4fcHW/g95Ji7idrfsFy7eHmWt5OdigTr9bBtCVlNXee6aw2zVLmz89ye55MkbJU8laZrJ6pQoPqNG/OUrkZMvLZPsdP92y9WnYYlFVMac3mWdVd"
    "0VhLV6tlcxsYrWxOadzVPKtyi5G4oxmp6mhunfuymqI1a5Uws7T12rq/rHu3W7WS+3LEc1XeTOs9w+ZVXK2N0+tm+KiHu2oby+X/kdYulaFijNxYGUPXyvJP"
    "VfrWdz7C3+JZvuLhLK+0yrqI2ua04OuUy3MyLOSY0ciqCUcJHUmTVuKootmqeBVFDm+0wgh77JyisH1oYp+mPNYYM5SWS3qK4B1kWMF/ffTCZ2IJHVwYo/4e"
    "TJbu4SF4m8O+3UM32XN9qoNDPxXeRpXeryFfhK+Ft/vCWJy2xpw9YV6YwHqj4uRQgO3Sc9nRYZr9VsjnD4VHsPmLaoPOYZK+4CDE9QvDcOouNWZFYwvUCXvV"
    "yyNCP+y+laTtMe0CPNUsDLTHRuxULozDqFPj4+56OAwJA+w2MHQNQyF7dMh1nEK6WzHiPPFyXejNc0vx+2z7drXrAhlnrSx4vW5/MW7dgLWux7CLsfvCuCYs"
    "0tdPj2vDQL15X8zdPR4g3Sk+foPsn8rpT8i5e+naTY/yEDnGxKNy2ONqysdx/nEr5NntqNpytPtuCZPJX83V9Dw2adgkzKLxQFe7yF/PyQkN5ax9OKa/LPa4"
    "Y3pWdpiHumc5q6G/h7CsqjIsVnGnpyV5Ya48tMm9Oe6dSsMjtJ2sh9hqvVFhtDp0CjnHOtvAMyfZZFL4jAU/wvkrVJerZYQ+Vnma/s/TZr5Kqb+r/cNMMo0z"
    "o7qrz8lDs/SVa8PRuJBFq6pbj5lx0HrPZDrtNeNDnUIBBOTqUEdB0x6d+A8hIeeEbPajzqCZsXvUFd+Kh3V8+C88kDrgwfEsV2vBaLN4FV5pCMklVG0/wlo1"
    "8/MyNszNYjPHymVFenXzemcdV67o6xQfzmK6OrwvyZ50lDVjrat5WaRsEUfl3NeRPatnbN+WXWqIgJrWOW3dUs6r6UYSq1S0y0vuqyIS68T3RVXV7NnK0+54"
    "UMTVo2VZNWddkfiEOL2DxHkyaqmseqvJ07XxXVU7PKgiqmrNZ3B7abvkxufkgCqiuVF8TZRXzaL3GDbMtWu9TKZUc+eJsypWqeBMPZCxQX18UcFYXXZok2me"
    "I7bbWyudV2eBcqyWrm+IZdUtDa23CPe/6Hpj2KjBe+WMFYrffe6vz6sPyOKVWX1U/JOz1EnlQ2d1q9RUeUx0diOdR/Fr4rj0vVk9P+OsUZlWc636J3fcY7yi"
    "HRfIW+fEmeEXMfhD+Jufj+SK1WFDWBnWOG4U5U1wUW0VVisY583wJDl7w/ibfDNaTvia3ybowtPT16nQ/CnZh8jId4SvQ7Os6r4x/B3SmrFg0fA/uO6NPX8X"
    "zxMrM2XK++OVstMaTKk7hvVpjk1lrwsyBq6tLr1LxDRltbPl1i8ya57h75vZs8BfM3/Xh/WPROtbPjUQwadZkGXYpK5jbjjFjjk63kNZPdCb5UrwUQdWLcFi"
    "TcVQykR6uqwfqRAO8G8+n7V0dn9M37fVz6qhObxXm6Y3wGyX9GxTRfOYsVSZn68zaIcbfgk/6KFbq6n+Gf4LR82yJ3+/g4r01O9sZ4/yRHoicy1spScY10Fm"
    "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"
)

SRC_EXTS = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.webp'}


def target_sizes():
    raw = zlib.decompress(base64.b64decode(_H_PAYLOAD))
    hs = struct.unpack('>%dH' % (len(raw) // 2), raw)
    return [(MAX_SIDE, h) for h in hs]


def job(args):
    src, dst, w, h, quality, overwrite = args
    dst = Path(dst)
    if not overwrite and dst.exists() and dst.stat().st_size > 0:
        return 0
    from PIL import Image
    with Image.open(src) as im:
        im = im.convert('RGB')
        if im.size != (w, h):
            im = im.resize((w, h), Image.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst, 'JPEG', quality=quality)
    return 1


def main():
    ap = argparse.ArgumentParser(description='Resize images to 3200px long side (self-contained, no manifest needed)')
    ap.add_argument('--src', required=True, help='原始图片目录（00000.png ... 07767.png）')
    ap.add_argument('--out', required=True, help='输出目录，例如 .../dataset_3200/images')
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--quality', type=int, default=92)
    ap.add_argument('--overwrite', action='store_true', help='忽略已存在的输出，强制重新生成')
    ap.add_argument('--max', type=int, default=0, help='只处理前 N 张（调试用）')
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    if not src.is_dir():
        sys.exit(f'[ERROR] 源目录不存在: {src}')
    out.mkdir(parents=True, exist_ok=True)

    targets = target_sizes()
    n = len(targets)
    if args.max:
        n = min(n, args.max)

    # 源文件：按文件名里的编号映射到尺寸表（00000.png -> 第 0 项）
    by_idx = {}
    for p in src.iterdir():
        if p.is_file() and p.suffix.lower() in SRC_EXTS and p.stem.isdigit():
            by_idx[int(p.stem)] = p

    missing = [i for i in range(n) if i not in by_idx]
    if missing:
        samples = [f'{i:05d}.png' for i in missing[:5]]
        sys.exit(f'[ERROR] 源目录 {src} 缺少 {len(missing)} 张，例如 {samples}；'
                 f'文件名应与 images.txt 的 00000.png...07767.png 对应')

    jobs = []
    for i in range(n):
        src_p = by_idx[i]
        dst_p = out / f'{i:05d}.jpg'
        w, h = targets[i]
        jobs.append((str(src_p), str(dst_p), w, h, args.quality, args.overwrite))

    print(f'开始: {len(jobs)} 张 -> {out} (workers={args.workers}, quality={args.quality}, 长边={MAX_SIDE})', flush=True)
    t0 = time.time()
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for i, made in enumerate(ex.map(job, jobs, chunksize=8), 1):
            done += made
            if i % 200 == 0 or i == len(jobs):
                el = max(time.time() - t0, 1e-6)
                print(f'  {i}/{len(jobs)}  {el:.0f}s  ({i / el:.1f} 张/s)', flush=True)
    mp = sum(w * h for w, h in targets[:n]) / 1e6
    print(f'完成: 本次生成/覆盖 {done} 张, 跳过已存在 {len(jobs) - done} 张, '
          f'用时 {time.time() - t0:.0f}s, 输出像素合计 {mp:.1f} MP')
    print('把 --out 指向 dataset_3200/images（与其 sparse/0 配套）；DIVSHOT 里 Max Resolution 填 3200。')


if __name__ == '__main__':
    main()
