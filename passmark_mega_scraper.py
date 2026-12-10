#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""從相容的 PassMark JSON 來源取得跑分，將新型號追加到 CPU／GPU 資料檔。"""
import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("需要 requests 库： pip install requests")

CPU_MEGA = "https://www.cpubenchmark.net/CPU_mega_page.html"
CPU_DATA = "https://www.cpubenchmark.net/data/"
CPU_DETAIL = "https://www.cpubenchmark.net/cpu.php?cpu={}&id={}"
GPU_MEGA = "https://www.videocardbenchmark.net/GPU_mega_page.html"
GPU_DATA = "https://www.videocardbenchmark.net/data/"

CPU_COLUMNS = ("name", "b", "c", "cores", "threads", "multi", "single", "tdp", "tdp_up")
GPU_COLUMNS = ("name", "b", "c", "g3d", "vram", "tdp")
COLUMN_ALIASES = {"multi": "multi_score", "single": "single_score", "g3d": "g3d_mark", "vram": "vram_mb"}
MISSING_NUMBER = -1

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
AJAX_HDR = {
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def make_session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


def to_num(v):
    """把 '51,876' / '135.81' / 'NA' / '-' / '' 清洗成 int/float 或 None。"""
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", "NA", "N/A", "-", "na", "n/a"):
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    if not math.isfinite(f):
        return None
    return int(f) if f.is_integer() else f


def to_float(v):
    n = to_num(v)
    return float(n) if n is not None else None


def fetch_mega(session, mega_url, data_url, score_key):
    """讀取相容的總表，舊網站端點需要先開啟榜單頁以取得 cookie。"""
    headers = {"Accept": "application/json"}
    if mega_url:
        session.get(mega_url, timeout=30).raise_for_status()
        headers = {**AJAX_HDR, "Referer": mega_url}

    for attempt in range(3):
        try:
            response = session.get(data_url, headers=headers, timeout=60)
            if response.status_code not in (500, 502, 503, 504) or attempt == 2:
                response.raise_for_status()
                break
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
        time.sleep(2 + attempt)

    payload = response.json()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("上游回應缺少非空的 data 陣列")
    if any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
           or not row["name"].strip() or score_key not in row for row in rows):
        raise ValueError(f"上游記錄缺少有效的 name 或 {score_key} 欄位")
    if not any(to_num(row[score_key]) is not None for row in rows):
        raise ValueError(f"上游未提供可讀取的 {score_key} 分數")
    return rows


# --------------------------------------------------------------------------- #
# 分类 / 品牌
# --------------------------------------------------------------------------- #
_CPU_MOBILE_SUFFIX = re.compile(
    r"(?:[- ]?\d)\s*(?:HX|HS|H|U|P|V|M|G[247]|G[0-9]|Y)\b|-(?:HX|HS|H|U|P|V|M)\s*$", re.I)


def cpu_category(cat, name):
    """把总表 cat 规整为 Desktop/Laptop/Server/Mobile；Unknown/Embedded 依命名辅助判断。"""
    raw = (cat or "").strip()
    first = raw.split(",")[0].strip()
    n = name or ""
    is_server_name = bool(re.search(r"\b(xeon|epyc|opteron)\b", n, re.I))
    if first in ("Desktop", "Laptop", "Server"):
        return first
    if first in ("Mobile/Embedded", "Embedded", "Mobile"):
        # “Mobile/Embedded”里夹着 EPYC / Xeon 等服务器级嵌入式芯片 -> 归 Server
        return "Server" if is_server_name else "Mobile"
    # Unknown / 空
    if is_server_name:
        return "Server"
    if _CPU_MOBILE_SUFFIX.search(n):
        return "Laptop"
    return "Desktop"   # 兜底（无移动后缀，按桌面处理，保证四选一）


