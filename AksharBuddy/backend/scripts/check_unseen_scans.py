"""Exercise real local Flask OCR with reproducible randomized, labelled scans."""
import argparse
import os
import random
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def scans(seed, font_path):
    rng = random.Random(seed)
    font = ImageFont.truetype(font_path, rng.randint(28, 34))
    nouns = rng.sample("Pepper Almond Apple Basil Sesame Ginger Coconut Mango Olive Cherry".split(), 8)
    dishes = rng.sample("Pie Soup Rice Cake Bowl Toast Salad Tea Bread Tart".split(), 8)
    pairs = [(a+" "+b, "$%d.%02d" % (rng.randint(2, 29), rng.randint(10, 99)))
             for a, b in zip(nouns, dishes)]
    start = rng.randint(353,410)
    step = rng.randint(8,13)
    price_x = rng.randint(750,800)
    for style in ("dots", "rules", "plain"):
        page = Image.new("RGB", (970, 820), "white")
        pen = ImageDraw.Draw(page)
        for i, (name, price) in enumerate(pairs):
            y = 38 + i * 96
            pen.text((50, y), name, font=font, fill="black")
            pen.text((price_x, y), price, font=font, fill="black")
            if style == "dots":
                for x in range(start, price_x-25, step):
                    pen.ellipse((x,y+28,x+3,y+31),fill="black")
            if style == "rules":
                pen.line((start,y+26,price_x-20,y+26), fill="#555555", width=2)
        yield style, page, pairs

    page = Image.new("RGB", (980, 670), "white")
    pen = ImageDraw.Draw(page)
    rows = [["Route", "Bay", "Seats"]]+[[n, str(rng.randint(11,88)), str(rng.randint(12,79))] for n in nouns]
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            x, y = 40+j*300, 20+i*70
            pen.rectangle((x,y,x+300,y+70),outline="black",width=2)
            pen.text((x+22,y+13),cell,font=font,fill="black")
    yield "grid", page.rotate(1, resample=Image.Resampling.BICUBIC,fillcolor="white"), rows

    page = Image.new("RGB",(1200,850),"white")
    pen = ImageDraw.Draw(page)
    labels = []
    stagger = rng.randint(7,32)
    for j in range(2):
        for i, name in enumerate(nouns):
            s = name + (" trees grow near us." if not j else " fruit tastes good.")
            labels.append(s)
            pen.text((35+590*j,50+90*i+stagger*j),s,font=font,fill="black")
    yield "columns",page,labels


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed",type=int,required=True)
    parser.add_argument("--font",required=True)
    parser.add_argument("--compressed", action="store_true",
                        help="Downsample, vary margins and JPEG-compress before upload.")
    args = parser.parse_args()
    os.environ.update(OCR_PROVIDER="local", AKSHARBUDDY_OCR_PIPELINE="layout_v1")
    from app import app
    from scripts.verify_live_reader import extract
    client = app.test_client()
    rng = random.Random(args.seed)
    failures = 0
    with tempfile.TemporaryDirectory() as root:
        for kind, image, truth in scans(args.seed,args.font):
            path = Path(root)/"scan.png"
            if args.compressed:
                scale = rng.uniform(.60, .85)
                path = path.with_suffix(".jpg")
                padded = Image.new("RGB", (image.width+100, image.height+100), "white")
                padded.paste(image, (rng.randrange(100), rng.randrange(100)))
                padded.resize(tuple(round(x*scale) for x in padded.size),
                              Image.Resampling.LANCZOS).save(path, quality=rng.randint(55,85))
            else:
                image.save(path)
            result = extract(client,path,"en")
            blocks = (result.get("structuredContent") or {}).get("blocks",[])
            if kind == "grid":
                actual = [r for b in blocks if b["type"]=="table" for r in [b["headers"],*b["rows"]]]
                truth = [v for row in truth for v in row]
                actual = [v for row in actual for v in row]
            elif kind == "columns":
                actual = [v for b in blocks for col in b.get("columns",[]) for v in col]
            else:
                actual = [(v["name"],v["price"]) for b in blocks for v in b.get("items",[])]
            print(kind, sum(a==b for a,b in zip(actual,truth)), "/",len(truth),
                  "returned",len(actual),flush=True)
            if truth != actual:
                failures += 1
                print(result["originalText"][:460],flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
