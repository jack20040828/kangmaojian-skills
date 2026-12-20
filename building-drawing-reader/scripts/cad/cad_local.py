"""Local AutoCAD 2021–2024 / Tianzheng bridge. No model calls or remote services.

The program extracts CAD data; it does not infer code compliance or net widths.
All CAD work uses new copies. Queries read the local cache without launching CAD.
"""
import argparse,base64,collections,contextlib,datetime,hashlib,json,math,os,pathlib,re,shutil,sqlite3,subprocess,sys,tempfile,time,zlib
ROOT=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from review_env import cad_paths, cad_identity, CAD_YEARS, HOME as CONFIG_DIR
CORE=cad_paths()[0]/'accoreconsole.exe'
IDENTITY=cad_identity()
GUARD=ROOT/'run_cad_script_safely.py'
VERSION='0.3.0'
INDEX_VERSION = 3
def clean(obj):
 if isinstance(obj,float) and not math.isfinite(obj):return 'NaN' if math.isnan(obj) else ('Infinity' if obj>0 else '-Infinity')
 if isinstance(obj,dict):return {k:clean(v) for k,v in obj.items()}
 if isinstance(obj,list):return [clean(v) for v in obj]
 return obj
def js(obj):return json.dumps(clean(obj),ensure_ascii=False,separators=(',',':'),allow_nan=False)
def save(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def lp(p):return str(p).replace('\\','/')
class DesktopDispatch:
 """Use the live IDispatch names, avoiding this installation's stale type info."""
 methods={'SendCommand'}
 def __init__(self,dispatch):self.dispatch=dispatch
 def invoke(self,name,flags,*args):
  value=self.dispatch.Invoke(self.dispatch.GetIDsOfNames(name),0,flags,True,*args)
  return DesktopDispatch(value) if hasattr(value,'Invoke') else value
 def __getattr__(self,name):
  if name in self.methods:return lambda *args:self.invoke(name,1,*args)
  return self.invoke(name,2)
def matches_version(value):
 release=IDENTITY['cad_release']
 return release in CAD_YEARS and bool(re.match(re.escape(release)+r'(?![0-9])',str(value)))
def active_app():
 import pythoncom,pywintypes
 errors={}
 release=IDENTITY['cad_release']
 if release not in CAD_YEARS:raise RuntimeError('请先检测 AutoCAD 2021–2024')
 for name in ['AutoCAD.Application.'+release,'AutoCAD.Application']:
  try:
   app=DesktopDispatch(pythoncom.GetActiveObject(pywintypes.IID(name)).QueryInterface(pythoncom.IID_IDispatch))
   if not re.match(re.escape(release)+r'(?![0-9])',str(app.Version)) or pathlib.Path(app.FullName).resolve()!=CORE.with_name('acad.exe').resolve():
    raise RuntimeError('当前桌面不是选定的 AutoCAD 版本')
   return app
  except Exception as e:errors[name]=str(e)
 raise RuntimeError('Cannot attach to desktop AutoCAD/Tianzheng. Confirm it is ready, uses this Windows user and a compatible privilege level. '+js(errors))
def doctor():
 d={'version':VERSION,'python':sys.executable,'core_exists':CORE.is_file(),'reader_exists':(ROOT/'LocalCadReader.dll').is_file(),'desktop_connected':False,'cloud_model_calls':False}
 try:
  a=active_app();d['desktop_attached']=True;d['acad_version']=a.Version
  current=a.ActiveDocument;d.update(desktop_connected=True,active_document={'path':current.FullName,'read_only':bool(current.ReadOnly)})
 except Exception as e:d['desktop_error']=str(e)
 return d
def lock_path():
    CONFIG_DIR.mkdir(exist_ok=True,parents=True)
    return CONFIG_DIR/'cad.lock'
@contextlib.contextmanager
def cad_lock():
 import msvcrt
 # Both clients and the previous shared bridge must serialize on the same byte.
 with lock_path().open('a+b') as f:
  if f.tell()==0:f.write(b'0');f.flush()
  f.seek(0)
  end=time.monotonic()+60
  while True:
   try:
    msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
    break
   except OSError as exc:
    if time.monotonic()>=end:
     raise RuntimeError('Another local CAD job is running. No second command was sent.') from exc
    time.sleep(.2)
  try:yield
  finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def staged_asset(name):
 src=ROOT/name
 if not src.is_file():raise FileNotFoundError('Build the supplied CAD assemblies first: '+str(src))
 folder=pathlib.Path(tempfile.gettempdir())/'WBLocalCADAssets'/sha(src)[:16];folder.mkdir(parents=True,exist_ok=True)
 dest=folder/name
 if not dest.exists():shutil.copy2(src,dest)
 if sha(dest)!=sha(src):raise RuntimeError('Temporary CAD assembly is not identical to the supplied reader.')
 if not str(dest).isascii():raise RuntimeError('AutoCAD staging requires an ASCII temporary directory.')
 return dest
def desktop_worker(jobfile):
 job=json.loads(pathlib.Path(jobfile).read_text(encoding='utf-8'));a=active_app()
 if job.get('open_in_native'):
  # The CAD-native command owns opening and closing the working copy. Across
  # COM, only send one command and then wait for a file result.
  current=a.ActiveDocument
  current.SendCommand(job['commands'])
  marker=pathlib.Path(job['marker']);end=time.monotonic()+job['timeout']
  while not marker.exists():
   if time.monotonic()>end:raise TimeoutError('The native desktop read did not finish; check the CAD host before retrying.')
   time.sleep(.25)
  answer=json.loads(marker.read_text(encoding='utf-8-sig'))
  if not answer.get('ok'):raise RuntimeError(answer.get('error','Native desktop read failed.'))
  return {'ok':True}
 raise RuntimeError('Only fixed native jobs are accepted by the internal desktop worker.')

def run_cad(source,stage,host,commands,marker,timeout=180,asset='LocalCadReader.dll'):
 dll=staged_asset(asset)
 script='(command "_NETLOAD" "'+lp(dll)+'")\n'+commands.strip()
 log=stage/'cad.log'
 if host=='core':
  scr=stage/'run.scr';scr.write_text(script+'\nFILEDIA\n1\nCMDDIA\n1\n_QUIT\n_Y\n',encoding='ascii')
  args=[sys.executable,'-B',str(GUARD),'--timeout',str(timeout),'--',str(CORE),'/i',str(source),'/s',str(scr),'/l','zh-CN']
 else:
  job={'drawing':str(source),'commands':script+'\n','marker':str(marker),'timeout':timeout-5}
  if asset=='LocalCadReader.dll':
   native_result=stage/'native_read_result.json';native_job=stage/'native_read_job.json'
   save(native_job,{'drawing':str(source),'output':str(stage),'result':str(native_result)})
   job.update(open_in_native=True,marker=str(native_result),commands='(command "_NETLOAD" "'+lp(dll)+'")\nWBLOCALREADFILE_V2\n'+lp(native_job)+'\n')
  else:
   job.update(open_in_native=True,commands=script.replace('WBLOCALJOB_V2','WBLOCALFILEJOB_V2')+'\n')
  file=stage/'desktop_job.json';save(file,job)
  args=[sys.executable,'-B',str(GUARD),'--timeout',str(timeout),'--',sys.executable,'-B',str(ROOT/'cad_local.py'),'_desktop','--job',str(file)]
 save(stage/'launch.json',{'host':host,'argv':args,'script':script,'security_settings_modified':False})
 with log.open('wb') as stream:
  r=subprocess.run(args,cwd=stage,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout+20)
 if r.returncode or not marker.exists():raise RuntimeError('CAD job did not complete. Inspect '+str(log)+'. No source drawing was saved.')
 return log
def matrix(a,b):return [sum(a[4*i+k]*b[4*k+j] for k in range(4)) for i in range(4) for j in range(4)]
def transform(b,m):
 if not b:return None
 points=[]
 for x in [b[0][0],b[1][0]]:
  for y in [b[0][1],b[1][1]]:
   for z in [b[0][2],b[1][2]]:points.append([sum(m[4*i+j]*v for j,v in enumerate([x,y,z,1])) for i in range(3)])
 return [[min(v[i] for v in points) for i in range(3)],[max(v[i] for v in points) for i in range(3)]]
def plain(o):
 for p in [o.get('properties',{}),o.get('com',{})]:
  for key in ['Text','TextString','Contents','Label']:
   value=p.get(key)
   if isinstance(value,str) and value:return value
 return ''
def readonly_index(cache):
    if any((cache / ('index.sqlite' + suffix)).exists() for suffix in ('-wal', '-journal')):
        raise RuntimeError('Index has pending changes. Finish the previous operation first.')
    return sqlite3.connect((cache.resolve() / 'index.sqlite').as_uri() + '?mode=ro', uri=True)


def native_layouts(records, native):
    """Use Layout.BlockTableRecordId before consulting the recorded scope name."""
    blocks = {str(o['handle']).upper(): o for o in records.values()
              if o.get('rxClass') == 'AcDbBlockTableRecord'}
    layouts = {}
    scopes = {}
    for layout in native.get('layouts') or []:
        handle = str(layout.get('block', '')).upper()
        block = blocks.get(handle)
        if not block or type(layout.get('model')) is not bool or handle in layouts:
            raise RuntimeError('Native layout references a missing or ambiguous block record.')
        space = 'model' if layout['model'] else 'paper'
        layouts[handle] = space
        scope = block.get('scope', '')
        if not scope or scope in scopes:
            raise RuntimeError('Native layouts share a missing or ambiguous scope.')
        scopes[scope] = space
    if layouts and list(layouts.values()).count('model') != 1:
        raise RuntimeError('Native layout list does not identify one model space.')
    return blocks, layouts, scopes


def record_space(record, records, blocks, layouts, scopes):
    current = record
    while True:
        handle = str(current['handle']).upper()
        if handle in blocks:
            if layouts:
                return layouts.get(handle, 'block')
            break
        owner = str(current.get('properties', {}).get('OwnerId', '')).upper()
        previous = records.get(owner)
        if not previous or owner == handle:
            break
        if owner in blocks:
            current = previous
            continue
        # Attribute and vertex owners can be insert or polyline entities. Their
        # native scope is the same as that owner's, plus a child component.
        if not current.get('scope', '').startswith(previous.get('scope', '') + '/'):
            break
        current = previous
    scope = current.get('scope', '').split('/')
    if len(scope) < 2 or scope[0] != 'block':
        return 'block'
    if layouts:
        return scopes.get('/'.join(scope[:2]), 'block')
    name = scope[1].casefold()
    if name == '*model_space':
        return 'model'
    if re.fullmatch(r'\*paper_space[0-9]*', name):
        return 'paper'
    return 'block'


def seal_identity(meta):
    return (meta['source_sha256'], meta['reader_sha256'], meta['host'],
            meta['native_summary_sha256'], meta['database_records'],
            meta['model_entities'], meta['direct_text_occurrences'], meta['text_occurrences'])


def validate_native(records, native, host, *, replay=False):
    # Reader's recordCount excludes records which only carry readError.
    failures = native.get('objectReadFailures')
    if (type(native.get('recordCount')) is not int or type(failures) is not int
            or native['recordCount'] < 0 or failures < 0
            or native['recordCount'] + failures != len(records)
            or failures != sum('readError' in record for record in records.values())):
        raise RuntimeError('Native record totals do not match the extraction summary.')
    if replay and failures:
        raise RuntimeError('Native read errors remain. Reread the drawing with the matching CAD host.')
    process = str(native.get('host_process', '')).casefold()
    expected = 'acad' if host == 'desktop' else 'accoreconsole'
    if host not in ('core','desktop') or process.removesuffix('.exe') != expected:
        raise RuntimeError('Native extraction host does not match the requested CAD host.')


def legacy_records(cache):
    meta = json.loads((cache/'meta.json').read_text(encoding='utf8'))
    digest = hashlib.sha256()
    with contextlib.closing(readonly_index(cache)) as db:
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Native records cannot be recovered from a damaged index.')
        for handle, raw, scope, kind, dxf, layer, text in db.execute(
                'SELECT handle,raw,scope,type,dxf,layer,text FROM entities ORDER BY rowid'):
            record = json.loads(zlib.decompress(raw))
            digest.update(raw)
            if (handle, scope, kind, dxf, layer, text) != (
                    record.get('handle'), record.get('scope',''), record.get('rxClass',''),
                    record.get('dxfName',''), record.get('properties',{}).get('Layer',''), plain(record)):
                raise RuntimeError('Native record does not match its database row.')
            yield record
    if meta.get('native_records_sha256') and digest.hexdigest() != meta['native_records_sha256']:
        raise RuntimeError('Native record content changed. Reread the source.')


def create_index(stage, dest, source, source_hash, host, *, legacy=None):
    native_file = (legacy / 'native_summary.json') if legacy else (stage / 'summary.json')
    native_bytes = native_file.read_bytes()
    native = json.loads(native_bytes.decode('utf-8-sig'))
    if not matches_version(native.get('acad_version')):
        raise RuntimeError('实际 CAD 版本与环境检测不一致，请重新检测')
    records = {}
    if legacy:
        old = json.loads((legacy/'meta.json').read_text(encoding='utf8'))
        if (old.get('cad_identity') != IDENTITY or old.get('host') != host or old.get('source_sha256') != source_hash
                or old.get('reader_sha256') != sha(ROOT/'LocalCadReader.dll')
                or old.get('acad_version') != native.get('acad_version')
                or old.get('layouts', []) != native.get('layouts', [])
                or (old.get('native_summary_sha256') and
                    old['native_summary_sha256'] != hashlib.sha256(native_bytes).hexdigest())):
            raise RuntimeError('Old CAD cache and requested drawing, host or reader disagree.')
        if old.get('index_schema_version') == INDEX_VERSION:
            check_meta(old)
        rows = legacy_records(legacy)
    else:
        def extracted_records():
            with (stage / 'objects.jsonl').open(encoding='utf-8-sig') as stream:
                for line in stream:
                    yield json.loads(line)
        rows = extracted_records()
    for record in rows:
        handle = str(record['handle']).upper()
        if not handle or handle in records:
            raise RuntimeError('Native extraction has a blank or duplicate record handle.')
        records[handle] = record
    validate_native(records, native, host, replay=legacy is not None)
    blocks, layouts, scopes = native_layouts(records, native)
    layout_scopes = {blocks[str(entry['block']).upper()]['scope']: entry['name']
                     for entry in native.get('layouts', [])}
    if len(set(layout_scopes.values())) != len(layout_scopes):
        raise RuntimeError('Native layout names are ambiguous.')
    counts, custom, proxy = (collections.Counter() for _ in range(3))
    xref, inserts, trunc = [], [], []
    definitions = collections.defaultdict(list)
    for record in records.values():
        if record.get('isEntity'):
            owner = str(record.get('properties', {}).get('OwnerId', '')).upper()
            definitions[owner].append(record)

    def coordinates(bounds):
        return [bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1]] if bounds else [None] * 4

    with contextlib.closing(sqlite3.connect(dest / 'index.sqlite')) as db, db:
        db.executescript('''
            CREATE TABLE entities(handle TEXT PRIMARY KEY,scope TEXT,type TEXT,dxf TEXT,layer TEXT,text TEXT,
                x0 REAL,y0 REAL,x1 REAL,y1 REAL,is_entity INTEGER,is_proxy INTEGER,raw BLOB,space TEXT);
            CREATE TABLE texts(id TEXT PRIMARY KEY,handle TEXT,instance TEXT,scope TEXT,text TEXT,
                x0 REAL,y0 REAL,x1 REAL,y1 REAL,space TEXT);
            CREATE TABLE cache_identity(source_sha TEXT,reader_sha TEXT,host TEXT,native_sha TEXT,
                native_count INTEGER,model_count INTEGER,direct_text_count INTEGER,text_count INTEGER);
            CREATE INDEX entity_scope ON entities(scope);
            CREATE INDEX text_scope ON texts(scope);
            CREATE INDEX model_records ON entities(space,is_entity);
            CREATE INDEX text_space ON texts(space);
        ''')
        db.execute(f'PRAGMA user_version = {INDEX_VERSION}')

        def add_text(key, handle, instance, scope, text, bounds, space):
            db.execute('INSERT INTO texts VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (key, handle, instance, scope, text, *bounds, space))

        direct_text = 0
        raw_digest = hashlib.sha256()
        for record in records.values():
            handle, scope = record['handle'], record.get('scope', '')
            props = record.get('properties', {})
            kind = record.get('rxClass', '')
            is_entity, is_proxy = bool(record.get('isEntity')), bool(record.get('isProxy'))
            text = plain(record)
            bounds = coordinates(props.get('GeometricExtents'))
            space = record_space(record, records, blocks, layouts, scopes)
            owner = str(props.get('OwnerId', '')).upper()
            raw = zlib.compress(js(record).encode('utf-8'))
            raw_digest.update(raw)
            db.execute('INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (handle, scope, kind, record.get('dxfName',''), props.get('Layer',''), text,
                        *bounds, is_entity, is_proxy, raw, space))
            if space == 'model' and is_entity and (owner in layouts or scope.count('/') == 1):
                counts[kind] += 1
            if is_entity and not kind.startswith('AcDb'):
                custom[kind] += 1
            if is_proxy:
                proxy['graphical' if is_entity else 'non_graphical'] += 1
            if kind == 'AcDbBlockTableRecord' and props.get('IsFromExternalReference'):
                xref.append({'handle': handle, 'name': props.get('Name'), 'path': props.get('PathName'),
                             'status': props.get('XrefStatus')})
            if space == 'block':
                continue
            if text:
                add_text(handle, handle, None, scope, text, bounds, space)
                direct_text += 1
            for i, fragment in enumerate(record.get('displayText', [])):
                add_text(handle + f'#display:{i}', handle, None, scope, fragment['text'],
                         coordinates(fragment.get('bounds')), space)
                direct_text += 1
            if kind == 'AcDbBlockReference':
                inserts.append((record, scope, space))

        def walk(ref, base, path, scope, space, visited):
            props = ref.get('properties', {})
            block = str(props.get('BlockTableRecord', '')).upper()
            placement = props.get('BlockTransform')
            if not placement or len(placement) != 16:
                return
            if block in visited or len(path) > 12:
                trunc.append(path)
                return
            combined = matrix(base, placement) if base else placement
            for child in definitions.get(block, []):
                chain = path + [child['handle']]
                text = plain(child)
                if text:
                    bounds = transform(child.get('properties', {}).get('GeometricExtents'), combined)
                    add_text('/'.join(chain), child['handle'], path[0], scope, text, coordinates(bounds), space)
                if child.get('rxClass') == 'AcDbBlockReference':
                    walk(child, combined, chain, scope, space, visited | {block})

        for ref, scope, space in inserts:
            walk(ref, None, [ref['handle']], scope, space, set())
        ntext = db.execute('SELECT count(*) FROM texts').fetchone()[0]
        if ntext < direct_text:
            raise RuntimeError('The index is missing directly readable native text.')

        custom_entities = [r for r in records.values() if r.get('isEntity')
                           and not r.get('rxClass', '').startswith('AcDb')]
        openings = [r for r in custom_entities if r.get('dxfName') == 'TCH_OPENING']
        missing_openings = [r['handle'] for r in openings
                            if any(k not in r.get('com', {}) for k in ('Label','Width','Height','WinSill'))]
        blockers = []
        if proxy.get('graphical'):
            blockers.append('Graphical proxies require the matching object host/enabler.')
        if custom_entities and host == 'core':
            blockers.append('Custom objects exist; desktop extraction is required for their business properties.')
        if missing_openings:
            blockers.append('Some Tianzheng opening properties could not be read.')
        if native.get('objectReadFailures'):
            blockers.append('Some database objects could not be read.')
        if xref:
            blockers.append('External references require separate source/version verification; this index alone is not whole-project coverage.')
        if any(f.get('unresolved') for f in native.get('fonts', [])):
            blockers.append('Unresolved fonts require visual verification in the matching native host.')
        if trunc:
            blockers.append('Some nested references were truncated. Verify these placements in CAD.')
        if legacy:
            blockers.append('Replayed records describe the previous extraction. Verify the current native environment before relying on them.')
        if host == 'desktop':
            blockers.append('A desktop process does not certify loaded Tianzheng modules. Verify the active profile and required fields.')
        blockers.append('Layer visibility, display and measurements require native drawing checks. A search miss does not prove absence.')
        meta = {
            'cad_identity': IDENTITY, 'tool_version': VERSION, 'index_schema_version': INDEX_VERSION, 'source': str(source),
            'source_sha256': source_hash, 'reader_sha256': sha(ROOT/'LocalCadReader.dll'),
            'host': host, 'acad_version': native.get('acad_version'), 'cache': str(dest),
            'native_summary_sha256': hashlib.sha256(native_bytes).hexdigest(),
            'native_records_sha256': raw_digest.hexdigest(), 'layout_scopes': layout_scopes,
            'host_process': native['host_process'], 'native_environment_verified': False,
            'replayed_records': bool(legacy), 'usage': 'locate_only',
            'database_records': len(records), 'model_entities': sum(counts.values()), 'model_types': dict(counts),
            'direct_text_occurrences': direct_text, 'text_occurrences': ntext, 'custom_entities': dict(custom),
            'proxy_counts': dict(proxy), 'tianzheng_openings': len(openings),
            'tianzheng_openings_missing_fields': missing_openings, 'layouts': native.get('layouts', []),
            'external_references': xref, 'unresolved_fonts': [f for f in native.get('fonts', []) if f.get('unresolved')],
            'nested_text_truncations': trunc, 'object_read_failures': native.get('objectReadFailures'),
            'limitations': blockers, 'technical_review_completed': False, 'source_unchanged': True,
            'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
            'units': native.get('database', {}).get('Insunits'),
            'tianzheng_unlabeled_openings': sum(not str(o.get('com', {}).get('Label') or '').strip() for o in openings),
            'custom_property_error_count': sum(len(o.get('comErrors', {})) for o in custom_entities),
            'geometry_extent_error_count': sum('GeometricExtents' in o.get('propertyErrors',{})
                                              for o in records.values() if o.get('isEntity')),
            'display_text_fragments': sum(len(o.get('displayText',[])) for o in records.values()),
        }
        db.execute('INSERT INTO cache_identity VALUES(?,?,?,?,?,?,?,?)', seal_identity(meta))

    (dest/'native_summary.json').write_bytes(native_bytes)
    for name in ('cad.log', 'launch.json'):
        path = (legacy if legacy else stage) / name
        if path.is_file():
            shutil.copy2(path, dest / name)
    meta['index_sha256'] = sha(dest/'index.sqlite')
    if stage and (stage/'launch.json').is_file():
        launch = json.loads((stage/'launch.json').read_text(encoding='utf-8-sig'))
        if 'display_fonts' in launch:
            meta.update(display_fonts=launch['display_fonts'], startup_font_styles=launch.get('startup_font_styles',native.get('fonts', [])),
                        desktop_profile=launch.get('profile'), private_shx=launch.get('private_shx'))
    if legacy and 'display_fonts' in old:
        meta.update(display_fonts=old['display_fonts'], startup_font_styles=old.get('startup_font_styles', []),
                    desktop_profile=old.get('desktop_profile'))
    return coverage(dest, meta)


