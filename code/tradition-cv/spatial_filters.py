"""Phase 3 配套代码：C 组空间滤波（7 种）从零实现 / 对照。

运行：python spatial_filters.py [可选图片路径]
依赖：numpy 必需；cv2 优先、缺失时用 Pillow 做 I/O。
"""
import sys
import numpy as np

try:
    import cv2
    _HAS_CV2 = True
except ImportError:
    cv2 = None
    _HAS_CV2 = False
    from PIL import Image


def imread_gray(path):
    if _HAS_CV2:
        return cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    return np.array(Image.open(path).convert("L"))


def imwrite(path, arr):
    arr = np.clip(arr, 0, 255).astype("uint8")
    if _HAS_CV2:
        cv2.imwrite(path, arr)
    else:
        Image.fromarray(arr).save(path)


def box(img, a):
    if _HAS_CV2:
        return cv2.blur(img, (a, a))
    return boxfilter_np(img, a)


def _gauss_kernel1d(sigma):
    r = int(3*sigma)
    x = np.arange(-r, r+1)
    g = np.exp(-x**2/(2*sigma**2))
    return g/g.sum()


def gauss(img, s):
    if _HAS_CV2:
        return cv2.GaussianBlur(img, (0, 0), s)
    k = _gauss_kernel1d(s)
    tmp = np.apply_along_axis(lambda col: np.convolve(col, k, "same"), 0, img)
    return np.apply_along_axis(lambda row: np.convolve(row, k, "same"), 1, tmp)


def median(img, k=5):
    if _HAS_CV2:
        return cv2.medianBlur(img, k)
    p = np.pad(img, k // 2, mode="reflect")
    H, W = img.shape
    out = np.empty_like(img)
    for y in range(H):
        for x in range(W):
            out[y, x] = np.median(p[y:y+k, x:x+k])
    return out


def boxfilter_np(img, k):
    """用积分图做均值滤波（C.1）。"""
    H, W = img.shape
    r = k // 2
    p = np.pad(img.astype(np.float64), r, mode="reflect")   # 四边各补 r
    S = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0)))  # 前导 0，便于矩形和
    out = np.empty_like(img, dtype=np.float64)
    for y in range(H):
        for x in range(W):
            y0, x0 = y, x                       # padded 图中窗口左上
            y1, x1 = y + 2*r + 1, x + 2*r + 1  # S 中右下（1-indexed）
            out[y, x] = (S[y1, x1] - S[y0, x1]
                         - S[y1, x0] + S[y0, x0]) / (k * k)
    return out


def bilateral(img, k=9, ss=40, sr=60):
    """双边滤波教学实现（C.4）。"""
    x = img.astype(np.float64)
    p = np.pad(x, k // 2, mode="reflect")
    H, W = x.shape
    yy, xx = np.mgrid[0:k, 0:k]
    ws = np.exp(-((yy-k//2)**2 + (xx-k//2)**2) / (2*ss**2))
    out = np.empty_like(x)
    for y in range(H):
        for x0 in range(W):
            patch = p[y:y+k, x0:x0+k]
            c = p[y+k//2, x0+k//2]
            w = ws * np.exp(-(patch - c)**2 / (2*sr**2))
            out[y, x0] = (patch*w).sum() / (w.sum() + 1e-9)
    return out


def guided_filter(I, p, r=8, eps=0.04**2):
    """引导滤波（C.5，灰度版）。"""
    def bf(x):
        if _HAS_CV2:
            return cv2.boxFilter(x, -1, (2*r+1, 2*r+1)).astype(np.float64)
        return boxfilter_np(x, 2*r+1)
    I, p = I.astype(np.float64), p.astype(np.float64)
    mI, mp = bf(I), bf(p)
    corrI, corrIp = bf(I*I), bf(I*p)
    varI, covIp = corrI - mI*mI, corrIp - mI*mp
    a = covIp/(varI+eps)
    b = mp - a*mI
    return bf(a)*I + bf(b)


def unsharp(img, sigma=1.2, k=0.8, thresh=0):
    """USM 锐化（C.6）。"""
    f = img.astype(np.float32)
    blur = gauss(f, sigma)
    detail = f - blur
    if thresh:
        detail[np.abs(detail) < thresh] = 0
    return np.clip(f + k*detail, 0, 255)


def demo():
    if len(sys.argv) > 1:
        img = imread_gray(sys.argv[1])
    else:
        rng = np.random.default_rng(0)
        base = np.tile(np.linspace(20, 230, 256, dtype=np.uint8), (256, 1))
        img = np.clip(base.astype(np.int16)
                      + rng.normal(0, 12, (256, 256)), 0, 255).astype("uint8")
        img[rng.random((256, 256)) < 0.01] = 0   # 加少量椒盐

    print("I/O backend:", "cv2" if _HAS_CV2 else "pillow", "| shape:", img.shape)
    results = {
        "orig": img,
        "box5": box(img, 5),
        "gauss1.5": gauss(img, 1.5),
        "median5": median(img, 5),
        "box_np": boxfilter_np(img, 5),
        "bilateral": bilateral(img),
        "guided": guided_filter(img, img),
        "unsharp": unsharp(img),
    }
    for name, arr in results.items():
        imwrite(f"/tmp/phase3_{name}.png", arr)
    print("wrote", len(results), "images to /tmp/phase3_*.png")


if __name__ == "__main__":
    demo()
