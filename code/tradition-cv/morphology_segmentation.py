"""Phase 4 配套代码：E 组形态学（4 条）+ G 组分割（6 条）。

运行：python morphology_segmentation.py
依赖：numpy 必需；cv2 优先、Pillow 回退仅用于可选 I/O。
部分算法（分水岭/GrabCut/水平集）优先调 cv2/skimage，缺失时给出实现或跳过提示。
"""
import numpy as np

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    cv2 = None
    HAS_CV2 = False

_HAS_SKIMAGE = False
try:
    from skimage.segmentation import morphological_chan_vese
    _HAS_SKIMAGE = True
except ImportError:
    pass


# ---------- E.1 腐蚀 / 膨胀（二值，从零） ----------
def _pad(bw, r, value=False):
    return np.pad(bw, r, mode="constant", constant_values=value)


def erode(bw, k=3):
    r = k // 2
    p = _pad(bw, r)
    H, W = bw.shape
    out = np.empty_like(bw)
    for y in range(H):
        for x in range(W):
            out[y, x] = p[y:y+k, x:x+k].all()
    return out


def dilate(bw, k=3):
    r = k // 2
    p = _pad(bw, r)
    H, W = bw.shape
    out = np.empty_like(bw)
    for y in range(H):
        for x in range(W):
            out[y, x] = p[y:y+k, x:x+k].any()
    return out


# ---------- E.2 开 / 闭 / 梯度 ----------
def opening(bw, k=3):
    return dilate(erode(bw, k), k)


def closing(bw, k=3):
    return erode(dilate(bw, k), k)


def morph_grad(bw, k=3):
    return dilate(bw, k) & ~erode(bw, k)


# ---------- E.3 顶帽 / 黑帽（灰度，从零） ----------
def opening_gray(gray, k=3):
    r = k // 2
    p = np.pad(gray.astype(float), r, mode="reflect")
    H, W = gray.shape
    tmp = np.empty_like(p)
    for y in range(r, r+H):
        for x in range(r, r+W):
            tmp[y, x] = p[y-r:y+r+1, x-r:x+r+1].min()
    out = np.empty_like(tmp)
    for y in range(r, r+H):
        for x in range(r, r+W):
            out[y, x] = tmp[y-r:y+r+1, x-r:x+r+1].max()
    return out[r:r+H, r:r+W]


def tophat(gray, k=5):
    return gray.astype(float) - opening_gray(gray, k)


def blackhat(gray, k=5):
    return closing_gray(gray, k) - gray.astype(float)


def closing_gray(gray, k=3):
    r = k // 2
    p = np.pad(gray.astype(float), r, mode="reflect")
    H, W = gray.shape
    tmp = np.empty_like(p)
    for y in range(r, r+H):
        for x in range(r, r+W):
            tmp[y, x] = p[y-r:y+r+1, x-r:x+r+1].max()
    out = np.empty_like(tmp)
    for y in range(r, r+H):
        for x in range(r, r+W):
            out[y, x] = tmp[y-r:y+r+1, x-r:x+r+1].min()
    return out[r:r+H, r:r+W]


# ---------- G.2 区域生长 ----------
def region_growing(img, seeds, thresh):
    H, W = img.shape
    labels = np.zeros((H, W), np.int32)
    label = 1
    for sy, sx in seeds:
        if labels[sy, sx]:
            continue
        base = int(img[sy, sx])
        stack = [(sy, sx)]
        while stack:
            cy, cx = stack.pop()
            if not (0 <= cy < H and 0 <= cx < W):
                continue
            if labels[cy, cx] or abs(int(img[cy, cx]) - base) > thresh:
                continue
            labels[cy, cx] = label
            stack += [(cy+1, cx), (cy-1, cx), (cy, cx+1), (cy, cx-1)]
        label += 1
    return labels


# ---------- G.4 K-means（从零，教学） ----------
def kmeans_1d(x, K=4, iters=20, seed=0):
    rng = np.random.default_rng(seed)
    centers = rng.choice(x, K, replace=False).astype(float)
    for _ in range(iters):
        d = np.abs(x[:, None] - centers[None, :])
        labels = d.argmin(1)
        new = np.array([x[labels == k].mean() if (labels == k).any()
                        else centers[k] for k in range(K)])
        if np.allclose(new, centers):
            break
        centers = new
    return labels, centers


# ---------- I/O ----------
def imwrite(path, arr):
    arr = np.clip(arr, 0, 255).astype("uint8")
    if HAS_CV2:
        cv2.imwrite(path, arr)
    else:
        from PIL import Image
        Image.fromarray(arr).save(path)


def demo():
    rng = np.random.default_rng(0)
    # 合成：两块重叠的亮方块 + 噪声（适合形态学/分割演示）
    img = np.zeros((200, 200), np.uint8)
    img[40:120, 40:120] = 200
    img[90:160, 90:160] = 200
    img = np.clip(img + rng.normal(0, 10, img.shape), 0, 255).astype("uint8")
    bw = (img > 120)

    results = {
        "orig": img,
        "bw": bw.astype(np.uint8) * 255,
        "erode": erode(bw, 5).astype(np.uint8) * 255,
        "dilate": dilate(bw, 5).astype(np.uint8) * 255,
        "opening": opening(bw, 5).astype(np.uint8) * 255,
        "closing": closing(bw, 5).astype(np.uint8) * 255,
        "grad": morph_grad(bw, 5).astype(np.uint8) * 255,
        "tophat": tophat(img, 9),
        "region_grow": region_growing(img, [(70, 70)], 40) * 60,
        "kmeans4": kmeans_1d(img.flatten(), 4)[0].reshape(img.shape) * 60,
    }

    if HAS_CV2:
        # G.3 分水岭
        grad = cv2.morphologyEx(img, cv2.MORPH_GRADIENT,
                                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
        markers = np.zeros_like(img, np.int32)
        markers[60:100, 60:100] = 1
        markers[110:150, 110:150] = 2
        ws = cv2.watershed(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), markers)
        results["watershed"] = (ws * 60).astype(np.uint8)
        # G.5 GrabCut
        bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        mask = np.zeros(img.shape, np.uint8)
        bgd = np.zeros((1, 65), np.float64)
        fgd = np.zeros((1, 65), np.float64)
        cv2.grabCut(bgr, mask, (35, 35, 90, 90), bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        results["grabcut"] = np.where((mask == 2) | (mask == 0), 0, 255).astype(np.uint8)
    else:
        print("skip watershed/grabcut (need cv2)")

    if _HAS_SKIMAGE:
        results["chan_vese"] = morphological_chan_vese(
            img / 255.0, num_iter=20, init_level_set="checkerboard") * 255
    else:
        print("skip chan-vese (need skimage)")

    for name, arr in results.items():
        imwrite(f"/tmp/phase4_{name}.png", arr)
    print("cv2:", HAS_CV2, "| wrote", len(results), "images to /tmp/phase4_*.png")


if __name__ == "__main__":
    demo()
