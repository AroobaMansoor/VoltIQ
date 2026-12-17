"""Global dashboard filters -> parameterised SQL WHERE clauses (never string-concatenated values)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException, Query
from pydantic import BaseModel

SALES_FROM = """FROM Fact_Sales f
JOIN Dim_Date d     ON d.Date_ID = f.Date_ID
JOIN Dim_Product p  ON p.Product_ID = f.Product_ID
JOIN Dim_Store s    ON s.Store_ID = f.Store_ID
JOIN Dim_Customer c ON c.Customer_ID = f.Customer_ID"""


class Filters(BaseModel):
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    city: Optional[str] = None
    category: Optional[str] = None
    brand: Optional[str] = None
    store: Optional[str] = None

    def where(self, include_dates: bool = True, d: str = "d", p: str = "p", s: str = "s") -> tuple[str, dict]:
        cond, params = [], {}
        if include_dates and self.start_date:
            cond.append(f"{d}.Full_Date >= :f_start"); params["f_start"] = self.start_date
        if include_dates and self.end_date:
            cond.append(f"{d}.Full_Date <= :f_end"); params["f_end"] = self.end_date
        if self.city:
            cond.append(f"{s}.City = :f_city"); params["f_city"] = self.city
        if self.category:
            cond.append(f"{p}.Category = :f_category"); params["f_category"] = self.category
        if self.brand:
            cond.append(f"{p}.Brand = :f_brand"); params["f_brand"] = self.brand
        if self.store:
            cond.append(f"{s}.Store_Code = :f_store"); params["f_store"] = self.store
        return ("WHERE " + " AND ".join(cond)) if cond else "WHERE 1=1", params

    def previous_period(self) -> "Filters | None":
        if not (self.start_date and self.end_date):
            return None
        span = (self.end_date - self.start_date).days + 1
        return self.model_copy(update={"start_date": self.start_date - timedelta(days=span),
                                       "end_date": self.start_date - timedelta(days=1)})

    def describe(self) -> dict:
        return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in self.model_dump().items() if v}


def _blank(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip()
    if v == "" or v.lower() == "all":
        return None
    if len(v) > 100:
        raise HTTPException(422, "Filter value too long")
    return v


def get_filters(
    start_date: Optional[date] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[date] = Query(None, description="YYYY-MM-DD"),
    city: Optional[str] = Query(None), category: Optional[str] = Query(None),
    brand: Optional[str] = Query(None), store: Optional[str] = Query(None),
) -> Filters:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "start_date must be on or before end_date")
    return Filters(start_date=start_date, end_date=end_date, city=_blank(city), category=_blank(category),
                   brand=_blank(brand), store=_blank(store))
