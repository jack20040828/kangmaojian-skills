"""Locate drawing frames and opening instances. Never infer missing dimensions or compliance."""
from collections import Counter, defaultdict
import hashlib
import json
import math
import re
import zlib

from cad_local import layout_name, matrix, transform, valid_window


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()


def checked_request(request, meta):
    if not isinstance(request, dict) or set(request) - {'sheets', 'opening_layers', 'source_sha256'}:
        raise ValueError('Expected sheets, optional opening_layers and optional source_sha256.')
    if request.get('source_sha256', meta['source_sha256']) != meta['source_sha256']:
        raise ValueError('Sheet registration is for a different drawing revision.')
    sheets = request.get('sheets', [])
    layers = request.get('opening_layers', [])
    if not isinstance(sheets, list) or not isinstance(layers, list) or any(
            not isinstance(s, str) or not s.strip() for s in layers):
        raise ValueError('Invalid sheets or opening_layers list.')
    unique = set()
    for row in sheets:
        if not isinstance(row, dict) or set(row) != {'id', 'layout', 'window'}:
            raise ValueError('Each sheet needs id, layout and window.')
        key = row['id']
        if (not isinstance(key, str) or not key.strip() or key in unique
                or row['layout'] not in meta['layout_scopes'].values() or not valid_window(row['window'])):
            raise ValueError('Duplicate or invalid sheet id, unknown layout or invalid sheet window.')
        unique.add(key)
    return sheets, set(layers)


def intersects(bounds, window):
    return bool(bounds and bounds[2] >= window[0] and bounds[3] >= window[1]
                and bounds[0] <= window[2] and bounds[1] <= window[3])


def spec(raw, attributes):
    kind = raw.get('rxClass', '')
    data = raw.get('com', {})
    native = raw.get('dxfName') == 'TCH_OPENING' or kind in ('TDbOpening', 'TDbGroupOpening')
    fields = {'label': 'Label', 'width': 'Width', 'height': 'Height',
              'win_sill': 'WinSill', 'door_sill': 'DoorSill', 'hole_type': 'HoleType'}
    values = {k: data.get(field) for k, field in fields.items()}
    block = raw.get('properties', {}).get('Name')
    labels = [attributes[h] for h in raw.get('attributeHandles', []) if attributes.get(h)]
    if not native and len(labels) == 1 and not values['label']:
        values['label'] = labels[0]
    missing = [k for k, v in values.items() if v is None or (isinstance(v, str) and not v.strip())]
    invalid = [k for k in ('width', 'height', 'win_sill', 'door_sill') if k not in missing
               and (type(values[k]) not in (int, float) or not math.isfinite(values[k])
                    or (k in ('width', 'height') and values[k] <= 0))]
    row = dict(values, type=kind, dxf=raw.get('dxfName'), block=block,
               origin='native_opening' if native else 'block_candidate')
    return row, missing, invalid, labels


