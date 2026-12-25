"""仅在线程池中读取存储、合成与原子缓存公开分享卡。"""
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.core.config import get_settings
from app.models.photo import Photo
from app.services import aigc_labeling
from app.services.share_context import ShareContext, palette
from app.services.storage import get_storage

try:
    import segno
except ImportError:
    segno = None

INK = "#4a2b35"
PINK = "#bc365d"


def _font(size):
    for path in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _fit(text, font, width):
    text = " ".join(text.split())[:100]
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _artwork(p):
    storage = get_storage()
    for path in (p.compressed_path, p.thumb_path, p.original_path):
        if not path:
            continue
        try:
            with storage.local_copy(path) as local, Image.open(local) as source:
                source.draft("RGB", (680, 550))
                source.thumbnail((680, 680), Image.Resampling.LANCZOS)
                return ImageOps.contain(ImageOps.exif_transpose(source), (680, 550)).convert("RGBA")
        except Exception:
            continue
    raise FileNotFoundError("分享图源不可用")


def _compose(ctx: ShareContext) -> bytes:
    cover = ctx.cover
    p = cover.photo
    canvas = Image.new("RGB", (1200, 630), "#fff6f9")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((24, 24, 734, 606), 24, fill="white")
    art = _artwork(p)
    canvas.paste(art, (379 - art.width // 2, 315 - art.height // 2), art)
    draw.text((770, 54), "SAKURA   /   GALLERY", PINK, font=_font(23))
    draw.line((770, 108, 1154, 108), fill="#e9bbc9", width=2)
    title_font = _font(40)
    title = " ".join(ctx.title.split())
    split = 0
    while split < len(title) and title_font.getlength(title[:split + 1]) <= 380:
        split += 1
    draw.text((770, 139), title[:split], INK, font=title_font)
    draw.text((770, 195), _fit(title[split:], title_font, 380), INK, font=title_font)
    byline = _font(23)
    draw.text((770, 282), _fit("© " + cover.author, byline, 380), INK, font=byline)
    for i, color in enumerate(palette(p)):
        x = 770 + 77 * i
        draw.rounded_rectangle((x, 360, x + 70, 390), 6, fill=color)
    draw.text((770, 451), cover.license.short_name, INK, font=_font(21))
    draw.text((770, 524), "视觉百花", PINK, font=_font(30))
    if segno:
        qr = segno.make_qr(f"{ctx.base}/s/{ctx.kind}/{ctx.key}?from=qr")
        scale = max(1, 155 // qr.symbol_size(scale=1)[0])
        output = BytesIO()
        qr.save(output, kind="png", scale=scale, dark=INK)
        with Image.open(output) as code:
            canvas.paste(code.convert("RGB"), (1154 - code.width, 580 - code.height))
    if p.is_aigc:
        draw.rounded_rectangle((1015, 45, 1154, 90), 14, fill=PINK)
        draw.text((1084, 67), "AI 生成", "white", font=_font(23), anchor="mm")

    output = BytesIO()
    canvas.save(output, format="JPEG", quality=91, subsampling=0)
    data = output.getvalue()
    if p.is_aigc:
        # 仅提供已公开的作品编号和署名，避免把生成参数或源作品写入 XMP。
        packet = aigc_labeling.build_xmp_packet(Photo(id=p.id), creator=cover.author)
        data = aigc_labeling.embed_aigc_label(data, "image/jpeg", packet.encode("utf-8"))
        if not data:
            raise ValueError("无法写入 AI 标识")
    return data


def render_card(ctx: ShareContext) -> bytes:
    directory = Path(get_settings().UPLOAD_DIR) / "share_cards"
    target = directory / f"{ctx.kind}_{ctx.key}_{ctx.rev}.jpg"
    if target.is_file():
        return target.read_bytes()
    data = _compose(ctx)
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    return data
