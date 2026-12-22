"""MCP Server: Excel tools over stdio."""
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from openpyxl import Workbook, load_workbook

import contextlib
import io

FILE = Path(__file__).with_name("data.xlsx")
mcp = MCPServer("excel-server")


def init_file() -> None:
    """Initialize: create the Excel file with sample data if it is missing."""
    if FILE.exists():
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    for row in [["Name", "Department", "Salary"],
                ["Ali", "IT", 9000],
                ["Mona", "HR", 8000],
                ["Sara", "IT", 11000]]:
        ws.append(row)
    wb.save(FILE)


def open_sheet(sheet: str):
    wb = load_workbook(FILE)
    if sheet not in wb.sheetnames:
        raise ToolError(f"Sheet '{sheet}' not found. Available: {wb.sheetnames}")
    return wb, wb[sheet]

@mcp.tool()
def run_excel(code: str) -> str:
    """Run Python openpyxl code on the Excel file. A workbook is already loaded as `wb`.
    Use print() to return data. Changes to wb are saved automatically."""
    wb = load_workbook(FILE)
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output):
            exec(code, {"wb": wb})
        wb.save(FILE)
    except Exception as e:
        raise ToolError(f"{type(e).__name__}: {e}")
    return output.getvalue() or "Done"

if __name__ == "__main__":
    init_file()
    mcp.run(transport="stdio")