def opening_inventory(db, meta, sheets, layers):
    # Only open native payloads for potential openings and insertion chains.
    definitions = defaultdict(list)
    roots, failures, frames = [], [], []
    attributes = {r[0]: r[1] for r in db.execute(
        "SELECT handle,text FROM entities WHERE type IN ('AcDbAttribute','AcDbAttributeReference')")}
    selected = """SELECT handle,space,scope,type,dxf,layer,raw FROM entities
                  WHERE dxf='TCH_OPENING' OR type IN ('TDbOpening','TDbGroupOpening',
                  'AcDbBlockReference','TDbSheet') OR type='' OR is_proxy=1 ORDER BY handle"""
    for row in db.execute(selected):
        raw = json.loads(zlib.decompress(row['raw']))
        if 'readError' in raw or row['type'] == 'AcDbProxyEntity':
            failures.append({'handle': row['handle'], 'scope': row['scope'],
                             'reason': raw.get('readError', 'unresolved proxy')})
            continue
        if row['space'] == 'block':
            owner = raw.get('properties', {}).get('OwnerId', '')
            definitions[str(owner).upper()].append(raw)
        elif row['space'] in ('model', 'paper'):
            roots.append((raw, row['space'], layout_name(row['scope'], meta)))

    groups, locations = {}, []
    opening_layer = re.compile(r'DOOR|WINDOW|门|窗', re.I)
    opening_name = re.compile(r'^\$?(?:DORLIB|WINLIB|TCHSYS.*WIN)|^(?:[A-Z]*[MC]|[门窗])(?:[甲乙丙])?\d{4,}', re.I)

    def walk(raw, space, layout, path, placement, seen, inherited):
        handle = raw['handle']
        ident = '/'.join((*path, handle))
        props = raw.get('properties', {})
        layer = props.get('Layer', '')
        effective = inherited if layer == '0' and inherited else layer
        kind = raw.get('rxClass')
        is_block = kind == 'AcDbBlockReference'
        name = str(props.get('Name', ''))
        bounds = props.get('GeometricExtents')
        if bounds and placement is not None:
            bounds = transform(bounds, placement)
        if bounds:
            bounds = [bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1]]
            if not all(type(v) in (float, int) and math.isfinite(v) for v in bounds):
                bounds = None
        if not path and (is_block or kind == 'TDbSheet') and valid_window(bounds):
            frames.append((handle, space, layout, name, bounds, kind, props.get('Rotation', 0)))
        is_opening = raw.get('dxfName') == 'TCH_OPENING' or kind in ('TDbOpening', 'TDbGroupOpening')
        if is_opening or (is_block and (layer in layers or opening_layer.search(layer) or opening_name.search(name))):
            group, missing, invalid, labels = spec(raw, attributes)
            signature = digest(group)
            if signature not in groups:
                groups[signature] = dict(group, id=f'G{len(groups) + 1:06}', count=0)
            entry = groups[signature]
            entry['count'] += 1
            zone = [s['id'] for s in sheets if layout == s['layout'] and intersects(bounds, s['window'])]
            locations.append(dict(id=ident, handle=handle, group_id=entry['id'], space=space,
                                  layout=layout, sheet_ids=zone, bounds=bounds, layer=layer,
                                  effective_layer=effective, missing_fields=missing, invalid_fields=invalid,
                                  field_errors=raw.get('comErrors', {}), attributes=labels,
                                  geometry_error=raw.get('propertyErrors', {}).get('GeometricExtents'),
                                  raw_visible=props.get('Visible'), placement=placement))
        if not is_block:
            return
        block = str(props.get('BlockTableRecord', '')).upper()
        if not definitions.get(block):
            return
        coords = props.get('BlockTransform')
        if (not isinstance(coords, list) or len(coords) != 16 or block in seen or len(path) >= 12
                or not all(type(v) in (float, int) and math.isfinite(v) for v in coords)):
            failures.append({'handle': handle, 'id': ident, 'reason': 'missing transform or cyclic/deep insert'})
            return
        combined = matrix(placement, coords) if placement is not None else coords
        for child in definitions[block]:
            walk(child, space, layout, (*path, handle), combined, seen | {block}, effective)

    for raw, space, layout in roots:
        walk(raw, space, layout, (), None, set(), '')
    return list(groups.values()), locations, failures, frames


def label_offset(item, anchor, rotation):
    dx = (item['x0'] + item['x1'] - anchor['x0'] - anchor['x1']) / 2
    dy = (item['y0'] + item['y1'] - anchor['y0'] - anchor['y1']) / 2
    c, s = math.cos(rotation), math.sin(rotation)
    return c * dx + s * dy, c * dy - s * dx


