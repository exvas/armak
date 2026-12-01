# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Data for the Dashboard page: sales, collections, the workshop, production and stock of one
company (and branch) over a period, each section shown only to users with the rights for it."""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, date_diff, flt, get_first_day, getdate, now_datetime, nowdate

from armak.workshop.dashboard import OPEN_STATUSES, WORKING_STATUSES, get_low_stock

PERIODS = ("today", "week", "month", "quarter", "year")
PROFIT_ROLES = {"Workshop Manager", "Accounts Manager", "System Manager"}
CHANNELS = ("workshop", "counter", "other")


@frappe.whitelist()
def get_dashboard(company: str | None = None, branch: str | None = None, period: str = "month"):
	companies = frappe.get_list("Company", pluck="name", order_by="name")
	if not companies:
		frappe.throw(_("You have no company to see"), frappe.PermissionError)
	if company not in companies:
		company = frappe.defaults.get_user_default("Company")
		company = company if company in companies else companies[0]
	period = period if period in PERIODS else "month"
	start, end = period_range(period)
	prev_start = add_days(start, -(date_diff(end, start) + 1))
	prev_end = add_days(start, -1)

	roles = set(frappe.get_roles())
	ctx = frappe._dict(
		company=company,
		branch=branch or None,
		start=start,
		end=end,
		currency=frappe.get_cached_value("Company", company, "default_currency"),
	)
	out = {
		"company": company,
		"companies": companies,
		"branch": ctx.branch,
		"branches": frappe.get_list("Branch", pluck="name", order_by="name"),
		"period": period,
		"start": str(start),
		"end": str(end),
		"currency": ctx.currency,
		"server_time": str(now_datetime()),
		"sections": [],
	}

	if frappe.has_permission("Sales Invoice"):
		out["sections"].append("sales")
		out["sales"] = sales_summary(ctx)
		out["sales"]["previous_total"] = sales_total(ctx, prev_start, prev_end)
		out["sales_by_month"] = sales_by_month(ctx)
		out["top_customers"] = top_customers(ctx)
		out["outstanding"] = outstanding(ctx)
	if frappe.has_permission("Payment Entry") or frappe.has_permission("Sales Invoice"):
		out["sections"].append("collections")
		out["collections"] = collections_by_mode(ctx)
	if frappe.has_permission("Repair Order"):
		out["sections"].append("workshop")
		out["workshop"] = workshop_summary(ctx, show_profit=bool(roles & PROFIT_ROLES))
	if frappe.has_permission("Production Entry"):
		out["sections"].append("production")
		out["production"] = production_by_product(ctx)
	if frappe.has_permission("Bin"):
		out["sections"].append("stock")
		out["low_stock"] = low_stock(ctx)
	return out


def period_range(period, today=None):
	today = getdate(today or nowdate())
	if period == "today":
		return today, today
	if period == "week":
		return add_days(today, -today.weekday()), today
	if period == "quarter":
		first = get_first_day(today)
		return add_months(first, -((first.month - 1) % 3)), today
	if period == "year":
		return today.replace(month=1, day=1), today
	return get_first_day(today), today


def _has_branch(doctype):
	return frappe.get_meta(doctype).has_field("branch")


def _branch_sql(doctype, ctx, alias):
	return f" and {alias}.branch = %(branch)s" if ctx.branch and _has_branch(doctype) else ""


# ------------------------------------------------------------ sales

_CHANNEL_SQL = """
	case
		when ifnull(si.armak_repair_order, '') != '' then 'workshop'
		when si.is_pos = 1 then 'counter'
		else 'other'
	end
