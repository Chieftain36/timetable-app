"""Portable timetable downloads. XLSX cells are text, never executable formulas."""
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

DAYS = ("", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
HEADERS = ("Day", "Start", "End", "Course", "Subject", "Group", "Instructor", "Room", "Locked")


def values(row):
    return (DAYS[int(row["day_of_week"])], str(row["start_time"])[:5], str(row["end_time"])[:5],
            row["course_code"], row["course_name"], row.get("section_code") or (
                "" if row["group_name"] == "SDU-REF" or row["group_name"].startswith("Personal roster: ") else row["group_name"]
            ),
            row.get("instructor_name") or row["instructor_email"],
            row["room_name"], "Yes" if row.get("is_locked") else "No")


def xml_text(value):
    # XML 1.0 controls cannot appear in an Office document.
    return escape("".join(c for c in str(value) if ord(c) >= 32 or c in "\t\n\r"))


def export_xlsx(rows, title, subtitle, group_label="Group"):
    headers=tuple(group_label if v=="Group" else v for v in HEADERS)
    def cell(column, row, value, style=0):
        return f'<c r="{column}{row}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{xml_text(value)}</t></is></c>'
    letters = "ABCDEFGHI"
    sheet_rows = [f'<row r="1" ht="28" customHeight="1">{cell("A",1,title,1)}</row>',
                  f'<row r="2" ht="24" customHeight="1">{cell("A",2,subtitle,2)}</row>',
                  '<row r="4" ht="24" customHeight="1">' + "".join(cell(c,4,h,3) for c,h in zip(letters,headers)) + '</row>']
    for index, row in enumerate(rows, 5):
        sheet_rows.append(f'<row r="{index}" ht="36" customHeight="1">' +
                          "".join(cell(c,index,v,4 if index%2 else 5) for c,v in zip(letters,values(row))) + '</row>')
    if not rows:
        sheet_rows.append(f'<row r="5">{cell("A",5,"No classes in this timetable view.",2)}</row>')
    last = max(5, len(rows) + 4)
    widths = (15, 10, 10, 15, 42, 22, 36, 20, 10)
    worksheet = ('<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="A1:I{last}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<cols>' + ''.join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i,w in enumerate(widths,1)) + '</cols>'
        '<sheetData>' + ''.join(sheet_rows) + '</sheetData>'
        f'<autoFilter ref="A4:I{last}"/><mergeCells count="2"><mergeCell ref="A1:I1"/><mergeCell ref="A2:I2"/></mergeCells>'
        '<pageMargins left="0.3" right="0.3" top="0.5" bottom="0.5" header="0.2" footer="0.2"/>'
        '<pageSetup orientation="landscape" paperSize="9" fitToWidth="1" fitToHeight="0"/></worksheet>')
    styles = '''<?xml version="1.0" encoding="UTF-8"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="4"><font><sz val="11"/><name val="Calibri"/><color rgb="FF242034"/></font><font><b/><sz val="20"/><name val="Calibri"/><color rgb="FF352060"/></font><font><sz val="10"/><name val="Calibri"/><color rgb="FF625C70"/></font><font><b/><sz val="11"/><name val="Calibri"/><color rgb="FFFFFFFF"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF6D3BF5"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFF3F0FA"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="6"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="3" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center"/></xf><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    contents = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><bookViews><workbookView/></bookViews><sheets><sheet name="Timetable" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        'xl/styles.xml': styles,
        'xl/worksheets/sheet1.xml': worksheet,
    }
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as package:
        for filename, content in contents.items():
            package.writestr(filename, content.encode('utf-8'))
    return buffer.getvalue()


def export_pdf(rows, title, subtitle, group_label="Group"):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font_path = Path(__file__).parent / 'assets' / 'fonts' / 'DejaVuSans.ttf'
    if 'TimetableUnicode' not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont('TimetableUnicode', str(font_path)))
    font = 'TimetableUnicode'
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), rightMargin=28, leftMargin=28, topMargin=28, bottomMargin=34,
                            title=title, author='University Timetable')
    normal = ParagraphStyle('cell', fontName=font, fontSize=8, leading=11, alignment=TA_LEFT, wordWrap='CJK')
    heading = ParagraphStyle('title', fontName=font, fontSize=19, leading=24, textColor=colors.HexColor('#352060'))
    sub = ParagraphStyle('subtitle', fontName=font, fontSize=9, leading=14, textColor=colors.HexColor('#625C70'))
    head = ParagraphStyle('header', parent=normal, textColor=colors.white)
    story = [Paragraph(escape(title), heading), Spacer(1, 6), Paragraph(escape(subtitle), sub), Spacer(1, 16)]
    cells = [[Paragraph(escape(h), head) for h in ('Day / time', 'Course', group_label, 'Instructor', 'Room', 'Locked')]]
    for row in rows:
        day, start, end, code, subject, group, instructor, room, locked = values(row)
        texts = (day + '<br/>' + start + '–' + end, escape(code) + '<br/>' + escape(subject), escape(group), escape(instructor), escape(room), locked)
        cells.append([Paragraph(t, normal) for t in texts])
    if not rows:
        story.append(Paragraph('No classes in this timetable view.', sub))
    else:
        table = Table(cells, colWidths=[95, 194, 100, 160, 133, 45], repeatRows=1, hAlign='LEFT')
        table.setStyle(TableStyle([
            ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#6D3BF5')),
            ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F3F0FA')]),
            ('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),9),('BOTTOMPADDING',(0,0),(-1,-1),9),
            ('LINEBELOW',(0,0),(-1,0),0.5,colors.HexColor('#6D3BF5')),
            ('LINEBELOW',(0,1),(-1,-1),0.3,colors.HexColor('#E8E5EE')),
        ]))
        story.append(table)
    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor('#625C70'))
        canvas.drawString(28, 17, 'University Timetable · ' + datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
        canvas.drawRightString(landscape(A4)[0]-28, 17, f'Page {document.page}')
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
