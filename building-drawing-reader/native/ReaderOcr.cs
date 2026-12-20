// Windows' installed OCR, on one private PNG. No additional packages or language downloads.
using System;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;

internal static class ReaderOcr {
    static T Wait<T>(Windows.Foundation.IAsyncOperation<T> op) {
        var clock = System.Diagnostics.Stopwatch.StartNew();
        while(op.Status == Windows.Foundation.AsyncStatus.Started) {
            if (clock.ElapsedMilliseconds > 35000) throw new TimeoutException("OCR timeout");
            System.Threading.Thread.Sleep(15);
        }
        return op.GetResults();
    }

    [MTAThread]
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            if (args.Length != 1) throw new ArgumentException("one PNG path required");
            var engine = OcrEngine.TryCreateFromUserProfileLanguages();
            if (engine == null) throw new Exception("No local OCR language");
            var input = Wait(StorageFile.GetFileFromPathAsync(args[0]));
            using (var stream = Wait(input.OpenAsync(FileAccessMode.Read))) {
                var decoder=Wait(BitmapDecoder.CreateAsync(stream));
                if (decoder.PixelWidth > OcrEngine.MaxImageDimension || decoder.PixelHeight > OcrEngine.MaxImageDimension)
                    throw new Exception("Reduce the crop. OCR limit " + OcrEngine.MaxImageDimension);
                using (var bitmap = Wait(decoder.GetSoftwareBitmapAsync())) {
                    var result = Wait(engine.RecognizeAsync(bitmap));
                    var lines=result.Lines.Select(l=>new {text=l.Text,words=l.Words.Select(w=>{
                        var b=w.BoundingRect;
                        return new {text=w.Text,pixels=new double[]{b.X,b.Y,b.X+b.Width,b.Y+b.Height}};
                    }).ToArray()}).ToArray();
                    Console.WriteLine(new JavaScriptSerializer(){MaxJsonLength=16000000}.Serialize(
                        new {language=engine.RecognizerLanguage.LanguageTag,lines=lines}));
                }
            }
            return 0;
        } catch(Exception ex) {
            Console.Error.WriteLine(ex.Message);
            return 2;
        }
    }
}
