"""Source intake, host selection and versioned reusable catalog."""
from pathlib import Path
import re

from reader_core import (cad, stamp, same_file, child, keep_source, load, publish, validate_files, validate_doc,
                         describe, window)
import t20_host


def _host_required(meta):
    return bool(meta.get("proxy_counts", {}).get("graphical") or meta.get("custom_entities"))


def _read_dwg(source, copy, root, host, index, refresh):
    cache_root = child(root, "cad-v3")
    if index:
        if refresh:
            raise ValueError("--index 只读使用已有索引，不能与 --refresh 同用")
        path, m = cad.load_cache(Path(index))
        if cad.sha(copy) != m["source_sha256"]:
            raise ValueError("已有桌面索引与本次 DWG 指纹不一致")
        if host in ("desktop", "t20", "core") and m["host"] != ("desktop" if host == "t20" else host):
            raise ValueError("已有缓存不是指定的宿主。请去掉 --index 后按指定宿主重新读取。")
        if host == "t20":
            t20_host.validate(dict(m, cache=str(path)), allow_partial=(
                m.get("private_shx") is not None and m.get("desktop_profile")==t20_host.PROFILE))
        if m.get("replayed_records") and host=="t20":
            raise ValueError("恢复索引只能定位，--host t20 请直接复读")
        return dict(m, cache=str(path)), None

    if host not in ("auto","desktop","t20","core"):
        raise ValueError("不支持的读图宿主")
    core = cad.read_drawing(copy, "core", cache_root, refresh)
    if host=="core":
        return core, None
    custom = _host_required(core)
    try:
        if not custom and host in ("auto","desktop"):
            styles = t20_host.rendering_styles(core, core["cache"])
            if host=="auto" or not t20_host.font_plan(source, styles):
                if host=="auto":
                    return core, None
                return cad.read_drawing(copy, host, cache_root, refresh), None
        return t20_host.scan(copy, cache_root, refresh, fonts_from=source, core=core,
                             allow_partial=True, require_t20=host=="t20" or custom), None
    except (RuntimeError, OSError, ValueError) as exc:
        if host!="auto":
            raise
        return core, f"自动转入天正未成功，保留控制台定位数据 · {exc}"


def _environment(source, meta):
    # Never follow an arbitrary UNC/relative path supplied by a drawing.
    fonts = {}
    for row in t20_host.rendering_styles(meta, meta["cache"]):
        for name in row.get("unresolved", []):
            if not isinstance(name, str) or not re.fullmatch(r"[\w@!+ .-]+", name) or name in (".",".."):
                continue
            ref = Path(name)
            if ref.suffix.lower() not in ("", ".shx"):
                continue
            local = source.parent / ref.with_suffix(".shx")
            if local.resolve().parent == source.parent and local.is_file():
                fonts[local.name] = cad.sha(local)
    env = {"local_shx":fonts, "external_references":len(meta.get("external_references", []))}
    if meta.get("private_shx") is not None:
        plan = t20_host.font_plan(source, t20_host.rendering_styles(meta,meta["cache"]))
        if t20_host.font_key(plan) != meta["private_shx"]:
            raise ValueError("配字来源或版本已变，请重新 scan --host t20 --refresh")
        env["private_shx"] = meta["private_shx"]
    return env


def _input_sheets(file, sha):
    if not file:
        return {"source_sha256":sha, "sheets":[]}
    spec = load(file)
    if not isinstance(spec, dict) or spec.get("source_sha256") != sha:
        raise ValueError("图幅清单必须提供与当前 DWG 相符的 source_sha256")
    if ("inventory_sha256" in spec and
            stamp({k:v for k,v in spec.items() if k!="inventory_sha256"})!=spec["inventory_sha256"]):
        raise ValueError("已签图幅清单内容变动，请复核后重新登记")
    items = spec.get("sheets")
    if not isinstance(items, list):
        raise ValueError("缺少图幅列表 sheets")
    for item in items:
        if not isinstance(item, dict) or set(item) != {"id", "layout", "window"}:
            raise ValueError("图幅须提供不重复的 id、布局 layout 和图框 window")
        window(item["window"])
    return dict(source_sha256=sha, sheets=items, opening_layers=spec.get("opening_layers", []))


