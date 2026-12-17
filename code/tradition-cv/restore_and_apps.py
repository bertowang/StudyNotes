"""Phase 6 配套代码：J 组（复原）+ K 组（高层任务）+ L 组（工程化）。

运行：python restore_and_apps.py
依赖：numpy 必需；cv2 优先（去模糊/inpaint/光流等），缺失时仅跑 numpy 部分。
"""
import numpy as np

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    cv2 = None
    HAS_CV2 = False


# ---------- J.1 维纳滤波去模糊（从零） ----------
def wiener_deblur(img, psf, K=0.01):
    H, W = img.shape
    Hf = np.fft.fft2(psf, s=(H, W))
    G = np.fft.fft2(img.astype(float))
    Hc = np.conj(Hf)
    F = (Hc / (np.abs(Hf)**2 + K)) * G
    return np.fft.ifft2(F).real


def motion_psf(size=15, angle=0):
    psf = np.zeros((size, size))
    c = size // 2
    for i in range(size):
        x = int(round(c + (i-c)*np.cos(angle)))
        y = int(round(c + (i-c)*np.sin(angle)))
        if 0 <= x < size and 0 <= y < size:
            psf[y, x] = 1
    return psf / psf.sum()


# ---------- J.2 Richardson-Lucy（从零） ----------
def richardson_lucy(img, psf, iterations=15, eps=1e-10):
    f = np.full_like(img, img.mean(), dtype=float)
    psf_flip = psf[::-1, ::-1]

    def conv(x, k):
        # 用 FFT 卷积（same 尺寸）
        H, W = x.shape
        return np.fft.ifft2(np.fft.fft2(x) * np.fft.fft2(k, s=(H, W))).real

    for _ in range(iterations):
        blurred = conv(f, psf)
        ratio = img / (blurred + eps)
        f = f * conv(ratio, psf_flip)
    return f


# ---------- J.3 单图插值"伪超分" ----------
def upscale_nearest(img, scale=2):
    return np.kron(img, np.ones((scale, scale), dtype=img.dtype))


# ---------- L.3 质量指标（从零） ----------
def psnr(a, b, maxv=255.0):
    mse = np.mean((a.astype(float) - b.astype(float))**2)
    if mse == 0:
        return float("inf")
    return 10 * np.log10(maxv**2 / mse)


def ssim_simple(a, b, C1=6.5025, C2=58.5225):
    a, b = a.astype(float), b.astype(float)
    ma, mb = a.mean(), b.mean()
    va, vb = a.var(), b.var()
    cov = ((a-ma)*(b-mb)).mean()
    return ((2*ma*mb+C1)*(2*cov+C2)) / ((ma**2+mb**2+C1)*(va+vb+C2))


# ---------- L.4 F1 阈值扫描 ----------
def best_f1_threshold(scores, gts):
    best = (0.0, -1.0)
    for t in np.linspace(scores.min(), scores.max(), 100):
        pred = scores >= t
        tp = (pred & gts).sum()
        fp = (pred & ~gts).sum()
        fn = (~pred & gts).sum()
        p = tp/(tp+fp+1e-9)
        r = tp/(tp+fn+1e-9)
        f1 = 2*p*r/(p+r+1e-9)
        if f1 > best[1]:
            best = (t, f1)
    return best


# ---------- demo ----------
def save(path, arr):
    arr = np.clip(arr, 0, 255).astype("uint8")
    if HAS_CV2:
        cv2.imwrite(path, arr)
    else:
        from PIL import Image
        Image.fromarray(arr).save(path)


def demo():
    rng = np.random.default_rng(0)
    # 合成清晰图
    clean = (np.kron(np.indices((32, 32)).sum(0) % 2, np.ones((4, 4)))*100).astype(float)
    clean = np.clip(clean, 0, 255)
    psf = motion_psf(9, angle=0.2)
    # 模拟模糊（FFT 卷积）
    blurred = np.fft.ifft2(np.fft.fft2(clean)*np.fft.fft2(psf, s=clean.shape)).real

    wiener = wiener_deblur(blurred, psf, K=0.01)
    rl = richardson_lucy(blurred, psf, iterations=10)
    up2 = upscale_nearest(np.clip(blurred, 0, 255).astype("uint8"), 2)

    print("PSNR blurred vs clean:", round(psnr(blurred, clean), 2))
    print("PSNR wiener vs clean:", round(psnr(wiener, clean), 2))
    print("SSIM blurred vs clean:", round(ssim_simple(blurred, clean), 3))
    print("SSIM wiener vs clean:", round(ssim_simple(wiener, clean), 3))

    scores = rng.random(200)
    gts = scores + rng.normal(0, 0.2, 200) > 0.5
    print("best F1 threshold:", tuple(round(x, 3) for x in best_f1_threshold(scores, gts)))

    save("/tmp/phase6_clean.png", clean)
    save("/tmp/phase6_blurred.png", blurred)
    save("/tmp/phase6_wiener.png", wiener)
    save("/tmp/phase6_rl.png", rl)
    save("/tmp/phase6_up2x.png", up2)

    if HAS_CV2:
        mask = np.zeros(clean.shape, np.uint8)
        mask[40:60, 40:60] = 255
        inp = cv2.inpaint(np.clip(blurred, 0, 255).astype("uint8"), mask, 3,
                          cv2.INPAINT_TELEA)
        save("/tmp/phase6_inpaint.png", inp)
        print("cv2: True (inpaint done)")
    else:
        print("cv2: False (skip inpaint)")


if __name__ == "__main__":
    demo()
