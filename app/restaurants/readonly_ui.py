"""Read-only web page shared by the three restaurants. Shows menu and free seats only:
no forms, no writes. Phone numbers are masked. Booking happens through each restaurant's own API."""
from datetime import date, timedelta
from html import escape
from fastapi.responses import HTMLResponse


def mask(phone):
    return "*" * max(len(phone) - 4, 0) + phone[-4:]


def render(name, request, menu, seats, bookings):
    """menu: [(dish, price, qty)]   seats(iso_date): [(time, free_seats)]
    bookings: [(ref, date, time, name, phone, guests)]"""
    days = [(date.today() + timedelta(days=i)).isoformat() for i in range(14)]
    day = request.query_params.get("date")
    day = day if day in days else days[0]
    links = " ".join(f"<b>{d[5:]}</b>" if d == day else f'<a href="?date={d}">{d[5:]}</a>' for d in days)
    def table(heads, rows):
        head = "".join(f"<th>{h}</th>" for h in heads)
        body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
        return f'<div style="overflow-x:auto"><table><tr>{head}</tr>{body}</table></div>'
    booked = [(ref, d, t, who, mask(ph), n) for ref, d, t, who, ph, n in bookings]
    return HTMLResponse(f"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(name)}</title>
<style>:root{{color-scheme:light dark}}body{{font:16px system-ui;max-width:40rem;margin:2rem auto;padding:0 1rem}}
table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:.3rem;border-bottom:1px solid #8884}}
a{{margin-right:.4rem}}</style>
<h1>{escape(name)}</h1><p>View only. Book through the API.</p>
<h2>Menu</h2>{table(("Dish", "Price", "Qty left"), menu)}
<h2>Free seats on {day}</h2><p>{links}</p>{table(("Time", "Seats"), seats(day))}
<h2>Bookings ({len(booked)})</h2>{table(("Ref", "Date", "Time", "Name", "Phone", "Guests"), booked)}""")