def metadata_digest(meta):
    # Cache paths and transient status are not evidence identity.
    excluded = {'cache', 'cache_hit', 'meta_sha256', 'next_action', 'core_cache', 'desktop_unavailable'}
    fields = {k: v for k, v in meta.items() if k not in excluded}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def check_meta(meta):
    if meta.get('cad_identity') != IDENTITY or IDENTITY!=cad_identity():
        raise RuntimeError('CAD 版本、路径或配置已变，请在新读图目录重新清点')
    if meta.get('meta_sha256') != metadata_digest(meta):
        raise RuntimeError('CAD index metadata changed. Rebuild from the original drawing.')


def validate_index(cache, meta, reader_hash):
    if meta.get('index_schema_version') != INDEX_VERSION or meta.get('reader_sha256') != reader_hash:
        raise RuntimeError('Old CAD index or reader version. Run read on the same source and cache root before using it.')
    check_meta(meta)
    if sha(cache/'native_summary.json') != meta.get('native_summary_sha256'):
        raise RuntimeError('CAD index native summary does not match its sealed version.')
    if (sha(cache/'index.sqlite') != meta.get('index_sha256')
            or sha(cache/'field_gaps.json') != meta.get('field_gaps_sha256')):
        raise RuntimeError('CAD index is incomplete or damaged. Run read again.')
    with contextlib.closing(readonly_index(cache)) as db:
        if (db.execute('PRAGMA user_version').fetchone()[0] != INDEX_VERSION
                or db.execute('SELECT * FROM cache_identity').fetchall() != [seal_identity(meta)]
                or db.execute('SELECT count(*) FROM entities').fetchone()[0] != meta['database_records']
                or db.execute('SELECT count(*) FROM texts').fetchone()[0] != meta['text_occurrences']
                or meta['direct_text_occurrences'] > meta['text_occurrences']):
            raise RuntimeError('CAD index is incomplete or does not match its seal. Run read again.')


