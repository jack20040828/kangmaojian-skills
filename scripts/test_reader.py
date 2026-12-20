"""Offline package checks. These do not simulate a successful CAD extraction."""
from pathlib import Path
import ast,hashlib,json,os,subprocess,sys,tempfile
from unittest.mock import patch
import pymupdf

ROOT=Path(__file__).resolve().parents[1]
skill=ROOT/'building-drawing-reader'
manifest=json.loads((ROOT/'sync-manifest.json').read_text('utf8'))['standalone_reader']
assert set(manifest['files'])=={p.relative_to(skill).as_posix() for p in skill.rglob('*') if p.is_file() and '__pycache__' not in p.parts}
assert set(manifest['sha256'])=={n for n in manifest['files'] if n.endswith(('.dll','.exe'))}
for f,h in manifest['sha256'].items():
    assert hashlib.sha256((skill/f).read_bytes()).hexdigest()==h
    assert (skill/'native'/Path(f).with_suffix('.cs').name).is_file()
for f in skill.rglob('*.py'):
    ast.parse(f.read_text('utf8'))
assert 'SaveAs(' not in (skill/'native/LocalCadWriter.cs').read_text('utf8')
scripts=skill/'scripts'
sys.path.insert(0,str(scripts))
import review_env as env
for v in ('23.1','24.0','24.1','24.2','24.3','25.0','25.1','26.0',''):
    row=dict(version=v,path='CAD测试 '+v,key='TArch20V10',product='ACAD-0000:804',plain='default')
    picked=env.select([row],{},True)
    if v in ('24.0','24.1','24.2','24.3'):
        assert picked==row and env.CAD_YEARS[v]==2021+int(v[-1])
    else:assert not picked
a=dict(row,version='24.0',path='A')
b=dict(row,version='24.3',path='B',key='')
assert env.select([a,b],{'cad':'B'},True)==a
assert env.select([a,b],{'cad':'B'},False)==b
assert env.select([a,dict(b,key='TArch20V10')],{'cad':'A'},True)==a
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)/'路径 [A]'; base.mkdir()
    with patch.object(env,'candidates',return_value=([a,b],[],[])),patch.object(env,'word_info',return_value={}):
        assert env.machine({})['cad_year']==2024
        with patch.object(env,'version_at',return_value='25.0'):
            try:env.machine({},manual_cad=str(base))
            except ValueError:pass
            else:raise AssertionError('unsupported version accepted')
    doc=base/'sample.pdf'
    with pymupdf.open() as pdf:
        page=pdf.new_page()
        page.insert_text((100,100),'DEMO-0921')
        pdf.save(doc)
    before=doc.read_bytes()
    def run(verb,*args):
        p=subprocess.run([sys.executable,'-X','utf8','-B',str(scripts/'reader.py'),verb,'--work',str(base/'session'),*args],
                         capture_output=True,env=dict(os.environ,BUILDING_REVIEW_HOME=str(base/'cfg')))
        assert p.returncode==0,(p.stdout,p.stderr)
        return json.loads(p.stdout)['result']
    scan=run('scan',str(doc))['documents'][0]
    assert scan['counts']['pages']==1
    assert run('find','--doc',scan['doc'],'--text','DEMO-0921')['total']==1
    assert before==doc.read_bytes()
print('PASS reader payload, source, version selection, Chinese paths and PDF readback')
