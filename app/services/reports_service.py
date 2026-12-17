"""Business Intelligence reports: generated from live warehouse queries, exported to CSV / Excel / PDF."""
from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
from fastapi import HTTPException

from ..db import fetch_all, fetch_one
from ..filters import SALES_FROM, Filters

MEAS = """SUM(f.Total_Sales) AS Revenue, SUM(f.Total_Cost) AS Cost, SUM(f.Profit) AS Profit,
          ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS Margin_Pct,
          COUNT(DISTINCT f.Invoice_No) AS Orders, SUM(f.Quantity) AS Units"""

REPORTS = {
    "monthly_sales": ("Monthly Sales Report", "Revenue, cost, profit, orders and growth for every month."),
    "yearly_sales": ("Yearly Sales Report", "Annual totals with year-over-year growth."),
    "top_products": ("Top 10 Products Report", "Products generating the highest revenue."),
    "top_customers": ("Top 10 Customers Report", "Most valuable customers by revenue."),
    "city_sales": ("City-wise Sales Report", "Sales performance of each city (store location)."),
    "category_performance": ("Category Performance Report", "Revenue, margin and share by product category."),
    "profit_loss": ("Profit and Loss Report", "Gross P&L: gross sales, discounts, net revenue, COGS and gross profit."),
    "inventory_status": ("Inventory Status Report", "Stock position per product and store at the latest month-end."),
}


def _money(v) -> str:
    return f"PKR {float(v or 0):,.0f}"