def load_cache(cache):
    cache = cache.resolve()
    meta = json.loads((cache/'meta.json').read_text(encoding='utf-8'))
    source = pathlib.Path(meta['source'])
    if not source.is_file() or sha(source) != meta['source_sha256']:
        raise RuntimeError('The source is missing or has changed. Read the current drawing again; old coordinates must not be reused.')
    validate_index(cache, meta, sha(ROOT/'LocalCadReader.dll'))
    return cache, meta


def coverage(cache,meta):
 db=readonly_index(cache);missing=[];counts=collections.Counter()
 for handle,raw in db.execute("SELECT handle,raw FROM entities WHERE space='model' AND type IN ('TDbMText','TDbDimension2','TDbRadiusDim')"):
  o=json.loads(zlib.decompress(raw));kind=o['rxClass'];reasons=[]
  if not plain(o).strip() and not o.get('displayText'):
   key='mtext_without_extracted_text' if kind=='TDbMText' else 'dimensions_without_extracted_label';counts[key]+=1;reasons.append(key)
  if kind in ['TDbDimension2','TDbRadiusDim'] and not isinstance(o.get('properties',{}).get('Measurement'),(int,float)):
   counts['custom_dimensions_without_geometric_measurement']+=1;reasons.append('geometric measurement not available; displayed text is not a measured net size')
  if reasons:missing.append({'handle':handle,'type':kind,'scope':o['scope'],'reasons':reasons,'bounds':o.get('properties',{}).get('GeometricExtents')})
 db.close();meta['coverage_schema_version']=1;meta['field_coverage_gaps']=dict(counts);meta['unit_confirmation_required']=meta.get('units') in [None,'Undefined','Unitless',0]
 if missing:
  message='Some Tianzheng text/dimension fields remain unread; use native views and object-specific measurements. See field_gaps.json.'
  if message not in meta['limitations']:meta['limitations'].append(message)
 save(cache/'field_gaps.json',missing)
 meta['field_gaps_sha256']=sha(cache/'field_gaps.json')
 meta['meta_sha256']=metadata_digest(meta)
 save(cache/'meta.json',meta);return meta