def cpu_brand(name):
    n = (name or "").lower()
    if "intel" in n:
        return "Intel"
    if "amd" in n or any(k in n for k in ("ryzen", "epyc", "athlon", "threadripper", "opteron", "phenom", "sempron", "turion", "duron")):
        return "AMD"
    if "apple" in n:
        return "Apple"
    if re.match(r"^\s*100-\d", n):          # AMD 工程样片命名 100-000000xxx
        return "AMD"
    if re.match(r"^\s*arm\b", n) or any(k in n for k in (
            "ampere", "graviton", "neoverse", "cortex", "qualcomm", "snapdragon", "mediatek",
            "dimensity", "exynos", "samsung", "annapurna", "cavium", "fujitsu", "a64fx",
            "hisilicon", "kirin", "loongson", "sunway", "phytium", "rockchip", "unisoc")):
        return "ARM"
    return "Other"


_GPU_NV_DC = re.compile(
    r"\b(a100|a10g?|a16|a30|a40|a2|l20|l40s?|l4|l2|h100|h200|h800|t4|v100|p100|p106|p104|p102|p40|p4|b100|b200|gb200|gh200|sxm\d?)\b", re.I)


def gpu_brand(name):
    n = (name or "").lower()
    if re.search(r"\b(instinct|mi\d{2,3})\b", n):
        return "AMD"
    if any(k in n for k in ("geforce", "rtx", "gtx", "nvidia", "quadro", "tesla", "titan", "cmp ")) or _GPU_NV_DC.search(n):
        return "NVIDIA"
    if "intel" in n:
        return "Intel"
    if any(k in n for k in ("radeon", "amd", "ati", "firepro", "firegl", "vega", "ryzen")) or re.search(r"\brx\b", n):
        return "AMD"
    if "apple" in n:
        return "Apple"
    return "Other"


_GPU_WS = re.compile(r"(quadro|tesla|rtx\s*a|rtx\s*pro|rtx\s*ada|firepro|radeon\s*pro|instinct|grid|workstation|sxm)", re.I)
_GPU_MOBILE = re.compile(r"(laptop|mobile|max-q)", re.I)


def gpu_category(cat, name):
    raw = (cat or "").strip()
    first = raw.split(",")[0].strip()
    if first in ("Desktop", "Mobile", "Workstation"):
        return first
    n = name or ""
    if _GPU_MOBILE.search(n):
        return "Mobile"
    if _GPU_WS.search(n):
        return "Workstation"
    return "Desktop"   # 兜底


def parse_vram_mb(v):
    """'12288 MB' -> 12288, '8 GB' -> 8192, 'NA' -> None"""
    if not v:
        return None
    s = str(v).strip()
    m = re.search(r"([\d.]+)\s*(MB|GB)", s, re.I)
    if not m:
        return None
    val = float(m.group(1))
    return int(round(val * 1024)) if m.group(2).upper() == "GB" else int(round(val))


# --------------------------------------------------------------------------- #
# 详情页解析（threads + tdp_up）
# --------------------------------------------------------------------------- #
def parse_cpu_detail(html):
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    threads = None
    mt = re.search(r"Total Cores:\s*\d+ Cores,\s*([\d,]+) Threads", t)
    if mt:
        threads = to_num(mt.group(1))
    else:
        mt = re.search(r"Threads:\s*([\d,]+)", t)
        if mt:
            threads = to_num(mt.group(1))
    up = None
    mu = re.search(r"(?:TDP Up|Turbo TDP|Typical TDP Up)\s*:?\s*([\d.]+)\s*W", t)
    if mu:
        up = to_float(mu.group(1))
    return threads, up


def enrich_details(session, rows, cache, workers=32, delay=0.0, cache_path=None):
    """并发抓详情页补 tdp_up/threads，带本地缓存与断点续跑。"""
    todo = [r for r in rows if r.get("id") is not None and str(r["id"]) not in cache]
    print(f"[detail] 待抓详情页 {len(todo)} 个（并发 {workers}）...")
    if not todo:
        return cache

    def work(r):
        url = CPU_DETAIL.format(requests.utils.quote(r["name"]), r["id"])
        for attempt in range(3):
            try:
                response = session.get(url, timeout=30)
                response.raise_for_status()
                th, up = parse_cpu_detail(response.text)
                return r["id"], {"threads": th, "tdp_up": up}
            except requests.RequestException:
                time.sleep(1 + attempt)
        return r["id"], None

    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(work, r): r for r in todo}
        for fut in as_completed(futs):
            cid, res = fut.result()
            if res is not None:
                cache[str(cid)] = res
            done += 1
            if delay:
                time.sleep(delay)
            if done % 200 == 0:
                rate = done / max(time.time() - t0, 1e-9)
                print(f"[detail] {done}/{len(todo)}  ({rate:.1f}/s)", flush=True)
            if cache_path and done % 400 == 0:
                _dump(cache_path, cache)
    if cache_path:
        _dump(cache_path, cache)
    print(f"[detail] 完成 {done} 个，用时 {time.time()-t0:.0f}s")
    return cache


