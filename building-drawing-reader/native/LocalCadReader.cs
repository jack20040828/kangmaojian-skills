using System;
using System.IO;
using System.Text;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.ApplicationServices;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;
using DbException = Autodesk.AutoCAD.Runtime.Exception;

[assembly: CommandClass(typeof(LocalCadReaderV2))]

public class LocalCadReaderV2
{
    static JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 50000000 };
    static HashSet<long> seen;
    static StreamWriter records;
    static Transaction tr;
    static int total, failures, comFailures;
    static Dictionary<string, int> classes;
    static object Val(object v, int depth)
    {
        if (v == null) return null;
        if (v is string || v is bool || v is int || v is long || v is short || v is uint || v is ushort || v is byte || v is decimal) return v;
        if (v is double) return double.IsNaN((double)v) || double.IsInfinity((double)v) ? v.ToString() : v;
        if (v is float) return float.IsNaN((float)v) || float.IsInfinity((float)v) ? v.ToString() : v;
        if (v is Enum || v is Guid || v is DateTime) return v.ToString();
        if (v is ObjectId) { ObjectId id = (ObjectId)v; return id.IsNull ? null : id.Handle.ToString(); }
        if (v is Handle) return v.ToString();
        if (v is Point2d) { var p=(Point2d)v; return new double[]{p.X,p.Y}; }
        if (v is Point3d) { var p=(Point3d)v; return new double[]{p.X,p.Y,p.Z}; }
        if (v is Vector2d) { var p=(Vector2d)v; return new double[]{p.X,p.Y}; }
        if (v is Vector3d) { var p=(Vector3d)v; return new double[]{p.X,p.Y,p.Z}; }
        if (v is Scale3d) { var p=(Scale3d)v; return new double[]{p.X,p.Y,p.Z}; }
        if (v is Extents3d) { var e=(Extents3d)v; return new object[]{Val(e.MinPoint,0),Val(e.MaxPoint,0)}; }
        if (v is Matrix3d) return ((Matrix3d)v).ToArray();
        if (v is TypedValue) { var t=(TypedValue)v; return new object[]{t.TypeCode,Val(t.Value,depth+1)}; }
        if (v is byte[]) return new Dictionary<string,object>{{"bytes",((byte[])v).Length},{"base64",Convert.ToBase64String((byte[])v)}};
        if (depth > 4) return new Dictionary<string,object>{{"unexpandedType",v.GetType().FullName}};
        if (v is IEnumerable) { var a=new List<object>(); foreach(var item in (IEnumerable)v) a.Add(Val(item,depth+1)); return a; }
        return new Dictionary<string,object>{{"unexpandedType",v.GetType().FullName},{"display",v.ToString()}};
    }
    static string Error(System.Exception ex)
    {
        if (ex is TargetInvocationException && ex.InnerException != null) ex=ex.InnerException;
        return ex.GetType().Name+": "+ex.Message;
    }
    static Dictionary<string,object> Props(object o, out Dictionary<string,string> errs)
    {
        var d=new Dictionary<string,object>(); errs=new Dictionary<string,string>();
        var useful=new HashSet<string>(("Position Rotation ScaleFactors BlockTransform BlockTableRecord GeometricExtents Name TextString Text Contents Height TextHeight Width ActualWidth ActualHeight TextStyleName TextStyleId Layer ColorIndex LineWeight Visible StartPoint EndPoint Center Radius StartAngle EndAngle Normal Closed ConstantWidth XLine1Point XLine2Point DimLinePoint Measurement Dimlfac Dimtxt DimensionStyleName TextPosition DimensionText OwnerId Origin IsLayout IsFromExternalReference IsUnloaded XrefStatus PathName Extmin Extmax Insunits Units IsAProxy FileName BigFontFileName WidthFactor Oblique AlignmentPoint HorizontalMode VerticalMode Attachment Bulge StartWidth EndWidth PatternName PatternType PatternScale PatternAngle HatchStyle NumberOfLoops IsDynamicBlock Tag IsConstant Invisible IsMirroredInX IsMirroredInY").Split(' '));
        foreach(var p in o.GetType().GetProperties(BindingFlags.Public|BindingFlags.Instance))
        {
            if(!useful.Contains(p.Name))continue;
            if (!p.CanRead || p.GetIndexParameters().Length!=0 || p.Name=="AcadObject" || p.Name=="Database" || p.Name=="Document" || p.Name=="UnmanagedObject" || p.Name=="DrawOrderTableId") continue;
            try { d[p.Name]=Val(p.GetValue(o,null),0); } catch(System.Exception ex) { errs[p.Name]=Error(ex); }
        }
        return d;
    }
    static Dictionary<string,object> ComProps(DBObject obj, out Dictionary<string,string> errs)
    {
        errs=new Dictionary<string,string>(); var d=new Dictionary<string,object>(); object o;
        try { o=obj.AcadObject; if(o==null) { errs["AcadObject"]="null"; return d; } }
        catch(System.Exception ex) { errs["AcadObject"]=Error(ex); return d; }
        var names=new HashSet<string>{"ObjectName","Layer","Handle"};
        string kind=obj.GetRXClass().Name;
        var fields=new Dictionary<string,string>{
            {"TDbOpening","Label Width Height WinSill DoorSill HoleType"},
            {"TDbWall","Label LeftWidth RightWidth TotalWidth Height Elevation IsArc Radius"},
            {"TDbText","Text Height Rotation Alignment Scale"},
            {"TDbMText","Height PageWidth LineSpace Scale"},
            {"TDbDimension2","DimStyle Scale Associate"},
            {"TDbLineStair","Elevation Rotation StairHeight StairWidth StepNum StepHeight StepWidth"},
            {"TDbHandRail","Height Width Thickness"},
            {"TDbColumn","Label Width Deep Height Elevation Rotation"}
        };
        if(fields.ContainsKey(kind))names.UnionWith(fields[kind].Split(' '));
        foreach(string name in names)
        {
            if(name=="Application" || name=="Document" || name=="Database" || name=="Hyperlinks") continue;
            try { d[name]=Val(o.GetType().InvokeMember(name,BindingFlags.GetProperty,null,o,null),0); }
            catch(System.Exception ex) { errs[name]=Error(ex); }
        }
        return d;
    }
    static void DisplayText(Entity source,List<object> result,int depth){
        if(depth>5)return;
        var text=source as DBText;var mtext=source as MText;
        if(text!=null||mtext!=null){
            try{result.Add(new{text=text!=null?text.TextString:mtext.Text,bounds=Val(source.GeometricExtents,0),origin="read-only in-memory display decomposition"});}catch{}
            return;
        }
        if(source is Dimension||source is BlockReference||!source.GetRXClass().Name.StartsWith("AcDb")){
            var exploded=new DBObjectCollection();try{source.Explode(exploded);foreach(DBObject item in exploded){var entity=item as Entity;if(entity!=null)DisplayText(entity,result,depth+1);}}catch{}finally{foreach(DBObject item in exploded)item.Dispose();}
        }
    }
    static void Write(DBObject obj, string scope)
    {
        long h=obj.Handle.Value; if(!seen.Add(h))return;
        var r=new Dictionary<string,object>{{"handle",obj.Handle.ToString()},{"scope",scope},{"netType",obj.GetType().FullName}};
        r["isEntity"]=obj is Entity;r["isProxy"]=obj.IsAProxy;
        try { var c=obj.GetRXClass(); r["rxClass"]=c.Name; r["dxfName"]=c.DxfName; string key=c.Name; classes[key]=classes.ContainsKey(key)?classes[key]+1:1; }
        catch(System.Exception ex) { r["classError"]=Error(ex); }
        Dictionary<string,string> pe; r["properties"]=Props(obj,out pe); r["propertyErrors"]=pe;
        try { using(var rb=obj.XData) { if(rb!=null)r["xdata"]=Val(rb.AsArray(),0); } } catch(System.Exception ex) { r["xdataError"]=Error(ex); }
        var entity=obj as Entity;
        if(entity!=null)
        {
            if(!obj.GetRXClass().Name.StartsWith("AcDb") && System.Diagnostics.Process.GetCurrentProcess().ProcessName.Equals("acad",StringComparison.OrdinalIgnoreCase)){
                Dictionary<string,string> ce; r["com"]=ComProps(obj,out ce); r["comErrors"]=ce;
                if(ce.ContainsKey("AcadObject") || ce.ContainsKey("TypeInfo"))comFailures++;
            }else r["comSkipped"]="Native .NET properties used; custom COM is only queried inside desktop AutoCAD.";
            string customName=obj.GetRXClass().Name;
            if(customName=="TDbMText"||customName.Contains("Dimension")&&!customName.StartsWith("AcDb")||customName=="TDbRadiusDim"){
                var display=new List<object>();DisplayText(entity,display,0);r["displayText"]=display;
            }
            var poly=obj as Polyline;
            if(poly!=null) { var a=new List<object>(); for(int i=0;i<poly.NumberOfVertices;i++) a.Add(new Dictionary<string,object>{{"point",Val(poly.GetPoint3dAt(i),0)},{"bulge",poly.GetBulgeAt(i)},{"startWidth",poly.GetStartWidthAt(i)},{"endWidth",poly.GetEndWidthAt(i)}}); r["vertices"]=a; }
            var block=obj as BlockReference;
            if(block!=null)
            {
                var ids=new List<string>(); foreach(ObjectId aid in block.AttributeCollection) { ids.Add(aid.Handle.ToString()); Read(aid,scope+"/attribute"); } r["attributeHandles"]=ids;
                if(block.IsDynamicBlock) { var a=new List<object>(); foreach(DynamicBlockReferenceProperty dp in block.DynamicBlockReferencePropertyCollection) a.Add(new Dictionary<string,object>{{"name",dp.PropertyName},{"value",Val(dp.Value,0)},{"units",dp.UnitsType.ToString()},{"allowed",Val(dp.GetAllowedValues(),0)}}); r["dynamicProperties"]=a; }
            }
            var p2=obj as Polyline2d; if(p2!=null) foreach(ObjectId id in p2)Read(id,scope+"/vertex");
            var p3=obj as Polyline3d; if(p3!=null) foreach(ObjectId id in p3)Read(id,scope+"/vertex");
        }
        var xr=obj as Xrecord; if(xr!=null)try { using(var rb=xr.Data) { if(rb!=null)r["recordData"]=Val(rb.AsArray(),0); } }catch(System.Exception ex){r["recordError"]=Error(ex);}
        var dict=obj as DBDictionary; if(dict!=null) { var entries=new Dictionary<string,string>(); foreach(DBDictionaryEntry e in dict) { entries[e.Key]=e.Value.Handle.ToString(); Read(e.Value,scope+"/"+e.Key); } r["entries"]=entries; }
        if(!obj.ExtensionDictionary.IsNull) Read(obj.ExtensionDictionary,scope+"/extension");
        records.WriteLine(json.Serialize(r)); total++;
    }
    static void Read(ObjectId id,string scope)
    {
        if(id.IsNull || id.IsErased)return;
        try { Write(tr.GetObject(id,OpenMode.ForRead,false,true),scope); }
        catch(System.Exception ex) { failures++; records.WriteLine(json.Serialize(new Dictionary<string,object>{{"handle",id.Handle.ToString()},{"scope",scope},{"readError",Error(ex)}})); }
    }
    [CommandMethod("WBLOCALSCAN_V2",CommandFlags.Session)]
    public static void Scan()
    {
        var request=AcApp.DocumentManager.MdiActiveDocument.Editor.GetString(new PromptStringOptions("\nOutput directory: "){AllowSpaces=true});
        if(request.Status!=PromptStatus.OK)throw new System.Exception("Output directory missing");
        string output=request.StringResult.Trim('"');
        ScanTo(AcApp.DocumentManager.MdiActiveDocument,output);
    }
    static void ScanTo(Document doc,string output)
    {
        Directory.CreateDirectory(output); seen=new HashSet<long>(); classes=new Dictionary<string,int>(); total=failures=comFailures=0;
        var db=doc.Database;
        using(doc.LockDocument()) using(tr=db.TransactionManager.StartTransaction()) using(records=new StreamWriter(Path.Combine(output,"objects.jsonl"),false,new UTF8Encoding(false)))
        {
            Dictionary<string,string> errs; var meta=new Dictionary<string,object>{{"filename",db.Filename},{"database",Props(db,out errs)},{"databasePropertyErrors",errs},{"utc",DateTime.UtcNow.ToString("o")}};
            var bt=(BlockTable)tr.GetObject(db.BlockTableId,OpenMode.ForRead);
            Read(db.BlockTableId,"table/Block");
            foreach(ObjectId bid in bt) { var btr=(BlockTableRecord)tr.GetObject(bid,OpenMode.ForRead); Read(bid,"block/"+btr.Name); foreach(ObjectId id in btr) Read(id,"block/"+btr.Name); }
            foreach(var pair in new Dictionary<string,ObjectId>{{"Layer",db.LayerTableId},{"TextStyle",db.TextStyleTableId},{"DimStyle",db.DimStyleTableId},{"Linetype",db.LinetypeTableId},{"RegApp",db.RegAppTableId},{"Ucs",db.UcsTableId},{"View",db.ViewTableId},{"Viewport",db.ViewportTableId}})
            { Read(pair.Value,"table/"+pair.Key); var table=(SymbolTable)tr.GetObject(pair.Value,OpenMode.ForRead); foreach(ObjectId id in table)Read(id,"table/"+pair.Key); }
            Read(db.NamedObjectsDictionaryId,"namedObjects");
            meta["recordCount"]=total; meta["objectReadFailures"]=failures;meta["comInterfaceFailures"]=comFailures;meta["classes"]=classes;
            meta["host_process"]=System.Diagnostics.Process.GetCurrentProcess().ProcessName;
            meta["acad_version"]=AcApp.GetSystemVariable("ACADVER").ToString();
            var layouts=new List<object>();var layoutDict=(DBDictionary)tr.GetObject(db.LayoutDictionaryId,OpenMode.ForRead);
            foreach(DBDictionaryEntry item in layoutDict){var layout=(Layout)tr.GetObject(item.Value,OpenMode.ForRead);layouts.Add(new{name=layout.LayoutName,model=layout.ModelType,block=layout.BlockTableRecordId.Handle.ToString()});}
            meta["layouts"]=layouts;
            var fonts=new List<object>();foreach(ObjectId sid in (TextStyleTable)tr.GetObject(db.TextStyleTableId,OpenMode.ForRead)){
                var style=(TextStyleTableRecord)tr.GetObject(sid,OpenMode.ForRead);var missing=new List<string>();
                foreach(string file in new[]{style.FileName,style.BigFontFileName}){if(String.IsNullOrEmpty(file))continue;try{HostApplicationServices.Current.FindFile(Path.HasExtension(file)?file:file+".shx",db,FindFileHint.FontFile);}catch{missing.Add(file);}}
                fonts.Add(new{name=style.Name,font=style.FileName,bigfont=style.BigFontFileName,unresolved=missing});
            }meta["fonts"]=fonts;
            File.WriteAllText(Path.Combine(output,"summary.json"),json.Serialize(meta),new UTF8Encoding(false));
        }
        File.WriteAllText(Path.Combine(output,"SCAN_COMPLETE.txt"),"Native DWG scan completed; no drawing save performed.");
        doc.Editor.WriteMessage("\nNATIVESCAN_COMPLETE objects="+total+" failures="+failures+"\n");
    }
    public class ReadJob{public string drawing;public string output;public string result;}
    [CommandMethod("WBLOCALREADFILE_V2",CommandFlags.Session)]
    public static void ReadFile(){
        var original=AcApp.DocumentManager.MdiActiveDocument;
        var prompt=original.Editor.GetString(new PromptStringOptions("\nRead job JSON: "){AllowSpaces=true});
        if(prompt.Status!=PromptStatus.OK)return;
        var job=json.Deserialize<ReadJob>(File.ReadAllText(prompt.StringResult.Trim('"')));Document target=null;object result;
        try{
            target=DocumentCollectionExtension.Open(AcApp.DocumentManager,job.drawing,true);
            AcApp.DocumentManager.MdiActiveDocument=target;
            ScanTo(target,job.output);result=new{ok=true};
        }catch(System.Exception e){result=new{ok=false,error=e.ToString()};}
        finally{
            if(target!=null)try{DocumentExtension.CloseAndDiscard(target);}catch{}
            try{AcApp.DocumentManager.MdiActiveDocument=original;}catch{}
        }
        File.WriteAllText(job.result,json.Serialize(result),new UTF8Encoding(false));
    }
}