def publish_index(cache_root, prefix, source, source_hash, host, stage=None, *, legacy=None):
    cache_root = pathlib.Path(cache_root).resolve(strict=True)
    source = pathlib.Path(source).resolve(strict=True)
    # A failed build never looks like a cache hit, and never replaces old proof.
    with tempfile.TemporaryDirectory(prefix='.cad-index-', dir=cache_root) as temporary:
        scratch = pathlib.Path(temporary)
        ready = scratch / 'ready'
        ready.mkdir()
        meta = create_index(stage, ready, source, source_hash, host, legacy=legacy)
        validate_index(ready, meta, sha(ROOT/'LocalCadReader.dll'))
        if sha(source) != source_hash:
            raise RuntimeError('Original source changed during index construction. Discard this result.')
        final = cache_root / (prefix + '_i' + str(INDEX_VERSION) + '_' + scratch.name.split('-')[-1])
        meta.update(cache=str(final), cache_hit=False,
                    index_origin='native_records' if legacy else 'native_host')
        meta['meta_sha256'] = metadata_digest(meta)
        save(ready/'meta.json', meta)
        if not ready.resolve().is_relative_to(cache_root) or final.resolve().parent != cache_root:
            raise ValueError('Index paths left the approved cache root.')
        ready.rename(final)
        return meta


