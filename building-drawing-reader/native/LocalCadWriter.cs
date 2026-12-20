using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Colors;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.PlottingServices;
using App=Autodesk.AutoCAD.ApplicationServices.Core.Application;
[assembly:CommandClass(typeof(LocalCadWriterV2))]
public class LocalCadWriterV2 {
 static JavaScriptSerializer J=new JavaScriptSerializer{MaxJsonLength=20000000};
 public class Job {public string operation;public string drawing;public string output;public string result;public double[] window;}
 static object Preview(Job job){
  if(job.operation!="preview" || !String.Equals(Path.GetExtension(job.output),".png",StringComparison.OrdinalIgnoreCase))throw new System.Exception("PNG preview only.");
  var doc=App.DocumentManager.MdiActiveDocument;var db=doc.Database;var r=job.window;
  using(doc.LockDocument()){
  db.TileMode=true;doc.Editor.CurrentUserCoordinateSystem=Matrix3d.Identity;
  using(var view=doc.Editor.GetCurrentView()){view.ViewDirection=Vector3d.ZAxis;view.ViewTwist=0;view.Target=Point3d.Origin;view.CenterPoint=new Point2d((r[0]+r[2])/2,(r[1]+r[3])/2);view.Width=r[2]-r[0];view.Height=r[3]-r[1];doc.Editor.SetCurrentView(view);}
  using(var tr=db.TransactionManager.StartTransaction()){
   var model=(BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db),OpenMode.ForRead);var layout=(Layout)tr.GetObject(model.LayoutId,OpenMode.ForRead);
   using(var settings=new PlotSettings(true))using(var info=new PlotInfo()){
    settings.CopyFrom(layout);var v=PlotSettingsValidator.Current;string device=v.GetPlotDeviceList().Cast<string>().First(x=>x.IndexOf("PNG",StringComparison.OrdinalIgnoreCase)>=0);v.SetPlotConfigurationName(settings,device,null);v.RefreshLists(settings);
    var media=v.GetCanonicalMediaNameList(settings).Cast<string>().ToArray();string paper=media.FirstOrDefault(x=>x.Contains("1600"))??media.Last();v.SetCanonicalMediaName(settings,paper);v.SetPlotPaperUnits(settings,PlotPaperUnit.Pixels);v.SetPlotRotation(settings,PlotRotation.Degrees000);
    v.SetPlotWindowArea(settings,new Extents2d(r[0],r[1],r[2],r[3]));v.SetPlotType(settings,Autodesk.AutoCAD.DatabaseServices.PlotType.Window);v.SetUseStandardScale(settings,true);v.SetStdScaleType(settings,StdScaleType.ScaleToFit);v.SetPlotCentered(settings,true);settings.PrintLineweights=true;settings.PlotPlotStyles=false;
    info.Layout=model.LayoutId;info.OverrideSettings=settings;using(var validate=new PlotInfoValidator()){validate.MediaMatchingPolicy=MatchingPolicy.MatchEnabled;validate.Validate(info);}
    using(var engine=PlotFactory.CreatePublishEngine()){engine.BeginPlot(null,null);engine.BeginDocument(info,doc.Name,null,1,true,job.output);using(var page=new PlotPageInfo()){engine.BeginPage(page,info,true,null);engine.BeginGenerateGraphics(null);engine.EndGenerateGraphics(null);engine.EndPage(null);}engine.EndDocument(null);engine.EndPlot(null);}
   }
  }
  }
  return new{ok=true,operation="preview",output=job.output,coordinates="Model WCS",requires_actual_viewing=true};
 }
 [CommandMethod("WBLOCALJOB_V2",CommandFlags.Session)]public static void Execute(){
  var prompt=App.DocumentManager.MdiActiveDocument.Editor.GetString(new PromptStringOptions("\nJob JSON: "){AllowSpaces=true});
  if(prompt.Status!=PromptStatus.OK)return;
  var job=J.Deserialize<Job>(File.ReadAllText(prompt.StringResult.Trim('"')));
  try{
   if(!Path.GetFullPath(App.DocumentManager.MdiActiveDocument.Database.Filename).Equals(Path.GetFullPath(job.drawing),StringComparison.OrdinalIgnoreCase))throw new System.Exception("Wrong active drawing; cancelled.");
   object result=Preview(job);File.WriteAllText(job.result,J.Serialize(result),new System.Text.UTF8Encoding(false));
  }catch(System.Exception e){File.WriteAllText(job.result,J.Serialize(new{ok=false,error=e.ToString()}),new System.Text.UTF8Encoding(false));}
 }
 [CommandMethod("WBLOCALFILEJOB_V2",CommandFlags.Session)]public static void FileJob(){
  var original=App.DocumentManager.MdiActiveDocument;var prompt=original.Editor.GetString(new PromptStringOptions("\nJob JSON: "){AllowSpaces=true});if(prompt.Status!=PromptStatus.OK)return;
  var job=J.Deserialize<Job>(File.ReadAllText(prompt.StringResult.Trim('"')));Document target=null;object result;
  try{target=DocumentCollectionExtension.Open(App.DocumentManager,job.drawing,true);App.DocumentManager.MdiActiveDocument=target;result=Preview(job);}
  catch(System.Exception e){result=new{ok=false,error=e.ToString()};}
  finally{if(target!=null)try{DocumentExtension.CloseAndDiscard(target);}catch{}try{App.DocumentManager.MdiActiveDocument=original;}catch{}}
  File.WriteAllText(job.result,J.Serialize(result),new System.Text.UTF8Encoding(false));
 }
}