def build(report_id: str, f: Filters) -> dict:
    if report_id not in REPORTS:
        raise HTTPException(404, "Unknown report")
    w, p = f.where()
    title, desc = REPORTS[report_id]
    summary: list[tuple[str, str]] = []
    insights: list[str] = []

    if report_id == "monthly_sales":
        rows = fetch_all(f"SELECT d.Month_Label AS Month, {MEAS} {SALES_FROM} {w} GROUP BY d.Month_Label ORDER BY d.Month_Label", p)
        for i, r in enumerate(rows):
            r["AOV"] = round(r["Revenue"] / r["Orders"], 0) if r["Orders"] else 0
            r["MoM_Growth_Pct"] = round(100 * (r["Revenue"] / rows[i - 1]["Revenue"] - 1), 2) if i else None
        if rows:
            best = max(rows, key=lambda r: r["Revenue"]); worst = min(rows, key=lambda r: r["Revenue"])
            insights += [f"Highest-revenue month: {best['Month']} ({_money(best['Revenue'])}).",
                         f"Lowest-revenue month: {worst['Month']} ({_money(worst['Revenue'])})."]
    elif report_id == "yearly_sales":
        rows = fetch_all(f"SELECT d.Year AS Year, {MEAS} {SALES_FROM} {w} GROUP BY d.Year ORDER BY d.Year", p)
        for i, r in enumerate(rows):
            r["YoY_Growth_Pct"] = round(100 * (r["Revenue"] / rows[i - 1]["Revenue"] - 1), 2) if i else None
        months = {r["Year"]: r["m"] for r in fetch_all(
            f"SELECT d.Year, COUNT(DISTINCT d.Month) AS m {SALES_FROM} {w} GROUP BY d.Year", p)}
        for r in rows:
            r["Months_Covered"] = months.get(r["Year"])
        if any(r["Months_Covered"] and r["Months_Covered"] < 12 for r in rows):
            insights.append("Note: years with fewer than 12 months of data are partial; compare growth with care.")
    elif report_id == "top_products":
        rows = fetch_all(f"""SELECT p.Product_Code AS Code, p.Product_Name AS Product, p.Category, p.Brand, {MEAS}
            {SALES_FROM} {w} GROUP BY p.Product_ID, p.Product_Code, p.Product_Name, p.Category, p.Brand
            ORDER BY Revenue DESC LIMIT 10""", p)
        tot = fetch_one(f"SELECT SUM(f.Total_Sales) AS r {SALES_FROM} {w}", p)["r"] or 0
        for i, r in enumerate(rows, 1):
            r["Rank"] = i
            r["Share_Pct"] = round(100 * r["Revenue"] / tot, 2) if tot else 0
        if rows:
            insights.append(f"Top 10 products contribute {sum(r['Share_Pct'] for r in rows):.1f}% of revenue.")
    elif report_id == "top_customers":
        rows = fetch_all(f"""SELECT c.Customer_Code AS Code, c.Customer_Name AS Customer, c.City, c.Customer_Type AS Type,
            {MEAS}, MAX(d.Full_Date) AS Last_Purchase {SALES_FROM} {w}
            GROUP BY c.Customer_ID, c.Customer_Code, c.Customer_Name, c.City, c.Customer_Type
            ORDER BY Revenue DESC LIMIT 10""", p)
        for i, r in enumerate(rows, 1):
            r["Rank"] = i
        if rows:
            insights.append(f"#1 customer {rows[0]['Customer']} spent {_money(rows[0]['Revenue'])} over "
                            f"{rows[0]['Orders']} orders.")
    elif report_id == "city_sales":
        rows = fetch_all(f"""SELECT s.City, s.Region, COUNT(DISTINCT s.Store_ID) AS Stores, {MEAS},
            COUNT(DISTINCT f.Customer_ID) AS Customers {SALES_FROM} {w} GROUP BY s.City, s.Region ORDER BY Revenue DESC""", p)
        tot = sum(r["Revenue"] for r in rows)
        for r in rows:
            r["Share_Pct"] = round(100 * r["Revenue"] / tot, 2) if tot else 0
        if rows:
            insights.append(f"{rows[0]['City']} is the leading city with {rows[0]['Share_Pct']}% of revenue.")
    elif report_id == "category_performance":
        rows = fetch_all(f"""SELECT p.Category, COUNT(DISTINCT p.Product_ID) AS Products_Sold, {MEAS}
            {SALES_FROM} {w} GROUP BY p.Category ORDER BY Revenue DESC""", p)
        tot = sum(r["Revenue"] for r in rows)
        for r in rows:
            r["Share_Pct"] = round(100 * r["Revenue"] / tot, 2) if tot else 0
        if rows:
            hm = max(rows, key=lambda r: r["Margin_Pct"] or 0)
            insights += [f"Largest category: {rows[0]['Category']} ({rows[0]['Share_Pct']}% of revenue).",
                         f"Highest margin: {hm['Category']} ({hm['Margin_Pct']}%)."]
    elif report_id == "profit_loss":
        rows = fetch_all(f"""SELECT d.Year AS Year, SUM(f.Quantity*f.Unit_Price) AS Gross_Sales,
            SUM(f.Quantity*f.Unit_Price) - SUM(f.Total_Sales) AS Discounts, SUM(f.Total_Sales) AS Net_Revenue,
            SUM(f.Total_Cost) AS COGS, SUM(f.Profit) AS Gross_Profit,
            ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS Gross_Margin_Pct,
            SUM(f.Profit < 0) AS Loss_Making_Lines, SUM(CASE WHEN f.Profit < 0 THEN f.Profit ELSE 0 END) AS Loss_Amount
            {SALES_FROM} {w} GROUP BY d.Year ORDER BY d.Year""", p)
        insights.append("Operating expenses (rent, salaries, utilities) are not part of the source systems, so this "
                        "is a GROSS profit & loss statement (revenue less cost of goods sold).")
        lm = sum(r["Loss_Making_Lines"] for r in rows)
        if lm:
            insights.append(f"{lm} sales lines were sold below cost because of discounts.")
    else:  # inventory_status
        from ..routers.dashboard import INV_FROM, inventory_scope
        iw, ip = inventory_scope(f)
        rows = fetch_all(f"""SELECT p.Product_Code AS Code, p.Product_Name AS Product, p.Category, s.Store_Name AS Store,
            s.City, i.Closing_Qty AS On_Hand, i.Reorder_Level, i.Unit_Cost, i.Stock_Value,
            CASE WHEN i.Closing_Qty = 0 THEN 'Out of Stock' WHEN i.Closing_Qty <= i.Reorder_Level THEN 'Low Stock'
                 WHEN i.Closing_Qty > 4*i.Reorder_Level THEN 'Overstock' ELSE 'Healthy' END AS Stock_Status
            {INV_FROM} {iw} ORDER BY FIELD(Stock_Status,'Out of Stock','Low Stock','Overstock','Healthy'), i.Stock_Value DESC""", ip)
        counts = pd.Series([r["Stock_Status"] for r in rows]).value_counts().to_dict() if rows else {}
        summary += [(k, str(v)) for k, v in counts.items()]
        summary.append(("Inventory value", _money(sum(r["Stock_Value"] for r in rows))))
        snap = fetch_one(f"SELECT MAX(i.Date_ID) AS d {INV_FROM} {iw}", ip)["d"]
        summary.insert(0, ("Snapshot date", str(snap)))

    if report_id not in ("inventory_status",):
        k = fetch_one(f"SELECT {MEAS} {SALES_FROM} {w}", p)
        summary = [("Revenue", _money(k["Revenue"])), ("Cost", _money(k["Cost"])), ("Profit", _money(k["Profit"])),
                   ("Margin", f"{k['Margin_Pct'] or 0}%"), ("Orders", f"{k['Orders']:,}"),
                   ("Units", f"{int(k['Units'] or 0):,}")]
    columns = list(rows[0].keys()) if rows else []
    if report_id in ("top_products", "top_customers") and rows:
        columns = ["Rank"] + [c for c in columns if c != "Rank"]
    return {"id": report_id, "title": title, "description": desc, "filters": f.describe(),
            "generated_at": datetime.now().isoformat(timespec="seconds"), "columns": columns, "rows": rows,
            "summary": [{"label": a, "value": b} for a, b in summary], "insights": insights,
            "disclaimer": "Generated from a SYNTHETIC academic dataset (not real business records)."}