def write_rankings(file, table):
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    file.write("{\n")
    for key in ("b", "c", "cols"):
        file.write(f'  "{key}":{encode(table[key])},\n')
    file.write('  "d":[\n')
    rows = table["d"]
    for index, row in enumerate(rows):
        comma = "," if index < len(rows) - 1 else ""
        file.write(f"    {encode(row)}{comma}\n")
    file.write("  ]\n}\n")


def _dump(path, obj, *, ranking=False):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as f:
            tmp = Path(f.name)
            if ranking:
                write_rankings(f, obj)
            else:
                json.dump(obj, f, ensure_ascii=False, allow_nan=False)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def read_json(path, expected_type, *other_types):
    try:
        with path.open(encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return expected_type()
    if not isinstance(data, (expected_type, *other_types)):
        raise ValueError(f"{path} 的 JSON 格式不正確")
    return data


def model_key(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("資料包含缺少有效 name 的記錄")
    return " ".join(name.split()).casefold()


def select_new(existing_names, incoming):
    seen = {model_key(name) for name in existing_names}
    new_rows = []
    for row in incoming:
        key = model_key(row["name"])
        if key not in seen:
            seen.add(key)
            new_rows.append(row)
    return new_rows


def pack_number(value):
    if value is None:
        return MISSING_NUMBER
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def append_rankings(table, rows):
    numeric_fields = [COLUMN_ALIASES.get(column, column) for column in table["cols"][3:]]
    brands = {name: index for index, name in enumerate(table["b"])}
    categories = {name: index for index, name in enumerate(table["c"])}
    for row in rows:
        brand, category = row["brand"], row["category"]
        if brand not in brands:
            brands[brand] = len(table["b"])
            table["b"].append(brand)
        if category not in categories:
            categories[category] = len(table["c"])
            table["c"].append(category)
        numbers = [pack_number(row.get(field)) for field in numeric_fields]
        table["d"].append([row["name"], brands[brand], categories[category], *numbers])


def read_rankings(path, columns):
    table = read_json(path, list, dict)
    if isinstance(table, list):
        packed = {"b": [], "c": [], "cols": list(columns), "d": []}
        append_rankings(packed, table)
        return packed
    if table.get("cols") != list(columns) or any(not isinstance(table.get(key), list) for key in ("b", "c", "d")):
        raise ValueError(f"{path} 的排行欄位不正確")
    for row in table["d"]:
        if (not isinstance(row, list) or len(row) != len(columns)
                or type(row[1]) is not int or not 0 <= row[1] < len(table["b"])
                or type(row[2]) is not int or not 0 <= row[2] < len(table["c"])):
            raise ValueError(f"{path} 包含無效的排行資料列")
    return table


# --------------------------------------------------------------------------- #
# 构建输出
# --------------------------------------------------------------------------- #
def build_cpu_rows(cpu_raw, detail_cache):
    rows = []
    for r in cpu_raw:
        if int(r.get("cpuCount") or 1) != 1:      # 仅保留单路 CPU（排除多路整机条目）
            continue
        name = (r.get("name") or "").strip()
        cores_p = to_num(r.get("cores")) or 0
        cores_e = to_num(r.get("secondaryCores")) or 0
        cores = (cores_p + cores_e) or None
        lg = to_num(r.get("logicals")) or 0
        slg = to_num(r.get("secondaryLogicals")) or 0
        threads = (cores_p * lg + cores_e * slg) or None
        det = detail_cache.get(str(r.get("id")))
        if det:
            if det.get("threads"):
                threads = det["threads"]
        tdp = to_float(r.get("tdp"))
        multi = to_num(r.get("cpumark"))
        single = to_num(r.get("thread"))
        tdp_up = det.get("tdp_up") if det else None
        rows.append({
            "name": name,
            "brand": cpu_brand(name),
            "category": cpu_category(r.get("cat"), name),
            "cores": int(cores) if cores is not None else None,
            "threads": int(threads) if threads is not None else None,
            "multi_score": int(multi) if multi is not None else None,
            "single_score": int(single) if single is not None else None,
            "tdp": tdp,
            "tdp_up": tdp_up,
        })
    rows.sort(key=lambda x: (x["multi_score"] is None, -(x["multi_score"] or 0)))
    return rows


def build_gpu_rows(gpu_raw):
    rows = []
    for r in gpu_raw:
        name = (r.get("name") or "").strip()
        g3d = to_num(r.get("g3d"))
        tdp = to_float(r.get("tdp"))
        rows.append({
            "name": name,
            "brand": gpu_brand(name),
            "category": gpu_category(r.get("cat"), name),
            "g3d_mark": int(g3d) if g3d is not None else None,
            "vram_mb": parse_vram_mb(r.get("memSize")),
            "tdp": tdp,
        })
    rows.sort(key=lambda x: (x["g3d_mark"] is None, -(x["g3d_mark"] or 0)))
    return rows


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="抓取 CPU／GPU 跑分並追加新型號")
    ap.add_argument("--outdir", type=Path, default=Path(__file__).resolve().parent,
                    help="資料目錄，預設為腳本所在的專案根目錄")
    ap.add_argument("--min-score", type=int, default=5000, help="抓取新 CPU 詳情的多核分數門檻")
    details = ap.add_mutually_exclusive_group()
    details.add_argument("--no-detail", action="store_true", help="只抓總表並沿用既有詳情快取")
    details.add_argument("--all-details", action="store_true", help="抓取所有新增單路 CPU 的詳情")
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--delay", type=float, default=0.0, help="详情页请求间隔秒")
    args = ap.parse_args()
    cpu_url = os.environ.get("CPU_DATA_URL")
    gpu_url = os.environ.get("GPU_DATA_URL")
    cpath = args.outdir / "cpus.json"
    gpath = args.outdir / "gpus.json"
    cache_path = args.outdir / "cpu_detail_cache.json"

    existing_cpus = read_rankings(cpath, CPU_COLUMNS)
    existing_gpus = read_rankings(gpath, GPU_COLUMNS)
    cache = read_json(cache_path, dict)
    with make_session() as session:
        print("讀取 CPU 總表", flush=True)
        cpu_raw = fetch_mega(session, None if cpu_url else CPU_MEGA, cpu_url or CPU_DATA, "cpumark")
        print("讀取 GPU 總表", flush=True)
        gpu_raw = fetch_mega(session, None if gpu_url else GPU_MEGA, gpu_url or GPU_DATA, "g3d")

        single = [row for row in cpu_raw if int(row.get("cpuCount") or 1) == 1]
        new_cpus = select_new((row[0] for row in existing_cpus["d"]), single)
        new_gpus = select_new((row[0] for row in existing_gpus["d"]), gpu_raw)
        gpu_rows = build_gpu_rows(new_gpus)

        if not args.no_detail and not cpu_url:
            candidates = [row for row in new_cpus if args.all_details
                          or (to_num(row["cpumark"]) or 0) >= args.min_score
                          or (row.get("cat") or "").split(",")[0].strip() in ("Desktop", "Laptop")]
            if candidates:
                args.outdir.mkdir(parents=True, exist_ok=True)
                enrich_details(session, candidates, cache, workers=args.workers,
                               delay=args.delay, cache_path=cache_path)
        cpu_rows = build_cpu_rows(new_cpus, cache)

    args.outdir.mkdir(parents=True, exist_ok=True)
    for path, table, new in ((cpath, existing_cpus, cpu_rows), (gpath, existing_gpus, gpu_rows)):
        if new:
            append_rankings(table, new)
            _dump(path, table, ranking=True)
        print(f"{path.name} 新增 {len(new)} 筆，共 {len(table['d'])} 筆")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, requests.RequestException) as exc:
        sys.exit(f"更新失敗：{exc}")