def cad_catalog(cache, spec):
    import cad_inventory
    with cad.query_session(cache) as (db, meta):
        inv = cad_inventory.inspect_inventory(db, meta, spec)
        unmapped = [dict(id=row["id"], handle=row["handle"], layout=cad.layout_name(row["scope"], meta),
                         text=row["text"], space=row["space"])
                    for row in db.execute("SELECT * FROM texts WHERE NOT " + cad.POSITIONED + " ORDER BY id")]
        # Preserve segmentation, dimension endpoints and raw fallback in native storage.
        gaps = load(cache / "field_gaps.json")
        layer_rows = [dict(row) for row in db.execute(
            """SELECT space,layer, count(*) AS entities,sum(is_proxy) AS proxies,
            sum(CASE WHEN NOT """+cad.POSITIONED+""" THEN 1 ELSE 0 END) AS no_bounds
            FROM entities WHERE is_entity=1 GROUP BY space,layer ORDER BY space,layer""")]
        proxy_layers = {r[0]:r[1] for r in db.execute(
            "SELECT layer,count(*) FROM entities WHERE is_entity=1 AND is_proxy=1 GROUP BY layer")}
        placed = inv["locations"]
        groups = {g["id"]:g for g in inv["groups"]}
        op = [v for v in placed if groups[v["group_id"]]["origin"] == "native_opening"]
        detail = {
            "database_records":meta["database_records"],"model_top":meta["model_entities"],
            "text_hits":meta["text_occurrences"],"unlocated_texts":len(unmapped),
            "native_openings":len(op),"block_candidates":len(placed)-len(op),
            "missing_label":sum("label" in v["missing_fields"] for v in op),
            "missing_width_height":sum(bool({"width","height"} & set(v["missing_fields"])) for v in op),
            "invalid_width_height":sum(bool({"width","height"} & set(v["invalid_fields"])) for v in op),
            "unlinked_or_multiple_sheets":sum(len(v["sheet_ids"])!=1 for v in placed),
            "frame_candidates":len(inv["sheet_candidates"]),"registered_sheets":len(inv["sheets"]),
            "layer_space_pairs":len(layer_rows),"graphical_proxies":meta["proxy_counts"].get("graphical",0),
            "font_alerts":len(meta["unresolved_fonts"]), "external_references":len(meta["external_references"]),
            "read_failures":meta["object_read_failures"], "nested_truncations":len(meta["nested_text_truncations"]),
            "field_gap_objects":len(gaps), "field_gaps":meta["field_coverage_gaps"],
        }
        return meta, {"inventory":inv,"missing_positions":unmapped,"layer_usage":layer_rows,
                      "field_gaps":gaps,"proxy_layers":proxy_layers,"display_fonts":meta.get("display_fonts",{})}, detail


def _cached_catalog(root,source,record,cache,meta,spec):
    # _read_dwg has already validated the native index. Reuse only a complete,
    # same-revision inventory, never just a cache path, name or sheet count.
    import cad_inventory
    sheets,layers=cad_inventory.checked_request(spec,meta)
    for path in child(root,"records").glob("*.json"):
        try:
            old=validate_doc(load(path),path)
        except (ValueError,KeyError,TypeError,OSError):
            continue
        if (old["source"]!=str(source) or old["sha256"]!=record["sha256"] or old.get("cache")!=str(cache)
                or old.get("meta_sha256")!=meta["meta_sha256"] or old.get("index_sha256")!=meta["index_sha256"]
                or (old.get("restrictions") and not old.get("partial_native")) or old.get("copy")!=record["copy"]):
            continue
        if old.get("environment")!=_environment(source,meta):
            raise ValueError("字体或依赖变化，请用 --refresh 重新读取")
        validate_files(root,old)
        inv=load(child(root,old["data"]))["inventory"]
        if inv["sheets"]!=sheets or inv["opening_layers"]!=sorted(layers):
            continue
        if inv["source_sha256"]!=record["sha256"] or inv["index_sha256"]!=meta["index_sha256"]:
            raise ValueError("旧图幅登记与本次索引不符")
        # Cad.load_cache revalidates the DWG, reader, database, metadata and gaps.
        if cad.load_cache(cache)[1]["meta_sha256"]!=meta["meta_sha256"]:
            raise ValueError("清点期间 CAD 缓存已变化")
        same_file(source,record["sha256"])
        return describe(old)
    return None


