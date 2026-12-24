"""Generate paired synthetic OCR fixtures outside the checkout. No model calls."""
import argparse
import json
import random
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features


def render(out, seed, latin, indic):
    if not features.check("raqm"):
        raise RuntimeError("Install Pillow with RAQM for Devanagari shaping")
    rng = random.Random(seed)
    manifest = []

    def page(width, height, lang="en", color="#fffdfa"):
        nonlocal img, draw, lines, language
        img = Image.new("RGB", (width, height), color)
        draw = ImageDraw.Draw(img)
        lines, language = [], lang

    def put(text, x, y, width, size=36, center=False):
        font_path = latin if language == "en" else indic
        while size >= 16:
            font = ImageFont.truetype(str(font_path), size)
            if font.getlength(text) <= width:
                break
            size -= 1
        else:
            raise ValueError("Line too wide")
        pos = (x+width//2 if center else x, y)
        anchor = "mt" if center else "lt"
        l, t, r, b = draw.textbbox(pos, text, font=font, anchor=anchor)
        if min(l, t) < 0 or r > img.width or b > img.height:
            raise ValueError("Text outside page")
        draw.text(pos, text, fill="#142035", font=font, anchor=anchor)
        lines.append(text)

    def save(kind, idx, **extra):
        key = f"{kind}-{idx}"
        for variant in ("clean", "camera"):
            path = out / variant / (key + (".png" if variant == "clean" else ".jpg"))
            if variant == "clean":
                img.save(path)
            else:
                camera(img, rng).save(path, quality=rng.randint(56, 85))
            manifest.append(dict(file=path.relative_to(out).as_posix(), category=kind,
                                 source_id=key, variant=variant, synthetic=True,
                                 language=language, text="\n".join(lines), **extra))

    img = draw = lines = language = None
    out.mkdir(parents=True, exist_ok=False)
    for folder in ("clean", "camera"):
        (out / folder).mkdir()
    for n in (2, 3, 4, 5, 8, 12, 20):
        page(1260, 170+62*(n+1))
        put("Semester examination timetable", 30, 32, 1200, 42, True)
        rows = [["Date", "Start", "Subject", "Room"]]
        for i in range(n):
            rows.append([f"{i+1} March", rng.choice(["09:30", "11:15", "14:00"]),
                         rng.choice(["Data Structures", "Applied Physics", "Economics",
                                     "Digital Logic", "Statistics", "English", "Robotics"]),
                         "" if i == 6 else f"B-{rng.randint(101,499)}"])
        cells = []
        for i, row in enumerate(rows):
            x, y = 30, 110+i*62
            for j, (value, width) in enumerate(zip(row, (270, 200, 520, 210))):
                if n != 4:
                    draw.rectangle((x,y,x+width,y+62), outline="#365669", width=2)
                if value:
                    put(value, x+14, y+15, width-28, 32)
                cells.append([1, 0, i, j, value])
                x += width
        lines = [" | ".join(row) for row in rows]
        lines.insert(0, "Semester examination timetable")
        save("timetable", n, cells=cells, data_rows=n, ruled=n != 4)

    for i, name in enumerate(["Maya R. Joshi", "Arun Shah", "Sana D'Souza",
                              "Riya Patil-Khan", "Kiran D. Rao", "Aarav S. Menon"]):
        page(1350, 850, color="#fffaea")
        for inset in (24, 40):
            draw.rectangle((inset,inset,1350-inset,850-inset), outline="#a27d37", width=4)
        code = f"ID {seed % 10000:04d}-{i+1:03d}"
        for j, line in enumerate(["Certificate of Participation", "Presented to", name,
                                  "For completing the student workshop in",
                                  rng.choice(["Creative Writing", "Data Science", "Robotics"]),
                                  f"{i+12} April 2026", code]):
            put(line, 80, 96+93*j, 1190, 66 if j == 2 else 42, i % 2 == 0 or j == 2)
        save("certificate", i, fields={"recipient":name, "identifier":code})

    articles = {
        "en": ["A library opens", "Students gathered", "at the new library.",
               "The reading room", "has books for all.", "Volunteers will", "help new readers.",
               "Families visited", "the science hall.", "A book club", "starts on Sunday.",
               "The next event", "is a poetry class."],
        "hi": ["नई पुस्तकालय सेवा", "शहर में आज", "नई सेवा शुरू हुई।", "बच्चों ने किताबें",
               "पढ़ीं और गीत गाए।", "कई शिक्षक भी", "वहाँ उपस्थित थे।", "पाठकों को अब",
               "अधिक समय मिलेगा।", "अगले सप्ताह", "कविता पाठ होगा।", "सभी परिवार", "आ सकते हैं।"],
        "mr": ["वाचनालयाचे उद्घाटन", "आज गावात नवीन", "वाचनालय सुरू झाले.", "मुलांनी पुस्तके",
               "वाचली आणि गाणी", "म्हटली. शिक्षकही", "उपस्थित होते.", "आता दर रविवारी",
               "कथा वाचन होईल.", "पुढील आठवड्यात", "कविता स्पर्धा आहे.", "सर्वांना प्रवेश", "मोफत आहे."],
    }
    for lang, (title, *body) in articles.items():
        for cols in (1, 2, 3, 4):
            page(440*cols+60, 210+72*(12//cols), lang)
            put(title, 20, 32, img.width-40, 46, True)
            draw.line((22,105,img.width-22,105), fill="#617070", width=2)
            for j, line in enumerate(body):
                col, row = divmod(j, 12//cols)
                put(line, 38+440*col, 143+row*72+col*8, 386, 36)
            save("newspaper", f"{lang}-{cols}", columns=cols)

    for i, product in enumerate(["Oat Flakes", "Green Tea", "Cocoa Mix", "Soap",
                                 "Rice Flour", "Pencil Set"]):
        page(880, 820, color=["#f6eacf", "#d4efe8", "#f0e3ef"][i%3])
        fields = dict(batch=f"Lot {rng.randint(10000,99999)}", amount=f"{25*(i+1)} g",
                      price=f"MRP Rs. {rng.randint(20,300)}.50", date=f"Packed 0{i+1}/2026")
        for j, line in enumerate([product, *fields.values(), "Store in a dry place"]):
            put(line, 80, 65+j*98, 710, 64 if not j else 36)
        for x in range(90, 516, 7):
            draw.line((x,680,x,770),fill="black",width=rng.randint(1,5))
        save("packaging", i, fields=fields)

    for i in range(4):
        page(800, 980, color="#f2f7fb")
        for x in (35, 725):
            for y in range(30,920,45):
                draw.ellipse((x,y,x+39,y+39),outline="#748b9c",width=4)
        for j, line in enumerate([f"{11+i} June 2026", "LUNCH MENU", "DRINKS",
                                  rng.choice(["Mint Lime", "Mango Lassi"]), "MAIN COURSE",
                                  rng.choice(["Rice Bowl", "Veg Pulao"]), "Dal Fry",
                                  "DESSERT", rng.choice(["Fruit Custard", "Apple Tart"])]):
            put(line, 100, 70+95*j, 600, 44 if line.isupper() else 34, True)
        save("buffet", i)

    for i in range(4):
        page(760, 850)
        put("SHOP RECEIPT", 40, 55, 680, 46, True)
        total = 0
        for j, item in enumerate(rng.sample(["Bread", "Tea", "Rice", "Soap", "Milk"], 4)):
            cost = rng.randint(15,180)
            total += cost
            put(f"{item}     Rs. {cost}.00", 65, 182+j*95, 630)
        put(f"Total Rs. {total}.00",65,620,630,42)
        save("receipt", i, fields={"total":f"{total}.00"})
    (out/"manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")


def camera(img, rng):
    w, h = img.size
    src = np.float32([[0,0],[w,0],[w,h],[0,h]])
    dst = np.float32([[.06*w,.03*h],[.97*w,.06*h],[.94*w,.96*h],[.02*w,.93*h]])
    view = cv2.warpPerspective(np.asarray(img), cv2.getPerspectiveTransform(src,dst),
                               (w,h), borderValue=(98,90,82))
    shade = np.linspace(rng.uniform(.53,.80), 1, w, dtype=np.float32)
    view = cv2.GaussianBlur((view*shade[None,:,None]).astype(np.uint8), (5,5), .85)
    factor = rng.uniform(.65,.90)
    return Image.fromarray(cv2.resize(view,None,fx=factor,fy=factor,interpolation=cv2.INTER_AREA))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, default=58123)
    parser.add_argument("--latin", required=True)
    parser.add_argument("--indic", required=True)
    render(**vars(parser.parse_args()))
