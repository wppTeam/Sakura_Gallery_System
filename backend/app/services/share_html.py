"""同源脚本只在分享短链中跳转，旧爬虫入口不重复跳转。"""
from html import escape

from app.services.share_context import ShareContext


def share_html(ctx: ShareContext, *, redirect: bool) -> str:
    title = escape(ctx.title)
    desc = escape(ctx.description[:300])
    if ctx.cover and ctx.cover.photo.is_aigc:
        desc = "AI 生成 · " + desc
    url = escape(ctx.base + ctx.path)
    image = escape(ctx.image)
    entry = ""
    if redirect:
        entry = (f'<meta name="sakura-redirect" content="{escape(ctx.path)}">\n'
                 '<script defer src="/share-entry.js"></script>')
    return f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · 视觉百花</title>
<link rel="canonical" href="{url}">
<meta name="description" content="{desc}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="视觉百花 Sakura Gallery">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{title}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{image}">
{entry}
</head><body><a href="{url}">{title}</a></body></html>"""
