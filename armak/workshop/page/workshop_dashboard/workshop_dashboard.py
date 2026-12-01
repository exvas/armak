# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Data for the Dashboard page: sales, collections, the workshop, production and stock of one
company (and branch) over a period, each section shown only to users with the rights for it."""

import frappe
from frappe import _
from frappe.query_builder import Case, DocType
from frappe.query_builder.functions import Avg, Count, IfNull, Sum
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


def _in_period(field, ctx):
	"""`field` (a date or datetime) on a day of the period."""
	return (field >= ctx.start) & (field < add_days(ctx.end, 1))


def _company_rows(table, doctype, ctx, branch=True):
	"""Submitted rows of `table` for the company, and the branch when the doctype has one."""
	q = frappe.qb.from_(table).where((table.docstatus == 1) & (table.company == ctx.company))
	if branch and ctx.branch and frappe.get_meta(doctype).has_field("branch"):
		q = q.where(table.branch == ctx.branch)
	return q


# ------------------------------------------------------------ sales

SI = DocType("Sales Invoice")
CHANNEL = (
	Case()
	.when(IfNull(SI.armak_repair_order, "") != "", "workshop")
	.when(SI.is_pos == 1, "counter")
	.else_("other")
)


def sales_summary(ctx):
	rows = (
		_company_rows(SI, "Sales Invoice", ctx)
		.where(_in_period(SI.posting_date, ctx))
		.select(
			CHANNEL.as_("channel"),
			Sum(SI.base_net_total).as_("net"),
			Sum(SI.base_grand_total).as_("gross"),
			Sum(Case().when(SI.is_return == 0, 1).else_(0)).as_("invoices"),
		)
		.groupby(CHANNEL)
		.run(as_dict=True)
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
	period = frappe._dict(ctx, start=start, end=end)
	row = (
		_company_rows(SI, "Sales Invoice", period)
		.where(_in_period(SI.posting_date, period))
		.select(Sum(SI.base_net_total))
		.run()
	)
	return flt(row[0][0])


def sales_by_month(ctx, months=12):
	first = add_months(get_first_day(nowdate()), -(months - 1))
	month = frappe.qb.functions("DATE_FORMAT", SI.posting_date, "%Y-%m")
	rows = (
		_company_rows(SI, "Sales Invoice", ctx)
		.where(SI.posting_date >= first)
		.select(month.as_("month"), CHANNEL.as_("channel"), Sum(SI.base_net_total).as_("net"))
		.groupby(month, CHANNEL)
		.run(as_dict=True)
	)
	labels = [add_months(first, i).strftime("%Y-%m") for i in range(months)]
	values = {c: dict.fromkeys(labels, 0.0) for c in CHANNELS}
	for r in rows:
		if r.month in values[r.channel]:
			values[r.channel][r.month] = flt(r.net)
	return {"labels": labels, "series": {c: list(values[c].values()) for c in CHANNELS}}


def top_customers(ctx, limit=6):
	net = Sum(SI.base_net_total)
	return (
		_company_rows(SI, "Sales Invoice", ctx)
		.where(_in_period(SI.posting_date, ctx))
		.select(SI.customer, SI.customer_name, net.as_("net"), Count(SI.name).as_("invoices"))
		.groupby(SI.customer, SI.customer_name)
		.having(net > 0)
		.orderby(net, order=frappe.qb.desc)
		.limit(limit)
		.run(as_dict=True)
	)


def outstanding(ctx):
	row = (
		_company_rows(SI, "Sales Invoice", ctx)
		.where(SI.outstanding_amount > 0)
		.select(Sum(SI.outstanding_amount).as_("amount"), Count(SI.name).as_("invoices"))
		.run(as_dict=True)
	)[0]
	return {"amount": flt(row.amount), "invoices": int(row.invoices or 0)}


# ------------------------------------------------------------ collections


def collections_by_mode(ctx):
	"""Money received in the period by mode of payment: customer Payment Entries and the payments of
	POS invoices (less their change, which leaves the drawer as cash)."""
	modes = {}
	if frappe.has_permission("Payment Entry"):
		pe = DocType("Payment Entry")
		mode = IfNull(pe.mode_of_payment, _("Other"))
		for r in (
			_company_rows(pe, "Payment Entry", ctx)
			.where(
				(pe.payment_type == "Receive")
				& (pe.party_type == "Customer")
				& _in_period(pe.posting_date, ctx)
			)
			.select(mode.as_("mode"), Sum(pe.base_received_amount).as_("amount"))
			.groupby(mode)
			.run(as_dict=True)
		):
			modes[r.mode] = modes.get(r.mode, 0.0) + flt(r.amount)
	if frappe.has_permission("Sales Invoice"):
		sip = DocType("Sales Invoice Payment")
		pos = _company_rows(SI, "Sales Invoice", ctx).where(
			(SI.is_pos == 1) & _in_period(SI.posting_date, ctx)
		)
		for r in (
			pos.join(sip)
			.on(sip.parent == SI.name)
			.select(sip.mode_of_payment.as_("mode"), Sum(sip.base_amount).as_("amount"))
			.groupby(sip.mode_of_payment)
			.run(as_dict=True)
		):
			modes[r.mode] = modes.get(r.mode, 0.0) + flt(r.amount)
		change = flt(pos.select(Sum(SI.base_change_amount)).run()[0][0])
		if change:
			modes["Cash"] = modes.get("Cash", 0.0) - change
	rows = [{"mode": m, "amount": a} for m, a in modes.items() if flt(a)]
	rows.sort(key=lambda r: -r["amount"])
	return {"total": sum(r["amount"] for r in rows), "by_mode": rows}


# ------------------------------------------------------------ workshop

RO = DocType("Repair Order")


def workshop_summary(ctx, show_profit):
	now = now_datetime()
	open_rows = (
		_company_rows(RO, "Repair Order", ctx)
		.where(RO.status.isin(OPEN_STATUSES))
		.select(
			RO.name,
			RO.status,
			RO.customer_name,
			RO.mobile_no,
			RO.gun,
			RO.expected_delivery,
			RO.balance,
			RO.customer_notified_on,
			RO.notified_via,
		)
		.orderby(RO.expected_delivery)
		.run(as_dict=True)
	)
	for r in open_rows:
		r.late = r.status in WORKING_STATUSES and r.expected_delivery and r.expected_delivery < now
	pipeline = {s: sum(1 for r in open_rows if r.status == s) for s in OPEN_STATUSES}

	delivered = (RO.status == "Delivered") & _in_period(RO.delivered_on, ctx)
	period = (
		_company_rows(RO, "Repair Order", ctx)
		.select(
			Sum(Case().when(_in_period(RO.posting_date, ctx), 1).else_(0)).as_("received"),
			Sum(Case().when(delivered, 1).else_(0)).as_("delivered"),
			Avg(
				Case().when(delivered, frappe.qb.functions("DATEDIFF", RO.delivered_on, RO.posting_date))
			).as_("turnaround"),
			Sum(Case().when(delivered, RO.profit).else_(0)).as_("profit"),
			Sum(Case().when(delivered, RO.material_cost).else_(0)).as_("material_cost"),
		)
		.run(as_dict=True)
	)[0]

	ros = DocType("Repair Order Service")
	service = IfNull(ros.item_name, ros.service_item)
	amount = Sum(ros.amount)
	services = (
		_company_rows(RO, "Repair Order", ctx)
		.join(ros)
		.on((ros.parent == RO.name) & (ros.parenttype == "Repair Order"))
		.where(delivered)
		.select(service.as_("service"), amount.as_("amount"), Count(ros.name).as_("jobs"))
		.groupby(service)
		.orderby(amount, order=frappe.qb.desc)
		.limit(8)
		.run(as_dict=True)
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
	pe = DocType("Production Entry")
	qty = Sum(pe.qty)
	rows = (
		_company_rows(pe, "Production Entry", ctx)
		.where(_in_period(pe.posting_date, ctx))
		.select(pe.item_code, pe.item_name, pe.uom, qty.as_("qty"), Count(pe.name).as_("batches"))
		.groupby(pe.item_code, pe.item_name, pe.uom)
		.orderby(qty, order=frappe.qb.desc)
		.limit(8)
		.run(as_dict=True)
	)
	return {"total": sum(flt(r.qty) for r in rows), "by_product": rows}


def low_stock(ctx, limit=8):
	warehouses = set(frappe.get_all("Warehouse", filters={"company": ctx.company}, pluck="name"))
	return [r for r in get_low_stock() if r.warehouse in warehouses][:limit]
