"""Read selectable PDF text + SHX notes. Coordinates are displayed page points."""
import math
from io import BytesIO
from PIL import Image
import pymupdf as fitz

def page_data(page, *, positions):
    annotations = []
    for annot in page.annots() or ():
        info = annot.info
        content = info.get("content", "")
        if content.strip():
            note = {"type": annot.type[1], "subject": info.get("subject", ""),
                    "text": content, "rect": list(annot.rect)}
            if positions:
                note["display_rect"] = list(annot.rect * page.rotation_matrix)
            annotations.append(note)

    textpage = page.get_textpage(flags=fitz.TEXTFLAGS_TEXT)
    data = {"page": page.number + 1, "rect": list(page.rect), "rotation": page.rotation,
            "text": page.get_text(textpage=textpage), "annotations": annotations}
    if positions:
        data["text_blocks"] = [
            {"text": block[4], "display_rect": list(fitz.Rect(block[:4]) * page.rotation_matrix)}
            for block in page.get_text("blocks", textpage=textpage) if block[6] == 0
        ]
        data["words"] = [
            {"text": word[4], "display_rect": list(fitz.Rect(word[:4]) * page.rotation_matrix)}
            for word in page.get_text("words", textpage=textpage)
        ]
    return data


def page_crop(page, clip, dpi):
    for annot in page.annots() or ():
        info = annot.info
        if annot.type[1] in {"Square", "Text"} and any(
                "autocad shx" in (info.get(key) or "").casefold() for key in ("title", "subject")):
            # In memory only. Keep unrelated annotations, including opaque masks.
            annot.set_flags(annot.flags | fitz.PDF_ANNOT_IS_HIDDEN)
    return page.get_pixmap(dpi=dpi, clip=clip, alpha=False, annots=True).tobytes("png")


def checked_png(data):
    with Image.open(BytesIO(data)) as image:
        if image.format != "PNG":
            raise ValueError("invalid cached PNG")
        image.verify()
    return data



def index(path):
    """Block catalog for location. Do not duplicate all word lists in memory."""
    pages = []
    with fitz.open(path) as pdf:
        if pdf.needs_pass or not pdf.is_pdf or not len(pdf):
            raise ValueError("PDF 加密、格式不符或无有效页面，不能作为已读文件")
        for page in pdf:
            p = dict(page=page.number+1, rect=list(page.rect), rotation=page.rotation,
                     cropbox=list(page.cropbox), mediabox=list(page.mediabox),
                     label=page.get_label(), entries=[], warnings=[])
            try:
                raw = page_data(page, positions=True)
                for prefix, rows in (("B", raw["text_blocks"]), ("A", raw["annotations"])):
                    for n, row in enumerate(rows, 1):
                        text = row["text"]
                        if not text.strip():
                            continue
                        p["entries"].append(dict(id=f"P{p['page']}:{prefix}{n}", page=p["page"],
                                                 text=text, bounds=row["display_rect"],
                                                 kind="text_block" if prefix == "B" else "annotation",
                                                 **({"subject":row.get("subject","")} if prefix == "A" else {})))
                if not raw["text"].strip():
                    p["warnings"].append("无可提取的正文文字。须看原页，必要时局部 OCR。")
                if "\ufffd" in raw["text"] or "\0" in raw["text"]:
                    p["warnings"].append("文字映射有缺口，须看原页复核")
            except Exception as exc:
                p["warnings"].append(f"第 {p['page']} 页文字层读取失败，须回图 · {exc}")
            pages.append(p)
    return dict(pages=pages, engine=fitz.VersionBind, coordinate_system="display_pt",
                notes="坐标为显示后的 PDF 页，左上原点，单位 pt。含 SHX 注释，文本仅作定位。")


def render(path, page_no, clip, dpi, *, hide_shx=False):
    if type(dpi) is not int or not 24 <= dpi <= 600:
        raise ValueError("渲染分辨率应在 24～600 DPI 之间")
    with fitz.open(path) as pdf:
        if type(page_no) is not int or not 1 <= page_no <= len(pdf):
            raise ValueError("PDF 物理页超出范围")
        page = pdf[page_no-1]
        area = fitz.Rect(clip)
        if area.is_empty or not page.rect.contains(area):
            raise ValueError("请求超出当前显示页范围")
        if math.ceil(area.width*dpi/72)*math.ceil(area.height*dpi/72)>32_000_000:
            raise ValueError("单次截取超过 3200 万像素，请按图位缩小范围或降低 DPI")
        if hide_shx:
            raw = page_crop(page, area, dpi)
        else:
            raw = page.get_pixmap(dpi=dpi, clip=area, alpha=False, annots=True).tobytes("png")
        return checked_png(raw)