def find_index(source, fingerprint, reader_hash, host, cache_root):
    source = pathlib.Path(source).resolve(strict=True)
    cache_root = pathlib.Path(cache_root).resolve()
    prefix = fingerprint[:20] + '_' + reader_hash[:10] + '_' + host
    candidates = sorted(cache_root.glob(prefix + '*/meta.json'),
                        key=lambda path: (path.stat().st_mtime_ns, path.parent.name), reverse=True)
    native = []
    reasons = []
    for path in candidates:
        try:
            meta = json.loads(path.read_text(encoding='utf-8'))
            if (pathlib.Path(meta['source']).resolve() != source or meta['source_sha256'] != fingerprint
                    or meta.get('reader_sha256') != reader_hash or meta['host'] != host):
                continue
            version = meta.get('index_schema_version')
            if version in (None, 2):
                if 'meta_sha256' in meta or 'index_sha256' in meta:
                    raise RuntimeError('Sealed CAD index has lost its version.')
                native.append(path.parent)
                continue
            if version != INDEX_VERSION:
                reasons.append('Existing cache uses an unsupported index version.')
                continue
            try:
                validate_index(path.parent, meta, reader_hash)
            except (OSError, RuntimeError, KeyError, sqlite3.DatabaseError):
                if sha(path.parent/'native_summary.json') == meta.get('native_summary_sha256'):
                    native.append(path.parent)
                raise
            return dict(meta, cache=str(path.parent), cache_hit=True), reasons
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.DatabaseError) as error:
            reasons.append(str(error))
    for old_cache in native:
        try:
            return publish_index(cache_root, prefix, source, fingerprint, host, legacy=old_cache), reasons
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.DatabaseError, zlib.error) as error:
            reasons.append(str(error))
    return None, reasons


