"""Shared, revision-bound data handling for 建筑识图. All originals remain read-only."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import math
import os
import shutil
import sys
import tempfile
from datetime import datetime

HERE = Path(__file__).resolve().parent
BRIDGE = HERE / "cad"
sys.path.insert(0, str(BRIDGE))
import cad_local as cad

VERSION = "1.4"
SCHEMA = 1


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def load(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def stamp(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def same_file(path, digest, message="文件版本变化，请重新清点"):
    if not path.is_file() or cad.sha(path) != digest:
        raise ValueError(f"{message} · {path}")


def child(root, *parts):
    root = Path(root).resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("目标路径必须位于本次项目读图目录内")
    return path


def put(path, payload, *, replace=False):
    """Create atomically. A different existing file is never silently overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not replace and path.exists() and path.read_bytes() == payload:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".reader-", delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if replace:
            temp.replace(path)
        elif os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    except FileExistsError:
        if path.read_bytes() != payload:
            raise ValueError(f"同名数据已存在且内容不同，请核对版本或更换输出位置 · {path}")
    finally:
        temp.unlink(missing_ok=True)


def keep_source(root, source, digest):
    target = child(root, "source", digest[:24], source.name if len(str(root)) + len(source.name)<190 else "input"+source.suffix.lower())
    if target.exists():
        same_file(target, digest, "工作副本损坏，请保存现场并改用新读图目录")
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        copy = Path(scratch) / source.name
        shutil.copyfile(source, copy)
        same_file(copy, digest)
        try:
            if os.name == "nt":
                copy.rename(target)
            else:
                os.link(copy, target)
        except FileExistsError:
            same_file(target, digest)
    return target


def box4(rect):
    return isinstance(rect, (list, tuple)) and len(rect) == 4 and all(
        type(v) in (float, int) and math.isfinite(v) and abs(v) < 1e308 for v in rect
    ) and rect[0] <= rect[2] and rect[1] <= rect[3]


def window(rect):
    if not box4(rect) or rect[0] == rect[2] or rect[1] == rect[3]:
        raise ValueError("需要四个有限坐标，窗口必须有正宽和正高")
    return list(rect)


def overlaps(a, b):
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def contained(a, b):
    return b[0] <= a[0] <= a[2] <= b[2] and b[1] <= a[1] <= a[3] <= b[3]


def xy(row):
    vals = [row[k] for k in ("x0", "y0", "x1", "y1")]
    return vals if box4(vals) else None


def frames(rect, layout, sheets):
    if not box4(rect) or not layout:
        return []
    return [s["id"] for s in sheets if s["layout"] == layout and overlaps(rect, s["window"])]


def validate_doc(record, path):
    m = dict(record)
    full = m.pop("digest")
    if m.get("schema") != SCHEMA or full != stamp(m) or full[:24] != path.stem:
        raise ValueError("图纸登记无效或被改动，请重新清点")
    return record


def record_path(root, ident=None):
    documents = child(root, "records")
    if ident and (not ident.isascii() or not ident.isalnum()):
        raise ValueError("请使用 scan 返回的图纸编号 doc")
    choices = [p for p in documents.glob("*.json") if not ident or p.stem.startswith(ident)]
    if len(choices) != 1:
        raise ValueError("找不到唯一的图纸，请运行 recheck 查看目录，显式指定 --doc")
    p = choices[0]
    if p.resolve().parent != documents:
        raise ValueError("版本记录路径不正确")
    return p


def record_meta(root, ident=None):
    path = record_path(root, ident)
    return validate_doc(load(path), path)


def validate_files(root, record):
    same_file(Path(record["source"]), record["sha256"], "原图已变化或移走，禁止使用旧图位")
    same_file(child(root, record["copy"]), record["sha256"], "读图工作副本已变化")
    same_file(child(root, record["data"]), record["data_sha256"], "图幅或索引清单不完整，须重新清点")


@contextmanager
def open_doc(root, ident):
    record = record_meta(root, ident)
    validate_files(root, record)
    data = load(child(root, record["data"]))
    if record["kind"] == "dwg":
        with cad.query_session(Path(record["cache"])) as (db, meta):
            if (meta["index_sha256"] != record["index_sha256"] or
                    meta["source_sha256"] != record["sha256"] or meta["meta_sha256"] != record["meta_sha256"]):
                raise ValueError("查询版本与清单不匹配")
            yield record, data, db, meta
    else:
        yield record, data, None, None
    validate_files(root, record)
    if record_meta(root, record["digest"][:24]) != record:
        raise ValueError("读图期间登记发生变动，请丢弃本次结果")


def identity(record):
    return dict(doc=record["digest"][:24], source_sha256=record["sha256"], kind=record["kind"],
                units=record["units"], host=record["host"], technical_review_completed=False,
                **({"partial_native":True,"restrictions":record["restrictions"],
                    "proxy_layers":record["proxy_layers"]} if record.get("partial_native") else {}))


def describe(record):
    return dict(identity(record), file=Path(record["source"]).name, work_copy=record["copy"], counts=record["counts"],
                cautions=record["cautions"], restrictions=record["restrictions"],
                **({"display_fonts":record["display_fonts"], "profile":record["profile"]} if "display_fonts" in record else {}),
                **({"cache": record["cache"]} if record["kind"] == "dwg" else {}))


def publish(root, record, data):
    payload = encode(data)
    value = hashlib.sha256(payload).hexdigest()
    record = dict(record, schema=SCHEMA, data=f"data/{value[:32]}.json", data_sha256=value)
    record["digest"] = stamp(record)
    put(child(root, record["data"]), payload)
    validate_files(root, record)
    put(child(root, "records", record["digest"][:24]+".json"), encode(record))
    return describe(record)


def write_export(root, data):
    raw = encode(data)
    sha = hashlib.sha256(raw).hexdigest()
    path = child(root, "exports", sha[:32]+".json")
    put(path, raw)
    return {"path": str(path), "sha256": sha, "bytes": len(raw)}
