"""Generate a crisp Soft-UI Neumorphic icon for VideDown (ICO + PNG)."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


def make_icon(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Render at 512x512 then downsample for silky anti-aliasing
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # Outer soft shadow
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([54, 62, 466, 474], radius=116, fill=(145, 150, 162, 115))
    shadow = shadow.filter(ImageFilter.GaussianBlur(24))
    img.alpha_composite(shadow)

    # Top-left soft highlight
    hi = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hi)
    hd.rounded_rectangle([38, 38, 450, 450], radius=116, fill=(255, 255, 255, 195))
    hi = hi.filter(ImageFilter.GaussianBlur(18))
    img.alpha_composite(hi)

    # Main raised squircle body (#ECEEF2)
    body = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    bd.rounded_rectangle([46, 46, 466, 466], radius=112, fill=(236, 238, 242, 255),
                         outline=(252, 253, 255, 230), width=4)
    img.alpha_composite(body)

    # Recessed circular dial well inside (echoing Image 2's recessed clock dial!)
    well_shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    wsd = ImageDraw.Draw(well_shadow)
    wsd.ellipse([108, 108, 404, 404], fill=(224, 226, 232, 255))
    img.alpha_composite(well_shadow)

    # Subtle inner top-left dark bevel and bottom-right light rim on the dial
    rim = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.arc([108, 108, 404, 404], start=135, end=315, fill=(182, 187, 198, 180), width=10)
    rd.arc([108, 108, 404, 404], start=315, end=135, fill=(255, 255, 255, 225), width=10)
    rim = rim.filter(ImageFilter.GaussianBlur(6))
    img.alpha_composite(rim)

    # Minimalist obsidian downward arrow + tray (clean uniform stroke weight)
    d = ImageDraw.Draw(img)
    ink = (28, 30, 35, 255)
    sw = 26
    r = sw // 2
    # Vertical stem
    d.line([(256, 174), (256, 304)], fill=ink, width=sw)
    d.ellipse([256 - r, 174 - r, 256 + r, 174 + r], fill=ink)
    # Chevron arms
    d.line([(194, 246), (256, 308)], fill=ink, width=sw)
    d.line([(318, 246), (256, 308)], fill=ink, width=sw)
    for cx, cy in [(194, 246), (318, 246), (256, 308)]:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ink)
    # Crisp bottom dock bar
    d.rounded_rectangle([192, 344, 320, 366], radius=11, fill=ink)

    png_path = out_dir / "app_icon.png"
    ico_path = out_dir / "app_icon.ico"
    img.resize((256, 256), Image.Resampling.LANCZOS).save(png_path, format="PNG")
    img.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("Generated:", png_path, ico_path)


if __name__ == "__main__":
    make_icon(Path(__file__).resolve().parent / "assets")
