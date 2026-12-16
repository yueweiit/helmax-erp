"""Read the supplied collection workbooks, excluding headers/examples/blank rows."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def parse(path):
    with ZipFile(path) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(x.itertext()) for x in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("s:si", NS)]
        sheets = ET.fromstring(archive.read("xl/workbook.xml")).find("s:sheets", NS)
        result = []
        for index, sheet in enumerate(sheets, 1):
            rows = []
            headers = {}
            xml = ET.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
            for row in xml.findall(".//s:sheetData/s:row", NS):
                number = int(row.get("r"))
                values = {}
                for cell in row.findall("s:c", NS):
                    v, inline = cell.find("s:v", NS), cell.find("s:is", NS)
                    value = v.text if v is not None else "".join(inline.itertext()) if inline is not None else ""
                    if cell.get("t") == "s":
                        value = strings[int(value)] if value else ""
                    if value is not None and str(value).strip():
                        column = "".join(c for c in cell.get("r") if c.isalpha())
                        values[column] = str(value).strip()
                if number == 4:
                    headers = values
                elif number >= 6 and values:
                    rows.append({"row": number, "values": values})
            result.append({"sheet": sheet.get("name"), "headers": headers, "rows": rows})
        return {"file": path.name, "sheets": result}


if __name__ == "__main__":
    destination = ROOT.parent / "output/playwright/workbook-import-20261203"
    destination.mkdir(parents=True, exist_ok=True)
    data = [parse(path) for path in sorted((ROOT / "import-data").glob("*.xlsx"))]
    (destination / "source.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for book in data:
        for sheet in book["sheets"]:
            if sheet["rows"]:
                print(book["file"], sheet["sheet"], len(sheet["rows"]))