"""


def sales_summary(ctx):
	rows = frappe.db.sql(
		f"""
		select {_CHANNEL_SQL} as channel, sum(si.base_net_total) as net, sum(si.base_grand_total) as gross,
			sum(si.is_return = 0) as invoices
		from `tabSales Invoice` si
		where si.docstatus = 1 and si.company = %(company)s and si.posting_date between %(start)s and %(end)s
			{_branch_sql("Sales Invoice", ctx, "si")}
		group by channel
		""",
		ctx,
		as_dict=True,
	)
	by_channel = {c: {"net": 0.0, "gross": 0.0, "invoices": 0} for c in CHANNELS}
	for r in rows:
		by_channel[r.channel] = {"net": flt(r.net), "gross": flt(r.gross), "invoices": int(r.invoices or 0)}
	return {
		"total": sum(c["net"] for c in by_channel.values()),
		"gross": sum(c["gross"] for c in by_channel.values()),
		"invoices": sum(c["invoices"] for c in by_channel.values()),
		"by_channel": by_channel,
	}


def sales_total(ctx, start, end):
	return flt(
		frappe.db.sql(
			f"""
			select sum(si.base_net_total) from `tabSales Invoice` si
			where si.docstatus = 1 and si.company = %(company)s and si.posting_date between %(start)s and %(end)s
				{_branch_sql("Sales Invoice", ctx, "si")}
			""",
			{**ctx, "start": start, "end": end},
		)[0][0]
	)


def sales_by_month(ctx, months=12):
	first = add_months(get_first_day(nowdate()), -(months - 1))
	rows = frappe.db.sql(
		f"""
		select date_format(si.posting_date, '%%Y-%%m') as month, {_CHANNEL_SQL} as channel,
			sum(si.base_net_total) as net
		from `tabSales Invoice` si
		where si.docstatus = 1 and si.company = %(company)s and si.posting_date >= %(first)s
			{_branch_sql("Sales Invoice", ctx, "si")}
		group by month, channel
		""",
		{**ctx, "first": first},
		as_dict=True,
	)
	labels = [add_months(first, i).strftime("%Y-%m") for i in range(months)]
	values = {c: dict.fromkeys(labels, 0.0) for c in CHANNELS}
	for r in rows:
		if r.month in values[r.channel]:
			values[r.channel][r.month] = flt(r.net)
	return {"labels": labels, "series": {c: list(values[c].values()) for c in CHANNELS}}


def top_customers(ctx, limit=6):
	return frappe.db.sql(
		f"""
		select si.customer, si.customer_name, sum(si.base_net_total) as net, count(*) as invoices
		from `tabSales Invoice` si
		where si.docstatus = 1 and si.company = %(company)s and si.posting_date between %(start)s and %(end)s
			{_branch_sql("Sales Invoice", ctx, "si")}
		group by si.customer, si.customer_name
		having net > 0
		order by net desc
		limit {int(limit)}
		""",
		ctx,
		as_dict=True,
	)


def outstanding(ctx):
	row = frappe.db.sql(
		f"""
		select sum(si.outstanding_amount) as amount, count(*) as invoices
		from `tabSales Invoice` si
		where si.docstatus = 1 and si.company = %(company)s and si.outstanding_amount > 0
			{_branch_sql("Sales Invoice", ctx, "si")}
		""",
		ctx,
		as_dict=True,
	)[0]
	return {"amount": flt(row.amount), "invoices": int(row.invoices or 0)}


# ------------------------------------------------------------ collections


def collections_by_mode(ctx):
	"""Money received in the period by mode of payment: customer Payment Entries and the payments of
	POS invoices (less their change, which leaves the drawer as cash)."""
	modes = {}
	if frappe.has_permission("Payment Entry"):
		for r in frappe.db.sql(
			f"""
			select ifnull(pe.mode_of_payment, %(unknown)s) as mode, sum(pe.base_received_amount) as amount
			from `tabPayment Entry` pe
			where pe.docstatus = 1 and pe.payment_type = 'Receive' and pe.party_type = 'Customer'
				and pe.company = %(company)s and pe.posting_date between %(start)s and %(end)s
				{_branch_sql("Payment Entry", ctx, "pe")}
			group by mode
			""",
			{**ctx, "unknown": _("Other")},
			as_dict=True,
		):
			modes[r.mode] = modes.get(r.mode, 0.0) + flt(r.amount)
	if frappe.has_permission("Sales Invoice"):
		branch = _branch_sql("Sales Invoice", ctx, "si")
		for r in frappe.db.sql(
			f"""
			select sip.mode_of_payment as mode, sum(sip.base_amount) as amount
			from `tabSales Invoice Payment` sip
			join `tabSales Invoice` si on si.name = sip.parent
			where si.docstatus = 1 and si.is_pos = 1 and si.company = %(company)s
				and si.posting_date between %(start)s and %(end)s {branch}
			group by sip.mode_of_payment
			""",
			ctx,
			as_dict=True,
		):
			modes[r.mode] = modes.get(r.mode, 0.0) + flt(r.amount)
		change = flt(
			frappe.db.sql(
				f"""
				select sum(si.base_change_amount) from `tabSales Invoice` si
				where si.docstatus = 1 and si.is_pos = 1 and si.company = %(company)s
					and si.posting_date between %(start)s and %(end)s {branch}
				""",
				ctx,
			)[0][0]
		)
		if change:
			modes["Cash"] = modes.get("Cash", 0.0) - change
	rows = [{"mode": m, "amount": a} for m, a in modes.items() if flt(a)]
	rows.sort(key=lambda r: -r["amount"])
	return {"total": sum(r["amount"] for r in rows), "by_mode": rows}


# ------------------------------------------------------------ workshop


def workshop_summary(ctx, show_profit):
	branch = " and ro.branch = %(branch)s" if ctx.branch else ""
	now = now_datetime()
	open_rows = frappe.db.sql(
		f"""
		select ro.name, ro.status, ro.customer_name, ro.mobile_no, ro.gun, ro.expected_delivery,
			ro.balance, ro.customer_notified_on, ro.notified_via
		from `tabRepair Order` ro
		where ro.docstatus = 1 and ro.company = %(company)s and ro.status in %(open)s {branch}
		order by ro.expected_delivery
		""",
		{**ctx, "open": OPEN_STATUSES},
		as_dict=True,
	)
	for r in open_rows:
		r.late = r.status in WORKING_STATUSES and r.expected_delivery and r.expected_delivery < now
	pipeline = {s: sum(1 for r in open_rows if r.status == s) for s in OPEN_STATUSES}

	period = frappe.db.sql(
		f"""
		select
			sum(ro.posting_date between %(start)s and %(end)s) as received,
			sum(ro.status = 'Delivered' and date(ro.delivered_on) between %(start)s and %(end)s) as delivered,
			avg(case when ro.status = 'Delivered' and date(ro.delivered_on) between %(start)s and %(end)s
				then datediff(ro.delivered_on, ro.posting_date) end) as turnaround,
			sum(case when ro.status = 'Delivered' and date(ro.delivered_on) between %(start)s and %(end)s
				then ro.profit else 0 end) as profit,
			sum(case when ro.status = 'Delivered' and date(ro.delivered_on) between %(start)s and %(end)s
				then ro.material_cost else 0 end) as material_cost
		from `tabRepair Order` ro
		where ro.docstatus = 1 and ro.company = %(company)s {branch}
		""",
		ctx,
		as_dict=True,
	)[0]
	services = frappe.db.sql(
		f"""
		select coalesce(ros.item_name, ros.service_item) as service, sum(ros.amount) as amount, count(*) as jobs
		from `tabRepair Order Service` ros
		join `tabRepair Order` ro on ro.name = ros.parent and ros.parenttype = 'Repair Order'
		where ro.docstatus = 1 and ro.status = 'Delivered' and ro.company = %(company)s
			and date(ro.delivered_on) between %(start)s and %(end)s {branch}
		group by service
		order by amount desc
		limit 8
		""",
		ctx,
		as_dict=True,
	)
	summary = {
		"pipeline": pipeline,
		"open": len(open_rows),
		"late_count": sum(1 for r in open_rows if r.late),
		"balance_open": sum(flt(r.balance) for r in open_rows),
		"received": int(period.received or 0),
		"delivered": int(period.delivered or 0),
		"turnaround_days": flt(period.turnaround, 1) if period.turnaround is not None else None,
		"services": [{"service": s.service, "amount": flt(s.amount), "jobs": int(s.jobs)} for s in services],
		"late": [r for r in open_rows if r.late][:8],
		"ready": [r for r in open_rows if r.status == "Ready for Delivery"][:8],
	}
	if show_profit:
		summary["profit"] = flt(period.profit)
		summary["material_cost"] = flt(period.material_cost)
	return summary


# ------------------------------------------------------------ production and stock


def production_by_product(ctx):
	branch = " and pe.branch = %(branch)s" if ctx.branch else ""
	rows = frappe.db.sql(
		f"""
		select pe.item_code, pe.item_name, pe.uom, sum(pe.qty) as qty, count(*) as batches
		from `tabProduction Entry` pe
		where pe.docstatus = 1 and pe.company = %(company)s and pe.posting_date between %(start)s and %(end)s
			{branch}
		group by pe.item_code, pe.item_name, pe.uom
		order by qty desc
		limit 8
		""",
		ctx,
		as_dict=True,
	)
	return {"total": sum(flt(r.qty) for r in rows), "by_product": rows}


def low_stock(ctx, limit=8):
	warehouses = set(frappe.get_all("Warehouse", filters={"company": ctx.company}, pluck="name"))
	return [r for r in get_low_stock() if r.warehouse in warehouses][:limit]
