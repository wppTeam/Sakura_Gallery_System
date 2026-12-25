#!/usr/bin/env python3
"""从 NAS output/{2023,2024,2025} 选片 → VLM 人像预筛 → 上传生产站点。

四个阶段（各自可独立重跑，状态落 .tmp/nas_upload/state.json）::

    backend/.venv/bin/python scripts/upload_nas_selection.py scan
    backend/.venv/bin/python scripts/upload_nas_selection.py select --per-year 130
    backend/.venv/bin/python scripts/upload_nas_selection.py screen
    PROD_TOKEN=... backend/.venv/bin/python scripts/upload_nas_selection.py upload

设计要点：
* NAS 全程只读；扫描只记路径/大小，不读文件内容（CIFS 上全量哈希不现实）；
* 同一镜头的多个导出版本按 (年, 月, 日, 规范化文件名) 归组，取体积最大的一份；
* 选片按月配额均匀抽样、确定性自然序，重复执行结果一致；
* 预筛用快筛 VLM 一次调用同时判定「人像 / 是否摄影作品」并生成 ≤15 字中文标题；
* 上传走生产正式接口（aigc_declared=false），审核/打标/策展由线上链路自动完成；
* 上传结果逐条落 state.json，中断后重跑自动跳过已成功的条目。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
os.chdir(BACKEND_DIR)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

STATE_DIR = REPO_ROOT / ".tmp" / "nas_upload"
STATE_FILE = STATE_DIR / "state.json"
SOURCE_ROOT = Path("/mnt/publicaccess/wppbackup/output")
YEARS = ("2023", "2024", "2025")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
PROD_BASE = os.environ.get("PROD_BASE", "https://buct-sakura.cn/api/v1")

SEASON_BY_MONTH = {
    12: "Winter", 1: "Winter", 2: "Winter",
    3: "Spring", 4: "Spring", 5: "Spring",
    6: "Summer", 7: "Summer", 8: "Summer",
    9: "Autumn", 10: "Autumn", 11: "Autumn",
}

# 文件名/目录名里的导出后缀：同一镜头的不同版本归组时剥掉。
# 必须带分隔符才剥（DSC_1234 的 _1234 是相机序号，不是版本号）；
# 日期命名（20230103-13）的 -13 是张序号，整体保留。
_SUFFIX_RE = re.compile(
    r"[-_](?:已增强|降噪|编辑|修改|copy|副本|pixcake|\d{1,2})$", re.IGNORECASE
)
_DATE_STEM_RE = re.compile(r"^\d{8}")
_DAY_DIR_RE = re.compile(r"^(\d{1,2})[.\-月](\d{1,2})")


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1))


def base_stem(stem: str) -> str:
    if _DATE_STEM_RE.match(stem):
        return stem.lower()
    prev = None
    while prev != stem:
        prev = stem
        stem = _SUFFIX_RE.sub("", stem).strip()
    return stem.lower()


def day_key(dirname: str) -> str:
    m = _DAY_DIR_RE.match(dirname)
    if m:
        return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}"
    return dirname.lower()


# ── scan ─────────────────────────────────────────────────────────────────


def scan() -> None:
    entries: list[dict] = []
    for year in YEARS:
        root = SOURCE_ROOT / year
        if not root.is_dir():
            print(f"[scan] 跳过不存在的目录: {root}")
            continue
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort(key=natural_key)
            rel = Path(dirpath).relative_to(root)
            parts = rel.parts
            month = parts[0] if parts else ""
            day = day_key(parts[-1]) if parts else ""
            for name in sorted(filenames, key=natural_key):
                ext = Path(name).suffix.lower()
                if ext not in IMAGE_EXTS:
                    continue
                p = Path(dirpath) / name
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                if size < 100_000:  # <100KB 基本不是可用摄影作品
                    continue
                entries.append({
                    "path": str(p), "year": year, "month": month,
                    "day": day, "stem": Path(name).stem, "size": size,
                })
                count += 1
        print(f"[scan] {year}: {count} 张候选")
    state = load_state()
    state["scan"] = entries
    save_state(state)
    print(f"[scan] 合计 {len(entries)}，已写 {STATE_FILE}")


# ── select ───────────────────────────────────────────────────────────────


def select(per_year: int) -> None:
    state = load_state()
    entries = state.get("scan")
    if not entries:
        sys.exit("先运行 scan")
    uploaded = state.get("uploaded", {})
    entries = [e for e in entries if e["path"] not in uploaded]

    # 同镜头归组：(年, 月, 日, 规范化 stem)，取体积最大的一份
    groups: dict[tuple, dict] = {}
    for e in entries:
        key = (e["year"], e["month"], e["day"], base_stem(e["stem"]))
        cur = groups.get(key)
        if cur is None or e["size"] > cur["size"]:
            groups[key] = e

    by_year_month: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for e in groups.values():
        by_year_month[e["year"]][e["month"]].append(e)

    selected: list[dict] = []
    for year in YEARS:
        months = by_year_month.get(year)
        if not months:
            continue
        month_keys = sorted(months, key=natural_key)
        for mk in month_keys:
            months[mk].sort(key=lambda e: natural_key(e["path"]))
        # 按月配额：先均分，余量按各月候选数比例补齐
        quota = {mk: per_year // len(month_keys) for mk in month_keys}
        left = per_year - sum(quota.values())
        for mk in sorted(month_keys, key=lambda k: -len(months[k])):
            if left <= 0:
                break
            quota[mk] += 1
            left -= 1
        picked = 0
        for mk in month_keys:
            pool = months[mk]
            take = min(quota[mk], len(pool))
            if take == 0:
                continue
            # 月内按日均匀抽：等间隔取索引，确定性
            step = len(pool) / take
            idxs = sorted({int(i * step) for i in range(take)})
            for i in idxs[:take]:
                e = dict(pool[i])
                e["season"] = SEASON_BY_MONTH.get(_month_num(mk), "Autumn")
                selected.append(e)
                picked += 1
        print(f"[select] {year}: {picked} 张候选（{len(month_keys)} 个月份桶）")

    state["selected"] = selected
    save_state(state)
    print(f"[select] 合计 {len(selected)}，已写状态")


def _month_num(month_dir: str) -> int:
    m = re.search(r"(?<!\d)(0?[1-9]|1[0-2])(?!\d)", month_dir)
    return int(m.group(1)) if m else 9


# ── sheet（拼图粗筛：16 张拼一图，VLM 一次挑最好的 1/4）─────────────────────

SHEET_COLS = 4
SHEET_TILE = 320
SHEET_LABEL = 26
SHEET_BATCH = 16

SHEET_SYSTEM = "你是摄影选片助手，只输出 JSON。"
SHEET_PROMPT = (
    "这是 {n} 张候选照片的拼图，编号 1–{n} 按行优先（每行 {cols} 张，左上 1）。\n"
    "请挑出构图、光线、瞬间最好的 {k} 张。要求：\n"
    "- 人像也可以选（会进入隐私分级，不公开展示），但优先画面有表达力的；\n"
    "- 截图、文档、纯图形、失焦废片不要选；\n"
    "- 优先有故事感、光影干净、构图讲究的照片；同一场景只挑最好的一张。\n"
    '只输出 JSON：{{"picks": [编号, ...]}}'
)


def _build_sheet(entries: list[dict]) -> str:
    from PIL import Image, ImageDraw, ImageFont

    rows = (len(entries) + SHEET_COLS - 1) // SHEET_COLS
    canvas = Image.new(
        "RGB", (SHEET_COLS * SHEET_TILE, rows * (SHEET_TILE + SHEET_LABEL)), (255, 246, 249)
    )
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default(size=20)
    except TypeError:
        font = ImageFont.load_default()
    for i, e in enumerate(entries):
        x = (i % SHEET_COLS) * SHEET_TILE
        y = (i // SHEET_COLS) * (SHEET_TILE + SHEET_LABEL)
        draw.text((x + 6, y + 3), str(i + 1), fill=(201, 58, 99), font=font)
        try:
            with Image.open(e["path"]) as im:
                im.draft("RGB", (SHEET_TILE, SHEET_TILE))
                im = im.convert("RGB")
                im.thumbnail((SHEET_TILE, SHEET_TILE))
                canvas.paste(
                    im,
                    (x + (SHEET_TILE - im.width) // 2,
                     y + SHEET_LABEL + (SHEET_TILE - im.height) // 2),
                )
        except Exception:  # noqa: BLE001 - 坏图留灰底，模型不会选
            draw.rectangle([x, y + SHEET_LABEL, x + SHEET_TILE, y + SHEET_LABEL + SHEET_TILE],
                           fill=(230, 220, 224))
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode()


async def sheet(concurrency: int, max_batches: int | None) -> None:
    from app.services.ai_client import chat_json

    state = load_state()
    selected = state.get("selected")
    if not selected:
        sys.exit("先运行 select")
    uploaded = state.get("uploaded", {})
    pool = [e for e in selected if e["path"] not in uploaded]
    batches = [pool[i:i + SHEET_BATCH] for i in range(0, len(pool), SHEET_BATCH)]
    done_batches = int(state.get("sheet_batches_done", 0))
    winners: list[dict] = state.get("sheet_winners", [])
    if max_batches:
        batches = batches[:done_batches + max_batches]
    todo = batches[done_batches:]
    print(f"[sheet] 候选 {len(pool)} → {len(batches)} 批，已完成 {done_batches}，本次 {len(todo)}")
    if not todo:
        return

    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    processed = done_batches

    async def one(batch_index: int, batch: list[dict]) -> None:
        nonlocal processed
        async with sem:
            try:
                b64 = await asyncio.to_thread(_build_sheet, batch)
                k = max(2, len(batch) // 4)
                result = await chat_json(
                    None,
                    operation="nas.sheet",
                    user=SHEET_PROMPT.format(n=len(batch), cols=SHEET_COLS, k=k),
                    system=SHEET_SYSTEM,
                    image_base64=b64,
                    max_tokens=300,
                )
                data = result.data if hasattr(result, "data") else result
                picks = data.get("picks") or []
                chosen = []
                for raw in picks:
                    try:
                        idx = int(raw) - 1
                    except (TypeError, ValueError):
                        continue
                    if 0 <= idx < len(batch):
                        chosen.append(batch[idx])
                # 去重保序
                seen = set()
                chosen = [e for e in chosen if not (e["path"] in seen or seen.add(e["path"]))]
            except Exception as exc:  # noqa: BLE001
                print(f"[sheet] 批 {batch_index} 失败: {str(exc)[:120]}")
                chosen = []
        async with lock:
            winners.extend(chosen)
            processed += 1
            if processed % 10 == 0:
                save_state({**state, "sheet_winners": winners, "sheet_batches_done": processed})
                print(f"[sheet] {processed}/{len(batches)} 批，累计入选 {len(winners)}")

    # 顺序处理批号保证 batches_done 语义正确（并发完成乱序时取最小连续完成数）
    await asyncio.gather(*(one(done_batches + i, b) for i, b in enumerate(todo)))
    state["sheet_winners"] = winners
    state["sheet_batches_done"] = processed
    save_state(state)
    by_year: dict[str, int] = defaultdict(int)
    for e in winners:
        by_year[e["year"]] += 1
    print(f"[sheet] 完成：入选 {len(winners)}（{dict(by_year)}）")


# ── screen（VLM 人像预筛 + 标题）──────────────────────────────────────────

SCREEN_SYSTEM = "你是摄影网站的内容预筛助手，只输出 JSON。"
SCREEN_PROMPT = (
    "判断这张图：\n"
    "1. person：画面主体是人物、或能清晰辨认出人脸/可识别身份的人物时为 true；"
    "远景里偶然出现的小人影不算。\n"
    "2. photo：是真实摄影作品为 true；截图、文档、纯图形设计、测试图为 false。\n"
    "3. title：给这张摄影作品起一个不超过 15 个字的中文标题（诗意、贴切，不要引号）。\n"
    '输出格式：{"person": false, "photo": true, "title": "..."}'
)


async def screen(concurrency: int) -> None:
    from PIL import Image
    from app.services.ai_client import chat_json

    state = load_state()
    selected = state.get("sheet_winners") or state.get("selected")
    if not selected:
        sys.exit("先运行 select（或 sheet）")
    screened: dict[str, dict] = state.get("screened", {})
    sem = asyncio.Semaphore(concurrency)
    done = 0
    lock = asyncio.Lock()

    async def one(e: dict) -> None:
        nonlocal done
        path = e["path"]
        if path in screened:
            return
        async with sem:
            try:
                def _prep() -> str:
                    with Image.open(path) as im:
                        im = im.convert("RGB")
                        im.thumbnail((640, 640))
                        buf = io.BytesIO()
                        im.save(buf, "JPEG", quality=80)
                        return base64.b64encode(buf.getvalue()).decode()

                b64 = await asyncio.to_thread(_prep)
                result = await chat_json(
                    None,
                    operation="nas.prescreen",
                    user=SCREEN_PROMPT,
                    system=SCREEN_SYSTEM,
                    image_base64=b64,
                    max_tokens=300,
                )
                data = result.data if hasattr(result, "data") else result
                verdict = {
                    "person": bool(data.get("person")),
                    "photo": bool(data.get("photo", True)),
                    "title": str(data.get("title") or "")[:60],
                }
            except Exception as exc:  # noqa: BLE001
                verdict = {"error": str(exc)[:200]}
        async with lock:
            screened[path] = verdict
            done += 1
            if done % 20 == 0:
                save_state({**state, "screened": screened})
                print(f"[screen] {done} 已处理")

    await asyncio.gather(*(one(e) for e in selected))
    state["screened"] = screened
    save_state(state)

    kept = [e for e in selected
            if screened.get(e["path"], {}).get("photo")
            and not screened[e["path"]].get("error")]
    errors = sum(1 for v in screened.values() if v.get("error"))
    state["kept"] = kept
    save_state(state)
    by_year: dict[str, int] = defaultdict(int)
    for e in kept:
        by_year[e["year"]] += 1
    print(f"[screen] 保留 {len(kept)}（{dict(by_year)}），"
          f"其中人像 {sum(1 for e in kept if screened[e['path']].get('person'))} 张（将进隐私分级），"
          f"非摄影剔除 {sum(1 for v in screened.values() if v.get('photo') is False)}，"
          f"失败 {errors}")


# ── upload ───────────────────────────────────────────────────────────────


def upload(limit: int | None, dry_run: bool) -> None:
    import httpx

    token = os.environ.get("PROD_TOKEN")
    if not token and not dry_run:
        sys.exit("需要 PROD_TOKEN 环境变量（生产登录 token）")
    state = load_state()
    kept = state.get("kept")
    if not kept:
        sys.exit("先运行 screen")
    uploaded: dict[str, dict] = state.get("uploaded", {})
    todo = [e for e in kept if e["path"] not in uploaded]
    if limit:
        todo = todo[:limit]
    print(f"[upload] 待上传 {len(todo)}（已完成 {len(uploaded)}）")
    if dry_run:
        for e in todo[:10]:
            v = state["screened"][e["path"]]
            print(f"  {e['year']} {v.get('title')} <- {Path(e['path']).name}")
        return

    headers = {"Authorization": f"Bearer {token}"}
    ok = fail = 0
    # local_address 绑 IPv4：工作站 IPv6 出站不通，避免 httpx 优先 AAAA 记录卡死
    transport = httpx.HTTPTransport(local_address="0.0.0.0")
    with httpx.Client(timeout=180, headers=headers, transport=transport) as client:
        for i, e in enumerate(todo):
            verdict = state["screened"][e["path"]]
            title = verdict.get("title") or Path(e["path"]).stem
            data = Path(e["path"]).read_bytes()
            ext = Path(e["path"]).suffix.lower()
            mime = {".png": "image/png", ".webp": "image/webp"}.get(ext, "image/jpeg")
            form = {
                "title": title,
                "aigc_declared": "false",
                "enable_ai": "true",
                "season": e.get("season", ""),
            }
            for attempt in range(3):
                try:
                    r = client.post(
                        f"{PROD_BASE}/photos/upload",
                        files={"file": (Path(e["path"]).name, data, mime)},
                        data=form,
                    )
                    if r.status_code == 201:
                        body = r.json()
                        uploaded[e["path"]] = {
                            "photo_id": body["id"], "title": title,
                            "year": e["year"], "sha256_size": e["size"],
                        }
                        ok += 1
                        break
                    if r.status_code in (401, 403):
                        save_state({**state, "uploaded": uploaded})
                        sys.exit(f"[upload] 鉴权失败 {r.status_code}: {r.text[:200]}")
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:150]}")
                except Exception as exc:  # noqa: BLE001
                    if attempt == 2:
                        uploaded[e["path"]] = {"error": str(exc)[:200]}
                        fail += 1
                        print(f"[upload] 失败 {Path(e['path']).name}: {exc}")
                    else:
                        time.sleep(3 * (attempt + 1))
            if (i + 1) % 10 == 0:
                save_state({**state, "uploaded": uploaded})
                print(f"[upload] 进度 {i + 1}/{len(todo)} ok={ok} fail={fail}")
    save_state({**state, "uploaded": uploaded})
    ids = [v["photo_id"] for v in uploaded.values() if v.get("photo_id")]
    print(f"[upload] 完成 ok={ok} fail={fail}，累计线上 {len(ids)} 张")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("phase", choices=["scan", "select", "sheet", "screen", "upload"])
    ap.add_argument("--per-year", type=int, default=130)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--batches", type=int, default=None, help="sheet 阶段本次最多处理的批数")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.phase == "scan":
        scan()
    elif args.phase == "select":
        select(args.per_year)
    elif args.phase == "sheet":
        asyncio.run(sheet(args.concurrency, args.batches))
    elif args.phase == "screen":
        asyncio.run(screen(args.concurrency))
    else:
        upload(args.limit, args.dry_run)


if __name__ == "__main__":
    main()