def read_drawing(source, host, cache_root, refresh=False):
    if not CORE.is_file() or cad_identity()!=IDENTITY:
        raise ValueError('未检测到可用的 AutoCAD 2021–2024 核心控制台，先重新检查环境，或使用 PDF。')
    source = source.resolve()
    if source.suffix.lower() != '.dwg':
        raise ValueError('This version accepts DWG. Other file formats are not silently converted.')
    fingerprint, reader_hash = sha(source), sha(ROOT/'LocalCadReader.dll')
    cache_root = cache_root.resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    if host == 'auto':
        if not refresh:
            cached, _ = find_index(source, fingerprint, reader_hash, 'desktop', cache_root)
            if cached:
                return cached
        core = read_drawing(source, 'core', cache_root, refresh)
        if core['custom_entities'] or core['proxy_counts'].get('graphical'):
            try:
                active_app()
                desktop = read_drawing(source, 'desktop', cache_root, refresh)
            except Exception as error:
                core['desktop_unavailable'] = str(error)
                return core
            desktop['core_cache'] = core['cache']
            return desktop
        return core
    rejected = []
    if not refresh:
        cached, rejected = find_index(source, fingerprint, reader_hash, host, cache_root)
        if cached:
            return cached
    prefix = fingerprint[:20] + '_' + reader_hash[:10] + '_' + host
    stage = pathlib.Path(tempfile.mkdtemp(prefix='WBLocalCAD_'))
    working_copy = stage/'input.dwg'
    shutil.copy2(source, working_copy)
    if sha(working_copy) != fingerprint:
        raise RuntimeError('The read-only working copy does not match the source version.')
    try:
        with cad_lock():
            run_cad(working_copy, stage, host, 'WBLOCALSCAN_V2\n'+lp(stage)+'\n', stage/'SCAN_COMPLETE.txt')
    except RuntimeError as error:
        if rejected:
            raise RuntimeError('Existing CAD index could not be used: ' + ' | '.join(dict.fromkeys(rejected))
                               + '. Native reread failed: ' + str(error)) from error
        raise
    if sha(source) != fingerprint:
        raise RuntimeError('Original source changed during extraction; discard this result.')
    meta = publish_index(cache_root, prefix, source, fingerprint, host, stage)
    # Only the private working directory made by this scan can be discarded.
    if stage.name.startswith('WBLocalCAD_') and stage.resolve().parent == pathlib.Path(tempfile.gettempdir()).resolve():
        shutil.rmtree(stage, ignore_errors=True)
    if (meta['custom_entities'] or meta['proxy_counts'].get('graphical')) and host == 'core':
        meta['next_action'] = ('Read the same source with --host desktop when the matching Tianzheng host '
                               'is ready; use native views for unreadable objects.')
    return meta


QUERY_OPTIONS = {'text': None, 'type': None, 'layer': None, 'handle': None, 'window': None,
                 'scope': 'model', 'layout': None, 'detail': False, 'limit': 20,
                 'max_chars': 800, 'cursor': None}