# ----------------------------------------------------------------------------- exporters
def to_csv(rep: dict) -> bytes:
    return pd.DataFrame(rep["rows"], columns=rep["columns"]).to_csv(index=False).encode("utf-8")


def to_xlsx(rep: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = rep["title"][:31]
    ws["A1"] = rep["title"]; ws["A1"].font = Font(size=14, bold=True, color="0E7490")
    ws["A2"] = rep["description"]
    ws["A3"] = f"Generated {rep['generated_at']} · Filters: {rep['filters'] or 'none'}"
    ws["A4"] = rep["disclaimer"]; ws["A4"].font = Font(italic=True, color="9CA3AF")
    r = 6
    for s in rep["summary"]:
        ws.cell(r, 1, s["label"]).font = Font(bold=True)
        ws.cell(r, 2, s["value"])
        r += 1
    for ins in rep["insights"]:
        ws.cell(r, 1, "• " + ins); r += 1
    r += 1
    head = PatternFill("solid", fgColor="0F172A")
    for j, c in enumerate(rep["columns"], 1):
        cell = ws.cell(r, j, c)
        cell.font = Font(bold=True, color="FFFFFF"); cell.fill = head; cell.alignment = Alignment(horizontal="center")
    for row in rep["rows"]:
        r += 1
        for j, c in enumerate(rep["columns"], 1):
            v = row.get(c)
            cell = ws.cell(r, j, v)
            if isinstance(v, float):
                cell.number_format = "#,##0.00" if "Pct" in c else "#,##0"
    for j, c in enumerate(rep["columns"], 1):
        width = max([len(str(c))] + [len(f"{x.get(c):,.0f}" if isinstance(x.get(c), float) else str(x.get(c)))
                                     for x in rep["rows"][:200]])
        ws.column_dimensions[get_column_letter(j)].width = min(max(10, width + 2), 45)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(rep: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    wide = len(rep["columns"]) > 7
    size = landscape(A4) if wide else A4
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=rep["title"])
    st = getSampleStyleSheet()
    cyan = colors.HexColor("#0E7490")
    story = [Paragraph(f"<font color='#0E7490'><b>{rep['title']}</b></font>", st["Title"]),
             Paragraph(rep["description"], st["Normal"]),
             Paragraph(f"Generated {rep['generated_at']} &nbsp;·&nbsp; Filters: {rep['filters'] or 'none'}", st["Normal"]),
             Paragraph(f"<i>{rep['disclaimer']}</i>", st["Normal"]), Spacer(1, 6 * mm)]
    if rep["summary"]:
        t = Table([[s["label"], s["value"]] for s in rep["summary"]], colWidths=[45 * mm, 60 * mm], hAlign="LEFT")
        t.setStyle(TableStyle([("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1"))]))
        story += [t, Spacer(1, 4 * mm)]
    for ins in rep["insights"]:
        story.append(Paragraph("• " + ins, st["Normal"]))
    story.append(Spacer(1, 5 * mm))

    def fmt(v, c):
        if v is None:
            return "—"
        if isinstance(v, float):
            return f"{v:,.2f}" if "Pct" in c else f"{v:,.0f}"
        if isinstance(v, int):
            return f"{v:,}" if c not in ("Year", "Rank") else str(v)
        return str(v)[:40]
    data = [[c.replace("_", " ") for c in rep["columns"]]] + \
           [[fmt(r.get(c), c) for c in rep["columns"]] for r in rep["rows"][:600]]
    if len(data) > 1:
        fs = 6.5 if wide else 8
        tbl = Table(data, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), fs),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
            ("ALIGN", (1, 1), (-1, -1), "RIGHT"), ("GRID", (0, 0), (-1, -1), 0.2, colors.HexColor("#CBD5E1"))]))
        story.append(tbl)
        if len(rep["rows"]) > 600:
            story.append(Paragraph(f"Showing first 600 of {len(rep['rows'])} rows — export Excel/CSV for all rows.",
                                   st["Italic"]))
    else:
        story.append(Paragraph("No data for the selected filters.", st["Normal"]))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(cyan)
        canvas.drawString(14 * mm, 8 * mm, "Electronics Retail Data Warehouse & BI System")
        canvas.drawRightString(size[0] - 14 * mm, 8 * mm, f"Page {doc_.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
