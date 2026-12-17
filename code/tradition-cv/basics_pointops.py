"""Phase 2 配套代码：A 组（地基）与 B 组（点运算）核心逻辑。

运行（任选带 numpy 的解释器）：
    python basics_pointops.py [可选图片路径]

依赖：numpy 必需；图像 I/O 优先用 cv2，缺失时自动回退 Pillow。
无输入图片时用合成图演示，便于直接跑通验证。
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


# ---------- A.1 / A.2 图像表示与色彩空间 ----------
def rgb_to_gray(rgb: np.ndarray) -> np.ndarray:
    """RGB(float [0,1]) -> 灰度，BT.709 权重。"""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# ---------- A.3 噪声模型 ----------
def add_noise(img: np.ndarray, kind="gauss", sigma=0.05, p=0.02,
              seed=0) -> np.ndarray:
    """给 uint8 图像加高斯或椒盐噪声。"""
    rng = np.random.default_rng(seed)
    x = img.astype(np.float32) / 255.0
    if kind == "gauss":
        x = x + rng.normal(0, sigma, x.shape)
    elif kind == "sp":
        mask = rng.random(x.shape[:2])
        x[mask < p / 2] = 0.0
        x[mask > 1 - p / 2] = 1.0
    else:
        raise ValueError("kind must be 'gauss' or 'sp'")
    return np.clip(x * 255, 0, 255).astype(np.uint8)


# ---------- A.4 卷积（教学实现，含边界模式） ----------
def convolve2d(img: np.ndarray, kernel: np.ndarray,
               pad_mode="reflect") -> np.ndarray:
    """二维相关/卷积教学实现（对称核下等价于卷积）。"""
    kh, kw = kernel.shape
    ph, pw = kh // 2, kw // 2
    p = np.pad(img.astype(np.float64), ((ph, ph), (pw, pw)), mode=pad_mode)
    out = np.empty_like(img, dtype=np.float64)
    for i in range(img.shape[0]):
        for j in range(img.shape[1]):
            out[i, j] = np.sum(p[i:i + kh, j:j + kw] * kernel)
    return out


# ---------- B.1 伽马 LUT ----------
def gamma_lut(gamma: float = 0.45) -> np.ndarray:
    """生成 uint8 查找表；gamma<1 提亮，gamma>1 压暗。"""
    return np.array([((i / 255.0) ** gamma) * 255
                     for i in range(256)]).astype(np.uint8)


# ---------- B.2 直方图均衡（从零） ----------
def hist_equalize(gray: np.ndarray) -> np.ndarray:
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    cdf = hist.cumsum()
    cdf = 255.0 * cdf / cdf[-1]
    return cdf[gray].astype(np.uint8)


# ---------- B.3 Otsu（从零） ----------
def otsu_threshold(gray: np.ndarray) -> int:
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    p = hist / hist.sum()
    w0 = np.cumsum(p)
    mu_t = np.sum(np.arange(256) * p)
    mu0 = np.cumsum(np.arange(256) * p) / np.maximum(w0, 1e-12)
    w1 = 1.0 - w0
    mu1 = (mu_t - w0 * mu0) / np.maximum(w1, 1e-12)
    var = w0 * w1 * (mu0 - mu1) ** 2
    return int(np.argmax(var))


def imread_gray(path: str) -> np.ndarray:
    if _HAS_CV2:
        return cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    return np.array(Image.open(path).convert("L"))


def imwrite(path: str, arr: np.ndarray) -> None:
    if _HAS_CV2:
        cv2.imwrite(path, arr)
    else:
        Image.fromarray(arr).save(path)


def apply_lut(img: np.ndarray, lut: np.ndarray) -> np.ndarray:
    if _HAS_CV2:
        return cv2.LUT(img, lut)
    return lut[img]


def demo():
    if len(sys.argv) > 1:
        img = imread_gray(sys.argv[1])
        if img is None:
            raise SystemExit(f"cannot read {sys.argv[1]}")
    else:
        base = np.tile(np.linspace(20, 230, 256, dtype=np.uint8), (256, 1))
        img = add_noise(base, "sp", p=0.02, seed=1)

    print("I/O backend:", "cv2" if _HAS_CV2 else "pillow")
    print("shape/dtype:", img.shape, img.dtype)

    g = add_noise(img, "gauss", sigma=0.03, seed=2)
    sp = add_noise(img, "sp", p=0.02, seed=3)

    eq = hist_equalize(img)
    t = otsu_threshold(img)
    print("Otsu threshold:", t)

    gamma_out = apply_lut(img, gamma_lut(0.45))

    sharp = convolve2d(img, np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]],
                                     dtype=np.float64))
    sharp = np.clip(sharp, 0, 255).astype(np.uint8)

    for name, arr in [("orig", img), ("gauss_noise", g), ("sp_noise", sp),
                      ("equalized", eq), ("gamma045", gamma_out),
                      ("sharpen", sharp)]:
        imwrite(f"/tmp/phase2_{name}.png", arr)
    print("wrote /tmp/phase2_*.png")


if __name__ == "__main__":
    demo()
