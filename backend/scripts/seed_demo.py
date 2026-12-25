"""Local demo only. Preview with --dry-run (default), populate an empty DB with --apply."""

from __future__ import annotations

import argparse
import asyncio
import math
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw, ImageOps
from sqlalchemy import select

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal, engine, init_db, settings
from app.models import (
    Collection,
    CollectionPhoto,
    Photo,
    PhotoClassification,
    TaxonomyFacet,
    TaxonomyNode,
    User,
)
from app.services.campus_config import get_landmark
from app.services.curation import sync_photo_curation
from app.services.image_processing import process_uploaded_image
from app.services.storage import get_storage
from app.services.taxonomy import ensure_default_taxonomy


# Fixed IDs keep both database rows and media filenames stable after interrupted runs.
def demo_id(key: str) -> str:
    return str(uuid5(NAMESPACE_URL, "urn:sakura-gallery:demo:" + key))


VIEWS = [
    "化彩三台",
    "馆声凫影",
    "镜湖书柳",
    "小荷听书",
    "花海晴光",
    "平湖跃金",
    "花海聆淙",
    "烟雨玉屏",
]
# 旧版 landscape 分类和创作台地标是两套目录。按作品匹配地标，保留原有八景筛选。
LANDMARK_KEYS = [
    "sakura_avenue", "mirror_lake", "playground_sunset", "yuping_mountain",
    "changping_library", "mirror_lake", "bell_tower", "yuping_mountain",
    "dorm_blossom", "mirror_lake", "sakura_avenue", "chaoyang_main",
]
SEASONS = ("Spring", "Summer", "Autumn", "Winter")
# Title, season index, view index, hour, aspect, sky gradient and three paper-cut layers.
SCENES = [
    ("樱吹雪", 0, 4, 7, (1600, 2400), "e6679a ffdfc6 ed93a0 ae506e 542e55"),
    ("柳岸新绿", 1, 2, 12, (2400, 1440), "3cb795 f5f4ac 67b789 217465 113c45"),
    ("金波入暮", 2, 5, 17, (2400, 1800), "ea8052 ffe695 d78d44 98452f 45243b"),
    ("雪夜无声", 3, 7, 21, (1920, 2400), "14244f 85c5ed 486ca6 233670 111631"),
    ("书窗月影", 0, 1, 20, (2400, 1600), "492857 f18ba7 b45385 723767 321a3b"),
    ("晴荷", 1, 3, 7, (2400, 2400), "0d969d f2ffd6 54b496 286772 163549"),
    ("三台斜照", 2, 0, 12, (1440, 2400), "d49735 fff2c3 e09b4e 984736 452432"),
    ("远山如墨", 3, 7, 17, (2400, 1350), "818388 fffff7 b5b7ba 666970 29292d"),
    ("花间清溪", 0, 6, 12, (2400, 1800), "f97a85 fff0ca f8978a c1556a 5a3353"),
    ("镜湖星河", 1, 2, 21, (1600, 2400), "15194c 58b5cc 355da3 252c74 121837"),
    ("秋日来信", 2, 4, 17, (2400, 1600), "c85048 ffde89 d47f44 913437 49223a"),
    ("初雪天光", 3, 1, 6, (1800, 2400), "638dbb fff6ed 9aaed5 47639c 1a2b53"),
]


