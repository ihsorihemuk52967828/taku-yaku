#!/usr/bin/env python3
"""宅訳 dmg の背景（ドラッグ導入の案内）を作る。

使い方: python3 make_background.py
出力: dmg-background.png（720x520）と dmg-background@2x.png
アイコン配置（create-dmg 側と合わせること）:
  宅訳.app … 中心 (190, 215)
  Applications … 中心 (530, 215)
  はじめにお読みください.txt … 中心 (360, 350)
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONTS = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/NotoSansCJKjp-Bold.otf",
]


def font(size):
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    raise SystemExit("日本語フォントが見つかりません")


def draw(scale):
    W, H = 720 * scale, 520 * scale
    s = lambda v: int(v * scale)
    img = Image.new("RGB", (W, H), "#f4f6fa")
    d = ImageDraw.Draw(img)

    def center(y, text, size, fill):
        d.text((W // 2, s(y)), text, font=font(s(size)), fill=fill, anchor="mm")

    def text_at(x, y, text, size, fill):
        d.text((s(x), s(y)), text, font=font(s(size)), fill=fill, anchor="mm")

    center(34, "宅訳 インストール", 26, "#1d2330")

    # ① バナー
    d.rounded_rectangle([s(60), s(58), s(660), s(108)], radius=s(12),
                        fill="#fff4d6", outline="#e0b84c", width=s(2))
    center(83, "①「宅訳」を「Applications」へドラッグしてください", 20, "#7a5200")

    # ドラッグ方向の矢印
    y = s(215)
    d.line([(s(292), y), (s(402), y)], fill="#1f5fbf", width=s(7))
    d.polygon([(s(402), y - s(17)), (s(436), y), (s(402), y + s(17))], fill="#1f5fbf")
    text_at(190, 300, "まず、こちらを", 17, "#1f5fbf")
    text_at(530, 300, "こちらへ", 17, "#1f5fbf")

    # ②③ 次の手順
    d.rounded_rectangle([s(60), s(415), s(660), s(512)], radius=s(12),
                        fill="#ffffff", outline="#d5dae3", width=s(2))
    center(435, "② Applications の「宅訳」を開いてください", 16, "#1d2330")
    center(460, "③ 初回だけ「セットアップを開始」を押してください（約6GB）", 15, "#1d2330")

    center(488, "「検証できません」と出たら、説明書の手順で「このまま開く」を押してください", 13, "#a33b2e")
    return img


if __name__ == "__main__":
    draw(1).save(HERE / "dmg-background.png")
    draw(2).save(HERE / "dmg-background@2x.png")
    print("背景を作りました: dmg-background.png / dmg-background@2x.png")
