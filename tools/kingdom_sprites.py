"""تجهيز صور مباني «مملكة زينا» للعبة (يشتغل مرة على جهاز المطوّر — مو جزء من البوت).

الصور الأصلية مولّدة بنفس دليل الستايل (docs/kingdom_v2/STYLE.md) وخلفيتها بيضاء:
  1) نشيل الخلفية: البكسلات القريبة من لون الزاوية والمتصلة بحافة الصورة بس (اللون الأبيض داخل المبنى يبقى)
  2) نقص على حدود المبنى، ونصغّر (العرض = عرض قاعدة المبنى بالعشب)
  3) نحفظ WebP بشفافية — كل صورة عشرات الكيلوبايتات بدل ٢ ميقا

الاستخدام:  python tools/kingdom_sprites.py <مجلد الصور الأصلية>
يحتاج: pillow numpy scipy (للأداة بس، مو للبوت)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "zina" / "kingdom" / "static" / "img"
# الاسم بالعبة ← (ملف المصدر، العرض النهائي بالبكسل)
SPRITES = {
    "castle1": ("castle1.png", 400),
    "castle2": (str(ROOT / "docs" / "kingdom_v2" / "concepts" / "castle.webp"), 400),
    "castle3": ("castle3.png", 400),
    "builder_hut": ("builder_hut.png", 220),
    "gold_mine": ("gold_mine.png", 320),
    "elixir_collector": ("elixir_collector.png", 320),
    "gold_storage": ("gold_storage.png", 320),
    "elixir_storage": ("elixir_storage.png", 320),
    "barracks": ("barracks.png", 320),
    "army_camp": ("army_camp.png", 400),
    "laboratory": ("laboratory.png", 320),
    "archer_tower": ("archer_tower.png", 320),
    "cannon": ("cannon.png", 320),
    "palms": ("palms.png", 220),
    "rock": ("rock.png", 220),
    "bush": ("bush.png", 160),
    # الجنود (المرحلة 2) — صور كاملة للبطاقات والمعسكر
    "troop_warrior": ("troop_warrior.png", 240),
    "troop_archer": ("troop_archer.png", 240),
    "troop_giant": ("troop_giant.png", 240),
    "troop_wizard": ("troop_wizard.png", 240),
    "troop_knight": ("troop_knight.png", 240),
    "troop_healer": ("troop_healer.png", 240),
    # المرحلة 3: فخ الرمال والأنقاض (المبنى المدمّر بالهجوم)
    "sand_trap": ("sand_trap.png", 110),
    "rubble": ("rubble.png", 260),
    # ورشة الحصار وآلاتها (الآلات باسم troop_ عشان تنرسم مع الجنود بالمعركة والبطاقات)
    "siege_workshop": ("siege_workshop.png", 320),
    "troop_catapult": ("siege_catapult.png", 240),
    "troop_ram": ("siege_ram.png", 240),
    "troop_siege_cannon": ("siege_cannon.png", 240),
}
TOLERANCE = 34          # المسافة اللونية عن لون الخلفية


# صور فيها ظل رمادي على الخلفية (صورة القلعة المختارة من التصورات) — نشيل الرمادي الأغمق كمان
SHADOW_MIN = {"castle2": 120}


def cut(src: Path, shadow_min: int = 200, inner_white: int = 0) -> Image.Image:
    im = Image.open(src).convert("RGBA")
    rgb = np.asarray(im)[:, :, :3].astype(np.int16)
    corners = np.array([rgb[2, 2], rgb[2, -3], rgb[-3, 2], rgb[-3, -3]])
    bg = np.median(corners, axis=0)
    near = np.abs(rgb - bg).max(axis=2) <= TOLERANCE
    # الظلال الرمادية الفاتحة على الخلفية (بعض الصور) — قليلة التشبع وفاتحة
    light = (rgb.min(axis=2) >= shadow_min) & ((rgb.max(axis=2) - rgb.min(axis=2)) <= 18)
    labels, _ = ndimage.label(near | light)
    edge = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))) - {0}
    background = np.isin(labels, list(edge))
    if inner_white:                     # (الجنود) فراغات بيضاء محبوسة داخل الرسمة — بين القوس ووتره مثلاً
        pure = (rgb.min(axis=2) >= 246) & ((rgb.max(axis=2) - rgb.min(axis=2)) <= 8)
        holes, count = ndimage.label(pure & ~background)
        if count:
            sizes = ndimage.sum(np.ones_like(holes), holes, index=np.arange(1, count + 1))
            big = np.arange(1, count + 1)[sizes >= inner_white]
            background |= np.isin(holes, big)
    alpha = np.where(background, 0, 255).astype(np.uint8)
    mask = Image.fromarray(alpha).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.8))
    im.putalpha(mask)
    box = mask.point(lambda v: 255 if v > 24 else 0).getbbox()
    return im.crop(box)


def main(raw_dir: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    only = set(sys.argv[2:])                     # (اختياري) أسماء معيّنة بس
    for name, (file, width) in SPRITES.items():
        if only and name not in only:
            continue
        src = Path(file) if Path(file).is_absolute() else Path(raw_dir) / file
        if not src.exists():
            print(f"  (ما فيه {src.name} — {name} ينرسم بالكود لين تتولّد صورته)")
            continue
        im = cut(src, SHADOW_MIN.get(name, 200), 400 if name.startswith("troop_") else 0)
        height = round(im.height * width / im.width)
        im = im.resize((width, height), Image.LANCZOS)
        dst = OUT / f"{name}.webp"
        im.save(dst, "WEBP", quality=86, method=6)
        total += dst.stat().st_size
        print(f"  {name}: {width}x{height} {dst.stat().st_size // 1024}KB")
    hero = ROOT / "docs" / "kingdom_v2" / "concepts" / "village.webp"      # خلفية شاشة الترحيب (بدون قص)
    if hero.exists():
        im = Image.open(hero).convert("RGB")
        im = im.resize((720, round(im.height * 720 / im.width)), Image.LANCZOS)
        im.save(OUT / "hero.webp", "WEBP", quality=78, method=6)
        total += (OUT / "hero.webp").stat().st_size
        print(f"  hero: {(OUT / 'hero.webp').stat().st_size // 1024}KB")
    print(f"المجموع {total // 1024}KB")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / ".cache" / "zk_sprites"))