def illustrate(index: int, path: Path) -> None:
    """Draw a deterministic landscape using only Pillow primitives and a local RNG."""
    _, season, view, hour, (w, h), swatches = SCENES[index]
    sky, glow, far, near, ink = ["#" + c for c in swatches.split()]
    rng = random.Random(index)
    gradient = Image.linear_gradient("L").resize((w, h))
    art = ImageOps.colorize(gradient, black=sky, white=glow, whitepoint=180)
    draw = ImageDraw.Draw(art, "RGBA")

    # ImageDraw.circle is unavailable on Pillow 10.2.
    def circle(center, radius, fill):
        x, y = center
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill)

    unit = min(w, h)
    sun_x = w * (0.32 if index % 2 else 0.67)
    sun_y = h * (0.23 + (hour % 5) * 0.045)
    r = unit * (0.1 + index % 3 * 0.04)
    for factor, color in [(1.46, "#fffde51a"), (1.2, "#fffde533"), (1, "#fffde5")]:
        circle((sun_x, sun_y), factor * r, fill=color)
    if hour >= 19:
        for _ in range(150):
            circle(
                (rng.randrange(w), rng.uniform(0, h * 0.5)),
                rng.uniform(1, 4),
                "#fffde5bb",
            )

    # Each ridge has a different frequency, phase and slope. The lowermost one frames the lake.
    for depth, shade in enumerate([far, near, ink]):
        phase = rng.uniform(0, math.tau)
        ridge = []
        for x in range(0, w + 8, 8):
            t = x / w
            y = (
                0.52
                + 0.075 * depth
                + 0.09 * math.sin(6 * t + phase)
                + 0.022 * math.cos(19 * t + phase)
            )
            ridge.append((x, y * h))
        draw.polygon([(0, h), *ridge, (w, h)], shade)
    horizon = int(h * 0.73)
    if view in (0, 1, 5):
        # Stepped reading rooms with thin overhanging roofs and lit windows.
        for k in range(3):
            x = int(w * (0.18 + k * 0.21))
            roof = int(h * (0.55 - 0.045 * k))
            draw.rectangle((x, roof, x + w * 0.22, horizon), ink)
            draw.line((x - 22, roof, x + w * 0.22 + 22, roof), glow, 7)
            for j in range(7):
                left = x + w * (0.012 + j * 0.029)
                draw.rectangle(
                    (left, roof + 20, left + w * 0.015, roof + 54), "#fffde5bc"
                )
    reflection = ImageOps.flip(art.crop((0, 2 * horizon - h, w, horizon)))
    art.paste(reflection, (0, horizon))
    draw.rectangle((0, horizon, w, h), glow + "55")
    for _ in range(320):
        y = rng.randrange(horizon, h)
        x = rng.gauss(sun_x, r * 0.7) if rng.random() < 0.45 else rng.randrange(w)
        draw.line(
            (x, y, x + rng.randrange(15, 140), y), "#fffada70", rng.randrange(1, 6)
        )

    # A curved foreground branch, with blossoms, leaves or snow according to season.
    for j in range(100):
        t = j / 100
        x = (0.55 * w * t) if index % 2 == 0 else w * (1 - 0.55 * t)
        y = h * (0.32 * (1 - t) ** 2 + 0.035)
        circle((x, y), unit * (0.021 - 0.018 * t), ink)
        if season == 3 and j % 12 == 0:
            sign = 1 if index % 2 == 0 else -1
            tip = (x + sign * rng.randrange(60, 150), y + rng.randrange(38, 108))
            draw.line([(x, y), tip], ink, 6)
            circle(tip, 7, "#fffafa")
        if j % 3 or season == 3:
            continue
        for _ in range(3):
            cx, cy = x + rng.uniform(-90, 90), y + rng.uniform(-75, 75)
            size = rng.uniform(12, 39)
            if season == 0:
                for petal in range(5):
                    angle = math.tau * petal / 5 + t
                    circle(
                        (cx + size * math.cos(angle), cy + size * math.sin(angle)),
                        size * 0.77,
                        rng.choice(["#ffe6ed", "#fff6ee", "#ffb3c9"]),
                    )
                circle((cx, cy), size * 0.34, "#e45c82")
            else:
                color = rng.choice(
                    ["#88cb82", "#347865"] if season == 1 else ["#ffc451", "#d44f28"]
                )
                draw.polygon(
                    [
                        (cx, cy),
                        (cx + size, cy + size),
                        (cx, cy + size * 3),
                        (cx - size, cy + size),
                    ],
                    color,
                )
    for _ in range(160 if season == 3 else 40):
        x, y = rng.randrange(w), rng.randrange(h)
        size = rng.uniform(2, 11)
        draw.ellipse(
            (x, y, x + size * (2 if season == 3 else 3), y + 2 * size), "#fffde5bb"
        )
    art.save(path, quality=94)


