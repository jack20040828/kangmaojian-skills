"""Rebuild our x64 Windows components. The CAD SDK stays outside the repository."""
import os, subprocess, hashlib, urllib.request, zipfile, tempfile, sys
from pathlib import Path
root = Path(__file__).resolve().parent / "building-drawing-reader"
src, dest = root / "native", root / "scripts"
win = Path(os.environ['WINDIR'])
clr = win / 'Microsoft.NET/Framework64/v4.0.30319'
deps = {
    'autocad.net':'8470e433ba8e0aa9f7baa7b1c1317e64efb6542c6ca3d8f58c1699a8d3dea07d',
    'autocad.net.core':'b9d5eb6fdb3bb61d03d99be52af85108f65171439bd91098716618c52703e526',
    'autocad.net.model':'0853021823c038f88cd0055910150ffa951bf4e5ada810f8469c08e8bff66408',
}
def compile_unit(stem, refs, output):
    subprocess.run([str(clr/'csc.exe'),'/nologo','/utf8output','/codepage:65001',
        '/target:'+('exe' if output.suffix=='.exe' else 'library'),'/out:'+str(output),
        '/reference:System.Web.Extensions.dll',*('/reference:'+str(f) for f in refs),
        str(src/(stem+'.cs'))],check=True)
with tempfile.TemporaryDirectory() as tmp:
    refs = []
    for pkg, checksum in deps.items():
        archive = Path(sys.argv[1] if len(sys.argv)>1 else tmp)/(pkg+'.nupkg')
        if not archive.exists():
            urllib.request.urlretrieve('https://api.nuget.org/v3-flatcontainer/'+pkg+'/24.0.0/'+pkg+'.24.0.0.nupkg', archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=checksum:
            raise ValueError('Unexpected NuGet package: '+pkg)
        with zipfile.ZipFile(archive) as z:
            for name in ('AcCoreMgd.dll','AcDbMgd.dll','AcMgd.dll'):
                member='lib/net47/'+name
                if member in z.namelist():
                    ref=Path(tmp)/name
                    ref.write_bytes(z.read(member))
                    refs.append(ref)
    if len(refs)!=3:raise ValueError("Missing AutoCAD 2021 references")
    for stem in ('LocalCadReader','LocalCadWriter','ReaderView'):
        compile_unit(stem,refs+['System.Drawing.dll'],dest/'cad'/(stem+'.dll'))
    ocr=[next((win/'Microsoft.NET/assembly/GAC_MSIL/System.Runtime.WindowsRuntime').glob('*/System.Runtime.WindowsRuntime.dll')),clr/'System.Runtime.dll']
    ocr.extend(win/'System32/WinMetadata'/('Windows.'+n+'.winmd') for n in ('Storage','Foundation','Media','Graphics','Globalization'))
    compile_unit('ReaderOcr',ocr,dest/'ReaderOcr.exe')