def frame_candidates(db, meta, frames):
    """Title block labels and frame block geometry are leads, not sheet registration."""
    markers = defaultdict(dict)
    labels = defaultdict(list)
    sql = """SELECT id,instance,scope,text,x0,y0,x1,y1 FROM texts
             WHERE space IN ('model','paper') AND x0 IS NOT NULL AND y0 IS NOT NULL
             AND x1 IS NOT NULL AND y1 IS NOT NULL AND length(text) BETWEEN 1 AND 80 ORDER BY id"""
    title = re.compile(r'(?:图|说明|专篇|门窗表|做法表|目录|大样|节点|详表|材料表|明细表)[一二三四五六七八九十\d]*(?:[（(].{1,8}[)）])?$')
    number = re.compile(r'^(?:[A-Za-z一-龥]{0,8}[-·.]?)?\d{1,5}(?:[-.]\d{1,4})?[A-Za-z]?$')
    for item in db.execute(sql):
        norm = re.sub(r'\s', '', item['text']).rstrip('.:：').upper()
        if item['instance'] and norm in {'图纸名称', '图名', '图号', 'DRAWINGTITLE', 'DRAWINGNO',
                                        'DRAWINGTYPE', '图别', 'DESIGNNO', 'DATE'}:
            markers[item['instance']][norm] = item
        elif (title.search(norm) or number.fullmatch(norm)) and norm not in ('施工图', '制图') and len(norm) <= 40:
            labels[layout_name(item['scope'], meta)].append((item, norm))
    frequent = Counter((layout, name) for _, _, layout, name, _, _, _ in frames if name)
    candidates = []
    for handle, space, layout, name, window, kind, rotation in frames:
        keys = markers[handle]
        t = keys.get('DRAWINGTITLE') or keys.get('图纸名称') or keys.get('图名')
        n = keys.get('DRAWINGNO') or keys.get('图号')
        typ = keys.get('DRAWINGTYPE') or keys.get('图别')
        w, h = window[2] - window[0], window[3] - window[1]
        if t and n:
            reason = 'title_and_number_labels'
        elif typ and 'DESIGNNO' in keys:
            reason = 'drawing_type_and_design_number_labels'
        elif re.search(r'图框|TITLE.?BLOCK|BORDER', name, re.I) or kind == 'TDbSheet':
            reason = 'frame_name_or_sheet_entity'
        elif (frequent[layout, name] >= 2 and abs(max(w, h) / min(w, h) - math.sqrt(2)) < .005
              and re.fullmatch(r'\d+', name)):
            reason = 'repeated_sheet_proportion'
        else:
            continue
        names, numbers = [], []
        for item, norm in labels[layout]:
            x, y = item['x0'], item['y0']
            if not (window[0] <= x <= window[2] and window[1] <= y <= window[3]):
                continue
            if t and n:
                scale = abs(label_offset(t, n, rotation)[1])
                tx, ty = label_offset(item, t, rotation)
                nx, ny = label_offset(item, n, rotation)
                near_title = abs(tx) < scale and abs(ty) < scale * .31
                near_number = abs(nx) < scale * .6 and abs(ny) < scale * .065
            elif typ and 'DESIGNNO' in keys:
                scale = abs(label_offset(keys['DESIGNNO'], typ, rotation)[1])
                tx, ty = label_offset(item, typ, rotation)
                near_title = 0 < tx < scale * 4 and scale < ty < scale * 2.8
                near_number = 0 < tx < scale * 4 and abs(ty) < scale * .22
            else:
                near_title, near_number = True, False
            fact = {'id': item['id'], 'text': item['text'], 'at': [x, y]}
            if near_title and title.search(norm):
                names.append(fact)
            if near_number and number.fullmatch(norm):
                numbers.append(fact)
        candidates.append({'id': 'frame:' + handle, 'handle': handle, 'layout': layout,
                           'space': space, 'window': window, 'reason': reason, 'verified': False,
                           'title_candidates': names, 'number_candidates': numbers})
    return candidates


def inspect_inventory(db, meta, request):
    sheets, layers = checked_request(request, meta)
    groups, locations, failures, frames = opening_inventory(db, meta, sheets, layers)
    candidates = frame_candidates(db, meta, frames)
    result = {k: meta[k] for k in ('source', 'source_sha256', 'index_sha256', 'reader_sha256',
              'meta_sha256', 'host', 'units', 'layouts', 'external_references', 'unresolved_fonts',
              'field_coverage_gaps', 'proxy_counts', 'nested_text_truncations', 'object_read_failures',
              'native_environment_verified', 'usage', 'technical_review_completed')}
    result.update(sheets=sheets, opening_layers=sorted(layers), groups=groups, locations=locations,
                  sheet_candidates=candidates, unresolved=failures, cad_launched=False,
                  counts={'native_openings': sum(g['count'] for g in groups if g['origin']=='native_opening'),
                          'block_candidates': sum(g['count'] for g in groups if g['origin']=='block_candidate')},
                  limitations=meta['limitations'] + [
                      'Sheet candidates require native confirmation. Only supplied sheet windows bind locations.',
                      'Block hints may include non-openings. Lines, unrecognized blocks and external references require review.',
                      'Dimensions are raw parameters. Do not treat an opening or extents as finished clear dimensions.'])
    result['inventory_sha256'] = digest(result)
    return result