@contextlib.contextmanager
def query_session(cache):
    cache, meta = load_cache(pathlib.Path(cache))
    # Keep each batch on one SQLite snapshot and validate the source at both ends.
    source = pathlib.Path(meta['source'])
    with contextlib.closing(readonly_index(cache)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        yield db, meta
    if (sha(source) != meta['source_sha256'] or sha(ROOT/'LocalCadReader.dll') != meta['reader_sha256']
            or sha(cache/'index.sqlite') != meta['index_sha256']
            or sha(cache/'field_gaps.json') != meta['field_gaps_sha256']
            or sha(cache/'native_summary.json') != meta['native_summary_sha256']
            or json.loads((cache/'meta.json').read_text(encoding='utf-8')) != meta):
        raise RuntimeError('Source or reader changed during this query. Discard all results.')


def layout_name(scope, meta):
    return meta['layout_scopes'].get(scope.rsplit('/', 1)[0] if scope.endswith(
        ('/attribute', '/vertex')) else scope)


def cursor_token(identity, last):
    digest = hashlib.sha256(js([identity, last]).encode()).hexdigest()
    return base64.urlsafe_b64encode(js([last, digest]).encode()).decode()


def continue_after(token, identity):
    try:
        last, _ = json.loads(base64.urlsafe_b64decode(token))
        if isinstance(last, str) and token == cursor_token(identity, last):
            return last
    except (ValueError, TypeError):
        pass
    raise ValueError('Invalid cursor or changed source, reader, index or query conditions.')


def query_options(request):
    unknown = set(request) - QUERY_OPTIONS.keys()
    if unknown:
        raise ValueError('Unknown query options: ' + ', '.join(sorted(unknown)))
    options = {**QUERY_OPTIONS, **request}
    for key in ('text', 'type', 'layer', 'handle', 'layout', 'cursor'):
        value = options[key]
        if value is not None and (not isinstance(value, str) or (not value and key != 'text')):
            raise ValueError('Invalid query value: ' + key)
    if options['scope'] not in ('model', 'paper', 'all') or type(options['detail']) is not bool:
        raise ValueError('Invalid scope or detail.')
    for key, maximum in [('limit', 200), ('max_chars', 200000)]:
        if type(options[key]) != int or not 1 <= options[key] <= maximum:
            raise ValueError(f'{key} must be 1..{maximum}')
    if options['window'] is not None:
        bounds = options['window']
        if not valid_window(bounds):
            raise ValueError('Window must be finite xmin ymin xmax ymax.')
        options['window'] = [float(v) for v in bounds]
    return options


def valid_window(bounds):
    return (isinstance(bounds, list) and len(bounds) == 4
            and all(type(v) in (float, int) and math.isfinite(v) for v in bounds)
            and bounds[0] < bounds[2] and bounds[1] < bounds[3])


def query_conditions(meta, args):
    # The same filters are used for a bounded page and its unlocatable complement.
    terms, values = [], []
    if args.text is not None:
        table, key = 'texts', 'id'
        terms.append("text LIKE ? ESCAPE '\\'")
        values.append('%' + args.text.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%')
        if args.type:
            terms.append('handle IN (SELECT handle FROM entities WHERE type=? OR dxf=?)')
            values.extend([args.type, args.type])
        if args.layer:
            terms.append('handle IN (SELECT handle FROM entities WHERE layer=?)')
            values.append(args.layer)
    else:
        table, key = 'entities', 'handle'
        terms.append('is_entity=1')
        if args.type:
            terms.append('(type=? OR dxf=?)')
            values.extend([args.type, args.type])
        if args.layer:
            terms.append('layer=?')
            values.append(args.layer)
    if args.handle:
        terms.append('handle=?')
        values.append(args.handle.upper())
    if args.scope != 'all':
        terms.append('space=?')
        values.append(args.scope)
    if args.layout:
        scope = next((s for s, name in meta['layout_scopes'].items() if name == args.layout), None)
        if not scope:
            raise ValueError('Unknown native layout: ' + args.layout)
        wanted = next('model' if row['model'] else 'paper' for row in meta['layouts']
                      if row['name'] == args.layout)
        if args.scope not in ('all', wanted):
            raise ValueError('Layout and scope disagree. Use --scope paper or --scope all for paper layouts.')
        terms.append("space=? AND (scope=? OR substr(scope,1,length(?)+1)=?||'/')")
        values.extend([wanted, scope, scope, scope])
    return table, key, ' FROM ' + table + ' WHERE ' + ' AND '.join(terms), values


# A point and a line are valid bounds. Missing, nonnumeric or inverted boxes are not.
POSITIONED = '(' + ' AND '.join(
    [f"typeof({c}) IN ('real','integer') AND abs(CAST({c} AS REAL)) < 1e308" for c in ('x0','y0','x1','y1')]
    + ["x0<=x1", "y0<=y1"]) + ')'


def query_page(db, meta, request):
    options = query_options(request)
    cursor = options.pop('cursor')
    identity = [meta['meta_sha256'], options]
    after = continue_after(cursor, identity) if cursor is not None else None
    args = argparse.Namespace(**options)
    table, key, where, values = query_conditions(meta, args)
    unknown = db.execute("SELECT count(*)" + where + " AND NOT " + POSITIONED, values).fetchone()[0]
    if args.window:
        where += ' AND ' + POSITIONED + ' AND x1>=? AND y1>=? AND x0<=? AND y0<=?'
        values.extend(args.window)
    if after is None:
        available = total = db.execute('SELECT count(*)' + where, values).fetchone()[0]
    else:
        counts = f'SELECT count(*), count(CASE WHEN {key}>? THEN 1 END), count(CASE WHEN {key}=? THEN 1 END)'
        total, available, anchors = db.execute(counts + where, [after, after, *values]).fetchone()
        if anchors != 1 or available == 0 or (total - available) % args.limit:
            raise ValueError('Cursor must identify the final item of a preceding page.')
        where += ' AND ' + key + '>?'
        values.append(after)
    sql = 'SELECT *' + where + ' ORDER BY ' + key + ' LIMIT ?'
    rows = db.execute(sql, values + [args.limit]).fetchall()
    remaining = available - len(rows)
    more = remaining > 0
    items = []
    for row in rows:
        item = dict(row)
        if table == 'entities':
            raw = json.loads(zlib.decompress(item.pop('raw')))
            props = raw.get('properties', {})
            item['geometry'] = {k: props[k] for k in (
                'Position','StartPoint','EndPoint','Center','Radius','Height','Rotation','Measurement',
                'DimensionText','TextPosition','Dimlfac','BlockTableRecord','BlockTransform','ScaleFactors'
            ) if k in props}
            if raw.get('com'):
                item['custom_properties'] = raw['com']
            if raw.get('displayText'):
                item['display_text'] = raw['displayText'][:20]
                item['display_text_truncated'] = len(raw['displayText']) > 20
            if raw.get('comErrors'):
                item['custom_property_errors'] = raw['comErrors']
            if args.detail:
                item['native_record'] = raw
        item['layout'] = layout_name(item['scope'], meta) if item['space'] != 'block' else None
        item['coordinate_context'] = ('world' if item['space'] in ('model', 'paper')
                                      else 'block definition; requires placement transform')
        if isinstance(item.get('text'), str):
            item['text_length'] = len(item['text'])
            item['text_truncated'] = len(item['text']) > args.max_chars
            item['text'] = item['text'][:args.max_chars]
        items.append(item)
    return {'source_sha256': meta['source_sha256'], 'total': total, 'returned': len(items),
            'unlocated': unknown, 'window_membership_uncertain': bool(args.window and unknown),
            'exact_window_count': total if args.window and not unknown else None,
            'remaining': remaining,
            'truncated': more, 'next_cursor': cursor_token(identity, items[-1][key]) if more else None,
            'items': items, 'cad_launched': False, 'usage': meta['usage'], 'host': meta['host'],
            'limitations': meta['limitations'], 'technical_review_completed': False}


def query(args):
    request = {k: getattr(args, k, default) for k, default in QUERY_OPTIONS.items()}
    with query_session(args.cache) as (db, meta):
        return query_page(db, meta, request)


def batch(cache, request):
    if not isinstance(request, dict) or set(request) != {'queries'} or not isinstance(request['queries'], list) or not request['queries']:
        raise ValueError('Supply an object with a nonempty queries list.')
    ids, results = set(), []
    with query_session(cache) as (db, meta):
        for entry in request['queries']:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id'].strip() or entry['id'] in ids:
                raise ValueError('Every query needs a unique nonempty id.')
            ids.add(entry['id'])
            result = query_page(db, meta, {k: v for k, v in entry.items() if k != 'id'})
            results.append(dict(id=entry['id'], **result))
    return {'source_sha256': meta['source_sha256'], 'results': results, 'cad_launched': False}


def inventory(cache, request=None):
    from cad_inventory import inspect_inventory
    with query_session(cache) as (db, meta):
        return inspect_inventory(db, meta, {} if request is None else request)


def inventory_result(args):
    request = json.loads(args.input.read_text(encoding='utf-8-sig')) if args.input else {}
    result = inventory(args.cache, request)
    if not args.output:
        return result
    target = args.output.resolve()
    if (target.suffix.lower() != '.json' or target.is_relative_to(args.cache.resolve())
            or target == pathlib.Path(result['source']).resolve() or target.exists()):
        raise ValueError('Choose a new JSON file outside the source index.')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = pathlib.Path(tmp)/'ready.json'
        staged.write_text(js(result), encoding='utf8')
        if os.name == 'nt':
            staged.rename(target)  # Windows refuses to replace an existing target.
        else:
            os.link(staged, target)
    return {'output': str(target), 'source_sha256': result['source_sha256'],
            'inventory_sha256': result['inventory_sha256'], 'technical_review_completed': False,
            **{k: len(result[k]) for k in ('locations','groups','sheets','sheet_candidates')}}
def finite_list(a,n):return isinstance(a,list) and len(a)==n and all(isinstance(v,(int,float)) and math.isfinite(v) for v in a)
def writer_job(source,host,job):
 if job.get('operation')!='preview':raise ValueError('This reader only creates preview images.')
 stage=pathlib.Path(tempfile.mkdtemp(prefix='WBLocalCAD_'));copy=stage/'input.dwg';shutil.copy2(source,copy)
 result=stage/'writer_result.json';job.update(drawing=str(copy),result=str(result),output=str(stage/'preview.png'))
 file=stage/'writer_job.json';save(file,job)
 commands='WBLOCALJOB_V2\n'+lp(file)
 with cad_lock():run_cad(copy,stage,host,commands,result,asset='LocalCadWriter.dll')
 answer=json.loads(result.read_text(encoding='utf-8-sig'))
 if not answer.get('ok'):raise RuntimeError('CAD validation rejected the change: '+answer.get('error','unknown error'))
 return stage,answer
def preview(cache,window,output):
 _,meta=load_cache(cache)
 if output.exists():raise ValueError('Preview output exists; choose a new filename.')
 if not finite_list(window,4) or window[2]<=window[0] or window[3]<=window[1]:raise ValueError('Invalid WCS window.')
 stage,result=writer_job(pathlib.Path(meta['source']),meta['host'],{'operation':'preview','window':window})
 if sha(pathlib.Path(meta['source']))!=meta['source_sha256']:raise RuntimeError('Source changed during preview.')
 from PIL import Image
 with Image.open(result['output']) as im:
  if all(lo==hi for lo,hi in im.convert('RGB').getextrema()):raise RuntimeError('The native PNG is blank. Check the window, fonts and visible layers; this is not evidence that an object is absent.')
 output.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(result['output'],output);result.update(output=str(output.resolve()),source_unchanged=True);return result
def main():
 p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='command',required=True)
 s.add_parser('doctor')
 r=s.add_parser('read');r.add_argument('source',type=pathlib.Path);r.add_argument('--host',choices=['auto','core','desktop'],default='auto');r.add_argument('--cache-root',type=pathlib.Path,default=pathlib.Path(tempfile.gettempdir())/'BuildingReaderCache');r.add_argument('--refresh',action='store_true')
 q=s.add_parser('query');q.add_argument('cache',type=pathlib.Path);q.add_argument('--text');q.add_argument('--handle');q.add_argument('--type');q.add_argument('--layer');q.add_argument('--scope',choices=['model','paper','all'],default='model');q.add_argument('--window',type=float,nargs=4);q.add_argument('--detail',action='store_true');q.add_argument('--limit',type=int,default=20);q.add_argument('--max-chars',type=int,default=800)
 q.add_argument('--layout');q.add_argument('--cursor')
 b=s.add_parser('batch');b.add_argument('cache',type=pathlib.Path);b.add_argument('--input',type=pathlib.Path,required=True)
 i=s.add_parser('inventory');i.add_argument('cache',type=pathlib.Path);i.add_argument('--input',type=pathlib.Path);i.add_argument('--output',type=pathlib.Path)
 v=s.add_parser('preview');v.add_argument('cache',type=pathlib.Path);v.add_argument('--window',type=float,nargs=4,required=True);v.add_argument('--output',type=pathlib.Path,required=True)
 d=s.add_parser('_desktop');d.add_argument('--job',required=True)
 a=p.parse_args()
 try:
  if a.command=='doctor':result=doctor()
  elif a.command=='read':result=read_drawing(a.source,a.host,a.cache_root,a.refresh)
  elif a.command=='query':
   if not 1<=a.limit<=200:p.error('--limit must be 1..200')
   if not 1<=a.max_chars<=200000:p.error('--max-chars must be 1..200000')
   result=query(a)
  elif a.command=='batch':result=batch(a.cache,json.loads(a.input.read_text(encoding='utf-8-sig')))
  elif a.command=='inventory':result=inventory_result(a)
  elif a.command=='preview':result=preview(a.cache,a.window,a.output)
  else:result=desktop_worker(a.job)
  print(js({'ok':True,'result':result}));return 0
 except Exception as e:print(js({'ok':False,'error':type(e).__name__,'message':str(e)}));return 2
if __name__=='__main__':raise SystemExit(main())
