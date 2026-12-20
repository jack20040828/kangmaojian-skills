// Supplementary read-only views in a dedicated T20/AutoCAD process.
// The only input/output location is the private copy's own stage directory.
using System;
using System.IO;
using System.Linq;
using System.Drawing;
using System.Drawing.Imaging;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

[assembly: CommandClass(typeof(ReaderView))]
public class ReaderView {
    public class Request {
        public string drawing;
        public string[] handles;
        public bool all_linear_dimensions;
        public Region[] windows;
    }
    public class Region { public double[] area; public string layout; }
    static JavaScriptSerializer codec = new JavaScriptSerializer { MaxJsonLength=16000000 };
    static double[] XY(Point3d p) { return new double[]{p.X,p.Y,p.Z}; }
    static List<object> probes(Document doc, string[] handles) {
        var found = new List<object>();
        using (var tr = doc.Database.TransactionManager.StartOpenCloseTransaction()) {
            foreach (string handle in handles) {
                try {
                    var id = doc.Database.GetObjectId(false,new Handle(Convert.ToInt64(handle,16)),0);
                    var obj = tr.GetObject(id,OpenMode.ForRead) as Entity;
                    if (obj == null) throw new InvalidOperationException("Not an entity");
                    string kind = obj.GetRXClass().Name;
                    var grips = new Point3dCollection();
                    var stretch = new Point3dCollection();
                    var notes = new List<string>();
                    try { obj.GetGripPoints(grips, new IntegerCollection(), new IntegerCollection()); }
                    catch(System.Exception e) { notes.Add(e.Message); }
                    try { obj.GetStretchPoints(stretch); }
                    catch(System.Exception e) { notes.Add(e.Message); }
                    var layer = (LayerTableRecord)tr.GetObject(obj.LayerId,OpenMode.ForRead);
                    found.Add(new {handle,kind,layer=obj.Layer,off=layer.IsOff,frozen=layer.IsFrozen,
                        plottable=layer.IsPlottable,visible=obj.Visible, grips=grips.Cast<Point3d>().Select(XY).ToArray(),
                        stretch=stretch.Cast<Point3d>().Select(XY).ToArray(),warnings=notes});
                } catch(System.Exception e) {found.Add(new {handle,error=e.Message});}
            }
        }
        return found;
    }

    static object capture(Document doc, Region r, string file) {
        var db = doc.Database;
        string layout = r.layout;
        var lm = LayoutManager.Current;
        if (lm.CurrentLayout != layout) lm.CurrentLayout=layout;
        if (lm.CurrentLayout != layout) throw new InvalidOperationException("Layout mismatch");
        if (!db.TileMode && Convert.ToInt32(AcApp.GetSystemVariable("CVPORT"))!=1)
            doc.Editor.SwitchToPaperSpace();
        doc.Editor.CurrentUserCoordinateSystem = Matrix3d.Identity;
        var v=r.area;
        if (v==null || v.Length!=4 || v.Any(x=>Double.IsInfinity(x)||Double.IsNaN(x))
            || v[0]>=v[2] || v[1]>=v[3]) throw new ArgumentException("Invalid window");
        double w=v[2]-v[0],h=v[3]-v[1],x0=(v[0]+v[2])/2,y0=(v[1]+v[3])/2;
        using(var view=doc.Editor.GetCurrentView()) {
            double ratio=view.Width/view.Height;
            view.ViewDirection=Vector3d.ZAxis;
            view.ViewTwist=0;
            view.Target=Point3d.Origin;
            view.CenterPoint=new Point2d(x0,y0);
            view.Width=Math.Max(w,h*ratio)*1.05;
            view.Height=view.Width/ratio;
            doc.Editor.SetCurrentView(view);
        }
        doc.Editor.Regen();
        doc.Editor.UpdateScreen();
        using(var view=doc.Editor.GetCurrentView()){
            var rect = new double[]{view.CenterPoint.X-view.Width/2,view.CenterPoint.Y-view.Height/2,
                                    view.CenterPoint.X+view.Width/2,view.CenterPoint.Y+view.Height/2};
            if (Math.Abs(view.CenterPoint.X-x0)>0.01 || Math.Abs(view.CenterPoint.Y-y0)>0.01 ||
                view.Width < w || view.Height < h || Math.Abs(view.ViewTwist)>1e-9 ||
                !view.ViewDirection.IsEqualTo(Vector3d.ZAxis) || !view.Target.IsEqualTo(Point3d.Origin))
                throw new InvalidOperationException("Invalid WCS/viewport");
            double factor = 2200/Math.Max(view.Width,view.Height);
            int width=(int)Math.Round(view.Width*factor),height=(int)Math.Round(view.Height*factor);
            using(var image=doc.CapturePreviewImage((uint)width,(uint)height)) {
                image.Save(file,ImageFormat.Png);
                if (AcApp.DocumentManager.MdiActiveDocument!=doc || lm.CurrentLayout!=layout)
                    throw new InvalidOperationException("Active document or layout changed during capture");
                using(var check=doc.Editor.GetCurrentView()){
                    if(!check.CenterPoint.IsEqualTo(view.CenterPoint) || !check.Target.IsEqualTo(view.Target) ||
                       Math.Abs(check.Width-view.Width)>0.0001 || Math.Abs(check.Height-view.Height)>0.0001 ||
                       Math.Abs(check.ViewTwist-view.ViewTwist)>1e-9)
                        throw new InvalidOperationException("Viewport changed during capture");
                }
                return new {bounds=rect,layout,width=image.Width,height=image.Height,model=db.TileMode,
                            units=db.Insunits.ToString()};
            }
        }
    }

    [CommandMethod("ARCH_READER_VIEW")]
    public static void Run(){
        var doc=AcApp.DocumentManager.MdiActiveDocument;
        var file=Path.GetFullPath(doc.Database.Filename);
        var stage=Path.GetDirectoryName(file);
        if (Path.GetFileName(file)!="review.dwg" || !Path.GetFileName(stage).StartsWith("WBFireCAD_"))return;
        try {
            var input=codec.Deserialize<Request>(File.ReadAllText(Path.Combine(stage,"views.json")));
            if (!String.Equals(input.drawing,file,StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("Drawing mismatch");
            var handles=input.handles.ToList();
            if(input.all_linear_dimensions){
                using(var rows=doc.Database.TransactionManager.StartOpenCloseTransaction()){
                    var model=(BlockTableRecord)rows.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(doc.Database),OpenMode.ForRead);
                    foreach(ObjectId id in model) {
                        if(id.ObjectClass.Name=="TDbDimension2")handles.Add(id.Handle.ToString());
                    }
                }
            }
            var objects=probes(doc,handles.Distinct(StringComparer.OrdinalIgnoreCase).ToArray());
            var images=new List<object>();
            for(int i=0;i<input.windows.Length;i++) {
                try {images.Add(capture(doc,input.windows[i],Path.Combine(stage,"view"+i+".png")));}
                catch(System.Exception e){images.Add(new {error=e.Message});}
            }
            File.WriteAllText(Path.Combine(stage,"views-result.json"),
                codec.Serialize(new {ok=true,objects,images}),new System.Text.UTF8Encoding(false));
        } catch(System.Exception e) {
            File.WriteAllText(Path.Combine(stage,"views-result.json"),
                codec.Serialize(new {ok=false,error=e.ToString()}),new System.Text.UTF8Encoding(false));
        }
    }
}
