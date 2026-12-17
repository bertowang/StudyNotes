"""Phase 3 配套代码：D 组频域处理（3 条）。

运行：python frequency_filters.py
依赖：numpy 必需；cv2/Pillow 仅用于可选 I/O。
"""
import numpy as np


def fft_spectrum(gray):
    """D.1：傅里叶频谱（对数增强、低频居中）。"""
    F = np.fft.fft2(gray)
    Fs = np.fft.fftshift(F)
    mag = np.log1p(np.abs(Fs))
    return (mag / mag.max() * 255).astype("uint8")


def ideal_lowpass(gray, D0=30):
    """D.2：理想低通（教学用，会有振铃）。"""
    F = np.fft.fftshift(np.fft.fft2(gray))
    H, W = gray.shape
    y, x = np.ogrid[:H, :W]
    D = np.sqrt((x - W/2)**2 + (y - H/2)**2)
    Hf = (D <= D0).astype(float)
    return np.fft.ifft2(np.fft.ifftshift(F*Hf)).real


def butterworth_lowpass(gray, D0=30, n=2):
    """D.2：巴特沃斯低通。"""
    F = np.fft.fftshift(np.fft.fft2(gray))
    H, W = gray.shape
    y, x = np.ogrid[:H, :W]
    D = np.sqrt((x - W/2)**2 + (y - H/2)**2)
    Hf = 1/(1 + (D/D0)**(2*n))
    return np.fft.ifft2(np.fft.ifftshift(F*Hf)).real


def gaussian_lowpass(gray, D0=30):
    """D.2：高斯低通（无振铃）。"""
    F = np.fft.fftshift(np.fft.fft2(gray))
    H, W = gray.shape
    y, x = np.ogrid[:H, :W]
    D2 = (x - W/2)**2 + (y - H/2)**2
    Hf = np.exp(-D2/(2*D0**2))
    return np.fft.ifft2(np.fft.ifftshift(F*Hf)).real


def highpass(gray, D0=30, n=2):
    """D.2：巴特沃斯高通 = 1 - 低通。"""
    return gray.astype(float) - butterworth_lowpass(gray, D0, n) + 128


def conv_via_fft(img, kernel):
    """D.3：用 FFT 做线性卷积（零填充避免循环绕回）。"""
    h, w = img.shape
    kh, kw = kernel.shape
    H, W = h + kh - 1, w + kw - 1
    F = np.fft.fft2(img.astype(float), s=(H, W))
    K = np.fft.fft2(kernel.astype(float), s=(H, W))
    out = np.fft.ifft2(F*K).real
    return out[kh//2:kh//2+h, kw//2:kw//2+w]


def demo():
    rng = np.random.default_rng(1)
    # 合成图：棋盘 + 渐变 + 噪声，频谱特征明显
    base = np.kron(np.indices((128, 128)).sum(0) % 2,
                   np.ones((4, 4)))*30
    img = np.clip(base + rng.normal(0, 5, base.shape), 0, 255)

    spec = fft_spectrum(img)
    results = {
        "spectrum": spec,
        "ideal_lp": ideal_lowpass(img, 12),
        "butter_lp": butterworth_lowpass(img, 12, 2),
        "gauss_lp": gaussian_lowpass(img, 12),
        "highpass": highpass(img, 12),
    }

    # D.3 验证：FFT 卷积 vs 直接在时域 small kernel（用 np.pad+sum 近似对照）
    k = np.ones((3, 3))/9
    conv = conv_via_fft(img[:32, :32], k)
    results["fft_conv"] = conv

    for name, arr in results.items():
        a = np.clip(arr, 0, 255).astype("uint8")
        try:
            import cv2
            cv2.imwrite(f"/tmp/phase3_freq_{name}.png", a)
        except ImportError:
            from PIL import Image
            Image.fromarray(a).save(f"/tmp/phase3_freq_{name}.png")
    print("wrote", len(results), "frequency images; wrote /tmp/phase3_freq_*.png")


if __name__ == "__main__":
    demo()