def _dwg(root, source, copy, record, host, index, refresh, sheets):
    spec = _input_sheets(sheets, record["sha256"])
    meta, why = _read_dwg(source, copy, root, host, index, refresh)
    cache = Path(meta["cache"]).resolve(strict=True)
    if not refresh and not why and (index or meta.get("cache_hit")) and not meta.get("external_references"):
        previous=_cached_catalog(root,source,record,cache,meta,spec)
        if previous:
            return previous
    current, data, counts = cad_catalog(cache, spec)
    if current["source_sha256"] != record["sha256"] or meta["meta_sha256"] != current["meta_sha256"]:
        raise ValueError("读取期间索引或图纸改变")
    cautions, blocked = [], []
    if why:
        blocked.append(why)
    if current["host"] == "core" and _host_required(current):
        blocked.append("当前是控制台索引，天正对象须用 --host t20 复读")
    if counts["graphical_proxies"] or counts["read_failures"]:
        blocked.append("存在图形代理或原生读取失败，相关内容未核全")
    if current.get("private_shx") is not None:
        record["display_fonts"] = current.get("display_fonts",{})
        if record["display_fonts"]:
            cautions.append("已只在专用副本临时配字，须回图核对符号、字形和换行")
        if (not why and counts["graphical_proxies"] and not counts["read_failures"]
                and current.get("desktop_profile")==t20_host.PROFILE and not current.get("replayed_records")
                and any(kind.startswith("TDb") and n for kind,n in current["custom_entities"].items())):
            t20_host.validate(dict(current,cache=str(cache)),allow_partial=True)
            record["partial_native"] = True
            record["proxy_layers"] = data["proxy_layers"]
            cautions.append("保留天正已读内容，可用 capture --method native 诊断原图。代理范围仍受阻，不能据此认定完整。")
    if current.get("replayed_records"):
        cautions.append("索引由旧记录重建，不能证明当前 CAD 显示状态")
    if current["unit_confirmation_required"]:
        cautions.append("图形单位未定义，禁止直接换算或认定实际尺寸")
    if counts["font_alerts"] or counts["external_references"]:
        cautions.append("须核字体、替代字形及外部依赖，缺失时按未读处理")
    if counts["unlocated_texts"]:
        cautions.append("无坐标文字不能按空间排除。另查 find --kind text --unlocated")
    if counts["field_gap_objects"] or counts["invalid_width_height"] or counts["missing_width_height"]:
        cautions.append("存在未提取字段或无效尺寸，详见 recheck")
    if not counts["registered_sheets"]:
        cautions.append("图框只作候选，回图签确认实际图号和范围")
    if counts["nested_truncations"] or data["inventory"]["unresolved"]:
        cautions.append("嵌套实例、代理或放置关系有未解项")
    if current["host"] == "desktop" and not any(k.startswith("TDb") for k in current["custom_entities"]):
        cautions.append("桌面进程未证明天正实体已读取，普通图可按原图核实")
    record.update(cache=str(cache), units=current["units"], host=current["host"],
                  profile=current.get("desktop_profile"), index_sha256=current["index_sha256"],
                  meta_sha256=current["meta_sha256"], counts=counts, cautions=cautions,
                  restrictions=blocked, environment=_environment(source, current))
    return publish(root, record, data)


def scan_one(root, source, *, host="auto", index=None, refresh=False, sheets=None):
    root = Path(root).resolve()
    source = Path(source).resolve(strict=True)
    if source.is_relative_to(root):
        raise ValueError("原件与读图工作目录须分开放置")
    if not source.is_file() or source.suffix.lower() not in (".dwg",".pdf"):
        raise ValueError("请指定 DWG 或 PDF 文件")
    digest = cad.sha(source)
    copy = keep_source(root, source, digest)
    record = dict(source=str(source), sha256=digest, copy=copy.relative_to(root).as_posix(),
                  kind=source.suffix[1:].lower(), technical_review_completed=False)
    if record["kind"] == "dwg":
        return _dwg(root, source, copy, record, host, index, refresh, sheets)
    if index or sheets:
        raise ValueError("PDF 不使用 CAD 索引或图框参数")
    import reader_pdf
    if not refresh:
        for path in child(root, "records").glob("*.json"):
            try:
                saved = validate_doc(load(path), path)
                if (saved["kind"] == "pdf" and saved["source"] == str(source) and saved["sha256"] == digest
                        and saved["engine"] == reader_pdf.fitz.VersionBind):
                    validate_files(root, saved)
                    return describe(saved)
            except (KeyError, TypeError, ValueError, OSError):
                continue
    data = reader_pdf.index(copy)
    pages = data["pages"]
    record.update(host="pdf", units="display_pt", engine=data["engine"], counts={
        "pages":len(pages),"entries":sum(len(x["entries"]) for x in pages),
        "text_layer_alerts":sum(bool(x["warnings"]) for x in pages)},
        cautions=["存在文字层缺口，回图记录见 recheck 的 visual_check"] if any(x["warnings"] for x in pages) else [],
        restrictions=[])
    return publish(root, record, data)