def make_photo(index: int, author: User, now: datetime) -> Photo:
    title, season, view, hour, *_ = SCENES[index]
    landmark = get_landmark(LANDMARK_KEYS[index]) or {}
    pid = demo_id(title)
    with TemporaryDirectory() as stage:
        original = Path(stage) / "scene.jpg"
        illustrate(index, original)
        result = process_uploaded_image(
            str(original),
            pid,
            output_dir=stage,
            variants_dir=str(Path(stage) / "variants"),
            strict=True,
        )
        if len(result["palette_colors"]) != 5 or not result["spectrum"]:
            raise ValueError(f"{title} 缺少完整色板或光谱")
        media = get_storage().persist_photo_files(
            pid,
            str(original),
            result["thumb_path"],
            result["compressed_path"],
            result["variants"],
        )
    exif = result["exif_data"]
    exif["_variants"] = {
        size: {"width": v["width"], "height": v["height"]}
        for size, v in media.variants.items()
    }
    return Photo(
        id=pid,
        uploader_id=author.id,
        author=author.display_name,
        filename=f"scene-{index + 1:02}.jpg",
        title=f"{VIEWS[view]} · {title}",
        description=f"{landmark.get('name') or '校园四季系列'} · Pillow 程序绘制的演示插画，非实景摄影。",
        status="approved",
        processing_status="completed",
        privacy_level="normal",
        license="CC-BY-4.0",
        season=SEASONS[season],
        campus=landmark.get("campus") or "昌平校区",
        category="Landscape",
        captured_at=datetime(2025, 3 + season * 3, index + 1, hour),
        published_at=now - timedelta(minutes=index),
        width=result["width"],
        height=result["height"],
        mime_type=result["mime_type"],
        original_path=media.original_path,
        thumb_path=media.thumb_path,
        compressed_path=media.compressed_path,
        file_size=media.file_size,
        exif_data=exif,
        palette_colors=result["palette_colors"],
    )


async def seed() -> None:
    if settings.STORAGE_BACKEND != "local":
        raise SystemExit("演示数据仅支持 STORAGE_BACKEND=local")
    if engine.dialect.name == "sqlite":
        await init_db()
    async with AsyncSessionLocal.begin() as db:
        uid = demo_id("demo_campus")
        author = await db.get(User, uid)
        if author is None:
            if await db.scalar(select(User.id).limit(1)) or await db.scalar(
                select(Collection.id).limit(1)
            ):
                raise SystemExit("请使用独立的空演示库，避免修改已有账号、专题或分类。")
            author = User(
                id=uid,
                username="demo_campus",
                student_id="demo_campus",
                display_name="花信绘社",
                bio="用代码画一年的校园。",
            )
            db.add(author)
            await db.flush()
            await ensure_default_taxonomy(db)
        rows = await db.execute(
            select(TaxonomyFacet.key, TaxonomyNode).join(TaxonomyNode)
        )
        nodes = {(key, node.name): node for key, node in rows}
        now = datetime.now(UTC).replace(tzinfo=None)
        photos = []
        picks = {}
        added = 0
        for index, (title, season, view, *_) in enumerate(SCENES):
            photo = await db.get(Photo, demo_id(title))
            if photo is None:
                photo = make_photo(index, author, now)
                db.add(photo)
                await db.flush()
                for key, name in [
                    ("landscape", VIEWS[view] + "（北化八景）"),
                    ("season", "春夏秋冬"[season] + "季"),
                    ("campus", photo.campus),
                ]:
                    node = nodes[key, name]
                    db.add(
                        PhotoClassification(
                            photo_id=photo.id, facet_id=node.facet_id, node_id=node.id
                        )
                    )
                added += 1
            await sync_photo_curation(db, photo)
            photos.append(photo)
            picks.setdefault(view, photo)

        for slug, title, members in [
            ("campus-picks", "花信绘社 · 八景拾色", list(picks.values())),
            ("campus-real", "纸上校园 · 四季十二幅", photos),
            ("demo-light", "征集 · 湖上的光", photos[::3]),
        ]:
            if await db.get(Collection, demo_id(slug)):
                continue
            collection = Collection(
                id=demo_id(slug),
                slug=slug,
                title=title,
                cover_photo_id=members[0].id,
                kind="editorial",
                description="校园主题程序插画演示。",
            )
            if slug == "demo-light":
                collection.kind = "challenge"
                collection.challenge_starts_at = now - timedelta(days=1)
                collection.challenge_ends_at = now + timedelta(days=90)
                collection.challenge_rules = (
                    "用原创作品记录校园水面的光影，注明作者与许可。"
                )
            db.add(collection)
            await db.flush()
            for pos, photo in enumerate(members):
                db.add(
                    CollectionPhoto(
                        collection_id=collection.id, photo_id=photo.id, position=pos
                    )
                )
    print(
        f"apply: demo_campus · 新增 {added} 幅，共 {len(photos)} 幅，2 个演示专题，1 个征集"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="仅列出计划，不连接数据库或生成图片"
    )
    mode.add_argument(
        "--apply", action="store_true", help="仅用于本地演示库，写入作品与策展数据"
    )
    if parser.parse_args().apply:
        asyncio.run(seed())
    else:
        print(
            f"dry-run: demo_campus · {len(SCENES)} 幅 CC-BY-4.0 插画，2 个专题，1 个征集，自动归档光谱与时段"
        )
        for title, _, view, *_ in SCENES:
            print(VIEWS[view], title)
