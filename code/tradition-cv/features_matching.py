"""Phase 5 配套代码：F 组（边缘/局部特征）+ H 组（描述子）+ I 组（几何配准）。

运行：python features_matching.py
依赖：numpy 必需；cv2 优先（特征/匹配需要），缺失时仅运行 numpy 可实现部分。
"""
import numpy as np

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    cv2 = None
    HAS_CV2 = False


# ---------- F.1 Sobel（从零） ----------
def sobel(gray):
    kx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], float)
    ky = kx.T
    p = np.pad(gray.astype(float), 1, mode="reflect")
    H, W = gray.shape
    gx = np.empty_like(gray, dtype=float)
    gy = np.empty_like(gray, dtype=float)
    for y in range(H):
        for x in range(W):
            patch = p[y:y+3, x:x+3]
            gx[y, x] = (patch * kx).sum()
            gy[y, x] = (patch * ky).sum()
    return np.hypot(gx, gy)


# ---------- F.4 Harris（从零） ----------
def harris_response(gray, k=0.04):
    mag = sobel(gray)
    gx = cv2.Sobel(gray.astype(float), cv2.CV_64F, 1, 0, 3) if HAS_CV2 else None
    if gx is None:  # 无 cv2 时用梯度近似
        gx = np.gradient(gray.astype(float), axis=1)
        gy = np.gradient(gray.astype(float), axis=0)
        Ixx, Iyy, Ixy = gx*gx, gy*gy, gx*gy
    else:
        gy = cv2.Sobel(gray.astype(float), cv2.CV_64F, 0, 1, 3)
        Ixx, Iyy, Ixy = gx*gx, gy*gy, gx*gy
    # 用简单盒式平滑（可换 GaussianBlur）
    def smooth(x, r=2):
        p = np.pad(x, r, mode="reflect")
        out = np.empty_like(x)
        H, W = x.shape
        for y in range(H):
            for xx in range(W):
                out[y, xx] = p[y:y+2*r+1, xx:xx+2*r+1].mean()
        return out
    det = smooth(Ixx)*smooth(Iyy) - smooth(Ixy)**2
    tr = smooth(Ixx) + smooth(Iyy)
    return det - k*tr**2


# ---------- H.1 LBP（从零） ----------
def lbp(gray, P=8, R=1):
    H, W = gray.shape
    out = np.zeros_like(gray)
    for p in range(P):
        dx = int(round(R*np.cos(2*np.pi*p/P)))
        dy = int(round(-R*np.sin(2*np.pi*p/P)))
        shifted = np.roll(np.roll(gray, dy, 0), dx, 1)
        out |= ((shifted >= gray).astype(np.uint8) << p)
    return out


# ---------- I.1 单应变换应用（从零） ----------
def warp_perspective_np(img, H, size):
    Hh, Ww = size
    invH = np.linalg.inv(H)
    yy, xx = np.mgrid[0:Hh, 0:Ww]
    pts = np.stack([xx.ravel(), yy.ravel(), np.ones(xx.size)])
    src = invH @ pts
    src = src[:2] / src[2]
    sx = src[0].reshape(Hh, Ww)
    sy = src[1].reshape(Hh, Ww)
    valid = (sx >= 0) & (sx < img.shape[1]-1) & (sy >= 0) & (sy < img.shape[0]-1)
    out = np.zeros((Hh, Ww), dtype=img.dtype)
    x0 = np.floor(sx).astype(int); y0 = np.floor(sy).astype(int)
    out[valid] = img[y0[valid], x0[valid]]   # 最近邻插值
    return out


def demo():
    rng = np.random.default_rng(0)
    # 合成带纹理的图
    gray = (np.kron(np.indices((25, 25)).sum(0) % 2, np.ones((4, 4)))*60
            + rng.normal(0, 5, (100, 100))).astype("uint8")
    gray = np.clip(gray, 0, 255).astype("uint8")

    sob = sobel(gray)
    harris = harris_response(gray)
    lbp_img = lbp(gray)

    def save(name, arr):
        arr = np.clip(arr, 0, 255).astype("uint8")
        try:
            import cv2
            cv2.imwrite(f"/tmp/phase5_{name}.png", arr)
        except ImportError:
            from PIL import Image
            Image.fromarray(arr).save(f"/tmp/phase5_{name}.png")

    save("sobel", sob)
    save("harris", harris)
    save("lbp", lbp_img)

    # I.4 拼接演示（需 cv2 完整流程）
    if HAS_CV2:
        # 用合成图平移+重叠模拟两视图
        img = np.tile(np.linspace(0, 255, 100, dtype="uint8"), (100, 1))
        M = np.float32([[1, 0, 40], [0, 1, 0]])
        shifted = cv2.warpAffine(img, M, (100, 100))
        orb = cv2.ORB_create(nfeatures=300)
        k1, d1 = orb.detectAndCompute(img, None)
        k2, d2 = orb.detectAndCompute(shifted, None)
        if d1 is not None and d2 is not None:
            matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
            good = [m for m, n in matches if m.distance < 0.75*n.distance]
            print("ORB good matches:", len(good))
            if len(good) >= 4:
                src = np.float32([k1[m.queryIdx].pt for m in good])
                dst = np.float32([k2[m.trainIdx].pt for m in good])
                Hm, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
                if Hm is not None:
                    print("homography inliers:", int(mask.sum()), "/", len(good))
                    pano = warp_perspective_np(shifted, np.linalg.inv(Hm), (100, 140))
                    pano[:, :100] = img
                    save("panorama", pano)
        print("cv2: True")
    else:
        print("cv2: False (skip ORB/matching/panorama)")

    print("wrote /tmp/phase5_*.png")


if __name__ == "__main__":
    demo()
