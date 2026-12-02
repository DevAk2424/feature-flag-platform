#!/usr/bin/env python3
"""Assemble docs/demo.gif from the captured frames (docs/demo/frames/*.png).

Adds a caption bar to each frame, resizes to a readable width, and writes
an animated GIF. Standard library + Pillow only.

Captions describe what the frame shows — they are written by hand for
this demo's four moments, not generated from the screenshots.
"""
from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FRAMES_DIR = os.path.join(HERE, "frames")
OUT = os.path.join(os.path.dirname(HERE), "demo.gif")

CAPTIONS = {
    "01-dashboard.png": "Live dashboard — flags stream in from the gateway over SSE",
    "02-rollout-50.png": "Rollout changed to 50% via the API — the dashboard updates live, no refresh",
    "03-proposal.png": "AI risk agent proposes CONTINUE_ROLLOUT (85%) — approval required",
    "04-approved-75.png": "Approved — command flows to the control plane, rollout moves to 75%",
}
DURATIONS_MS = {"01-dashboard.png": 3000, "02-rollout-50.png": 3000,
                "03-proposal.png": 3000, "04-approved-75.png": 4500}
WIDTH = 960
BAR_H = 46


def font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def main():
    names = sorted(f for f in os.listdir(FRAMES_DIR) if f.endswith(".png"))
    if not names:
        raise SystemExit(f"no frames in {FRAMES_DIR} — run capture.js first")
    title_font = font(20)
    frames = []
    for name in names:
        img = Image.open(os.path.join(FRAMES_DIR, name)).convert("RGB")
        w, h = img.size
        img = img.resize((WIDTH, int(h * WIDTH / w)), Image.LANCZOS)
        canvas = Image.new("RGB", (WIDTH, img.height + BAR_H), (17, 24, 39))
        canvas.paste(img, (0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.text((14, img.height + 12), CAPTIONS.get(name, name),
                  fill=(255, 255, 255), font=title_font)
        frames.append((name, canvas))
    durations = [DURATIONS_MS.get(n, 3000) for n, _ in frames]
    frames[0][1].save(
        OUT, save_all=True,
        append_images=[im for _, im in frames[1:]],
        duration=durations, loop=0, optimize=True,
    )
    print(f"wrote {OUT} ({len(frames)} frames, "
          f"{os.path.getsize(OUT) / 1024:.0f} KiB)")


if __name__ == "__main__":
    main()
