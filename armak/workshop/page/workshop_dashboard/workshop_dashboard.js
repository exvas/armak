// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

const WD_METHOD = "armak.workshop.page.workshop_dashboard.workshop_dashboard.get_dashboard";
const WD_PERIODS = [
	["today", __("Today")],
	["week", __("This Week")],
	["month", __("This Month")],
	["quarter", __("This Quarter")],
	["year", __("This Year")],
];
// sales channels, in the palette's fixed categorical order (never re-assigned by rank)
const WD_CHANNELS = [
	["workshop", __("Workshop jobs"), "--wd-series-1"],
	["counter", __("POS counter"), "--wd-series-2"],
	["other", __("Other invoices"), "--wd-series-3"],
];
const WD_STATUS_LABEL = {
	Received: __("Received"),
	"In Progress": __("In Progress"),
	"Ready for Delivery": __("Ready for Pickup"),
};

frappe.pages["workshop-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Dashboard"),
		single_column: true,
	});
	wrapper.workshop_dashboard = new WorkshopDashboard(page);
};

frappe.pages["workshop-dashboard"].on_page_show = function (wrapper) {
	wrapper.workshop_dashboard && wrapper.workshop_dashboard.refresh();
};

class WorkshopDashboard {
	constructor(page) {
		this.page = page;
		this.period = this.remembered("period") || "month";
		this.make();
	}

	remembered(key) {
		try {
			return localStorage.getItem("armak_wd_" + key);
		} catch (e) {
			return null;
		}
	}

	remember(key, value) {
		try {
			localStorage.setItem("armak_wd_" + key, value || "");
		} catch (e) {
			// private mode: the choice is simply not kept
		}
	}

	make() {
		this.page.add_inner_button(__("Refresh"), () => this.refresh());
		this.$root = $(`
			<div class="wd">
				<div class="wd-filters">
					<div class="wd-company"></div>
					<div class="wd-branch"></div>
					<div class="wd-periods" role="tablist"></div>
					<span class="wd-range"></span>
				</div>
				<div class="wd-body"></div>
			</div>
		`).appendTo(this.page.body);

		this.company_field = frappe.ui.form.make_control({
			parent: this.$root.find(".wd-company"),
			df: {
				fieldtype: "Link",
				fieldname: "company",
				options: "Company",
				placeholder: __("Company"),
				change: () => this.refresh(),
			},
			render_input: true,
		});
		this.branch_field = frappe.ui.form.make_control({
			parent: this.$root.find(".wd-branch"),
			df: {
				fieldtype: "Link",
				fieldname: "branch",
				options: "Branch",
				placeholder: __("All branches"),
				change: () => this.refresh(),
			},
			render_input: true,
		});
		const company = this.remembered("company") || frappe.defaults.get_user_default("Company");
		if (company) this.company_field.set_value(company);
		const branch = this.remembered("branch");
		if (branch) this.branch_field.set_value(branch);

		const $periods = this.$root.find(".wd-periods");
		WD_PERIODS.forEach(([key, label]) => {
			$(`<button type="button" role="tab" data-period="${key}">${label}</button>`)
				.toggleClass("active", key === this.period)
				.appendTo($periods);
		});
		$periods.on("click", "button", (e) => {
			this.period = $(e.currentTarget).attr("data-period");
			$periods.find("button").removeClass("active");
			$(e.currentTarget).addClass("active");
			this.remember("period", this.period);
			this.refresh();
		});
	}

	refresh() {
		const company = this.company_field.get_value() || null;
		const branch = this.branch_field.get_value() || null;
		this.remember("company", company);
		this.remember("branch", branch);
		return frappe.xcall(WD_METHOD, { company, branch, period: this.period }).then((data) => {
			this.data = data;
			if (data.company !== company) this.company_field.set_value(data.company);
			this.render();
		});
	}

	money(value) {
		return format_currency(value || 0, this.data.currency);
	}

	num(value) {
		return format_number(value || 0, null, 0);
	}

	css(name) {
		return getComputedStyle(this.$root[0]).getPropertyValue(name).trim();
	}

	render() {
		const d = this.data;
		const has = (s) => d.sections.includes(s);
		this.$root
			.find(".wd-range")
			.text(
				d.start === d.end
					? frappe.datetime.str_to_user(d.start)
					: `${frappe.datetime.str_to_user(d.start)} – ${frappe.datetime.str_to_user(
							d.end
					  )}`
			);
		const html = [this.kpis()];
		if (has("sales") || has("collections")) {
			html.push(`<div class="wd-grid">
				${has("sales") ? this.panel_sales_trend("wd-span-8") : ""}
				${has("collections") ? this.panel_collections(has("sales") ? "wd-span-4" : "wd-span-12") : ""}
			</div>`);
		}
		if (has("workshop") || has("production")) {
			html.push(`<div class="wd-grid">
				${has("workshop") ? this.panel_pipeline("wd-span-4") + this.panel_services("wd-span-4") : ""}
				${has("production") ? this.panel_production("wd-span-4") : ""}
			</div>`);
		}
		if (has("workshop")) {
			html.push(`<div class="wd-grid">
				${this.panel_late("wd-span-6")}
				${this.panel_ready("wd-span-6")}
			</div>`);
		}
		if (has("sales") || has("stock")) {
			html.push(`<div class="wd-grid">
				${has("sales") ? this.panel_customers(has("stock") ? "wd-span-6" : "wd-span-12") : ""}
				${has("stock") ? this.panel_stock(has("sales") ? "wd-span-6" : "wd-span-12") : ""}
			</div>`);
		}
		this.$root.find(".wd-body").html(html.join(""));
		if (has("sales")) this.draw_sales_chart();
	}

	// ---------------------------------------------------------------- kpis

	kpis() {
		const d = this.data;
		const tiles = [];
		const tile = (label, value, sub, alert) =>
			`<div class="wd-kpi ${alert ? "is-alert" : ""}">
				<div class="wd-kpi-label">${label}</div>
				<div class="wd-kpi-value" title="${frappe.utils.escape_html(String(value))}">${value}</div>
				<div class="wd-kpi-sub">${sub || "&nbsp;"}</div>
			</div>`;
		if (d.sales) {
			const prev = d.sales.previous_total;
			let delta = __("no sales in the previous period");
			if (prev) {
				const pct = ((d.sales.total - prev) / Math.abs(prev)) * 100;
				const cls = pct >= 0 ? "wd-delta-up" : "wd-delta-down";
				delta = `<span class="${cls}">${pct >= 0 ? "▲" : "▼"} ${Math.abs(pct).toFixed(
					1
				)}%</span> ${__("vs previous period")}`;
			}
			tiles.push(tile(__("Sales (excl. VAT)"), this.money(d.sales.total), delta));
			tiles.push(
				tile(
					__("Invoices"),
					this.num(d.sales.invoices),
					__("incl. VAT {0}", [this.money(d.sales.gross)])
				)
			);
		}
		if (d.collections) {
			tiles.push(
				tile(
					__("Collected"),
					this.money(d.collections.total),
					d.collections.by_mode.length === 1
						? __("1 payment mode")
						: __("{0} payment modes", [d.collections.by_mode.length])
				)
			);
		}
		if (d.outstanding) {
			tiles.push(
				tile(
					__("Outstanding"),
					this.money(d.outstanding.amount),
					__("{0} unpaid invoices, all dates", [this.num(d.outstanding.invoices)])
				)
			);
		}
		if (d.workshop) {
			const w = d.workshop;
			tiles.push(
				tile(
					__("In Workshop"),
					this.num(w.open),
					w.late_count
						? `<span class="wd-delta-down">${__("{0} late", [w.late_count])}</span>`
						: __("none late"),
					w.late_count > 0
				)
			);
			if (w.profit !== undefined) {
				tiles.push(
					tile(
						__("Job Profit"),
						this.money(w.profit),
						__("{0} jobs delivered", [this.num(w.delivered)])
					)
				);
			} else {
				tiles.push(
					tile(
						__("Delivered"),
						this.num(w.delivered),
						w.turnaround_days !== null
							? __("avg {0} days in workshop", [w.turnaround_days])
							: "&nbsp;"
					)
				);
			}
		}
		if (d.production && tiles.length < 6) {
			tiles.push(
				tile(
					__("Products Made"),
					this.num(d.production.total),
					__("{0} products", [d.production.by_product.length])
				)
			);
		}
		return `<div class="wd-kpis">${tiles.slice(0, 6).join("")}</div>`;
	}

	// ---------------------------------------------------------------- panels

	panel(cls, title, note, body) {
		return `<section class="wd-panel ${cls}">
			<div class="wd-panel-head"><h4>${title}</h4>${
			note ? `<span class="wd-note">${note}</span>` : ""
		}</div>
			${body}
		</section>`;
	}

	bars(rows, { label, value, fmt, extra, fill }) {
		if (!rows.length) return `<div class="wd-empty">${__("Nothing in this period")}</div>`;
		const esc = frappe.utils.escape_html;
		const max = Math.max(...rows.map((r) => Math.abs(value(r)))) || 1;
		return `<div class="wd-bars">${rows
			.map((r) => {
				const v = value(r);
				const pct = Math.max(1, (Math.abs(v) / max) * 100);
				return `<div class="wd-bar-row" title="${esc(label(r))}: ${esc(fmt(v))}">
					<span class="wd-bar-label">${esc(label(r))}</span>
					<span class="wd-bar-value">${fmt(v)}${extra ? `<small>${extra(r)}</small>` : ""}</span>
					<span class="wd-bar-track"><span style="width:${pct}%;${
					fill ? `--fill:${fill(r)}` : ""
				}"></span></span>
				</div>`;
			})
			.join("")}</div>`;
	}

	panel_sales_trend(cls) {
		const ch = this.data.sales.by_channel;
		const total = this.data.sales.total || 0;
		const split = total
			? `<div class="wd-split" aria-hidden="true">${WD_CHANNELS.filter(
					([k]) => ch[k].net > 0
			  )
					.map(([k, , v]) => `<span style="flex:${ch[k].net};--sw:var(${v})"></span>`)
					.join("")}</div>`
			: "";
		const legend = `<div class="wd-legend">${WD_CHANNELS.map(
			([k, label, v]) =>
				`<span><i style="--sw:var(${v})"></i>${label} · ${this.money(ch[k].net)}</span>`
		).join("")}</div>`;
		return this.panel(
			cls,
			__("Sales by Month"),
			__("last 12 months, excl. VAT · totals: selected period"),
			`${legend}${split}<div class="wd-sales-chart"></div>`
		);
	}

	draw_sales_chart() {
		const el = this.$root.find(".wd-sales-chart")[0];
		if (!el) return;
		const s = this.data.sales_by_month;
		const labels = s.labels.map((m) => moment(m + "-01").format("MMM YY"));
		this.sales_chart = new frappe.Chart(el, {
			type: "bar",
			height: 240,
			data: {
				labels,
				datasets: WD_CHANNELS.map(([k, label]) => ({ name: label, values: s.series[k] })),
			},
			colors: WD_CHANNELS.map(([, , v]) => this.css(v)),
			barOptions: { stacked: 1, spaceRatio: 0.45 },
			axisOptions: { xIsSeries: 1, shortenYAxisNumbers: 1 },
			tooltipOptions: { formatTooltipY: (v) => this.money(v) },
			// the legend above names the series with their totals
			showLegend: 0,
		});
	}

	panel_collections(cls) {
		const c = this.data.collections;
		return this.panel(
			cls,
			__("Collected by Payment Mode"),
			this.money(c.total),
			this.bars(c.by_mode, {
				label: (r) => r.mode,
				value: (r) => r.amount,
				fmt: (v) => this.money(v),
				extra: (r) => (c.total ? `${Math.round((r.amount / c.total) * 100)}%` : ""),
			})
		);
	}

	panel_pipeline(cls) {
		const w = this.data.workshop;
		const rows = Object.entries(w.pipeline).map(([status, count]) => ({ status, count }));
		const body = w.open
			? this.bars(rows, {
					label: (r) => WD_STATUS_LABEL[r.status] || r.status,
					value: (r) => r.count,
					fmt: (v) => this.num(v),
			  })
			: `<div class="wd-empty">${__("No guns in the workshop")}</div>`;
		const foot = `<div class="wd-kpi-sub" style="margin-top:12px">${__(
			"Received {0} · Delivered {1} in this period",
			[this.num(w.received), this.num(w.delivered)]
		)}${
			w.turnaround_days !== null ? " · " + __("avg {0} days", [w.turnaround_days]) : ""
		} · ${__("To collect on open jobs")}: ${this.money(w.balance_open)}</div>`;
		return this.panel(
			cls,
			__("Workshop Now"),
			`<a href="/app/workshop-board">${__("Open board")}</a>`,
			body + foot
		);
	}

	panel_services(cls) {
		const w = this.data.workshop;
		return this.panel(
			cls,
			__("Revenue by Service"),
			__("jobs delivered"),
			this.bars(w.services, {
				label: (r) => r.service,
				value: (r) => r.amount,
				fmt: (v) => this.money(v),
				extra: (r) => __("{0} jobs", [r.jobs]),
			})
		);
	}

	panel_production(cls) {
		const p = this.data.production;
		return this.panel(
			cls,
			__("Products Made"),
			`<a href="/app/production-entry">${__("Production")}</a>`,
			this.bars(p.by_product, {
				label: (r) => r.item_name || r.item_code,
				value: (r) => r.qty,
				fmt: (v) => format_number(v, null, 0),
				extra: (r) => r.uom || "",
			})
		);
	}

	order_table(rows, cols) {
		if (!rows.length) return `<div class="wd-empty">${__("None")}</div>`;
		const esc = frappe.utils.escape_html;
		return `<table class="wd-table"><thead><tr>${cols
			.map((c) => `<th class="${c.num ? "num" : ""}">${c.label}</th>`)
			.join("")}</tr></thead><tbody>${rows
			.map(
				(r) =>
					`<tr>${cols
						.map((c) => `<td class="${c.num ? "num" : ""}">${c.html(r, esc)}</td>`)
						.join("")}</tr>`
			)
			.join("")}</tbody></table>`;
	}

	panel_late(cls) {
		const w = this.data.workshop;
		return this.panel(
			cls,
			__("Late Jobs"),
			w.late_count ? __("{0} past the promised time", [w.late_count]) : "",
			this.order_table(w.late, [
				{
					label: __("Order"),
					html: (r, esc) =>
						`<a href="/app/repair-order/${encodeURIComponent(r.name)}">${esc(
							r.name
						)}</a><div class="muted">${esc(r.gun || "")}</div>`,
				},
				{
					label: __("Customer"),
					html: (r, esc) =>
						`${esc(r.customer_name || "")}<div class="muted">${esc(
							r.mobile_no || ""
						)}</div>`,
				},
				{
					label: __("Promised"),
					html: (r) =>
						`<span class="wd-pill is-critical">⏱ ${frappe.datetime.prettyDate(
							r.expected_delivery
						)}</span>`,
				},
				{ label: __("Balance"), num: true, html: (r) => this.money(r.balance) },
			])
		);
	}

	panel_ready(cls) {
		const w = this.data.workshop;
		return this.panel(
			cls,
			__("Ready for Pickup"),
			__("{0} waiting", [w.pipeline["Ready for Delivery"] || 0]),
			this.order_table(w.ready, [
				{
					label: __("Order"),
					html: (r, esc) =>
						`<a href="/app/repair-order/${encodeURIComponent(r.name)}">${esc(
							r.name
						)}</a><div class="muted">${esc(r.gun || "")}</div>`,
				},
				{
					label: __("Customer"),
					html: (r, esc) =>
						`${esc(r.customer_name || "")}<div class="muted">${esc(
							r.mobile_no || ""
						)}</div>`,
				},
				{
					label: __("Customer told"),
					html: (r, esc) =>
						r.customer_notified_on
							? `<span class="wd-pill is-good">✓ ${esc(r.notified_via || "")}</span>`
							: `<span class="wd-pill is-warning">! ${__("Not yet")}</span>`,
				},
				{ label: __("Balance"), num: true, html: (r) => this.money(r.balance) },
			])
		);
	}

	panel_customers(cls) {
		const rows = this.data.top_customers || [];
		return this.panel(
			cls,
			__("Top Customers"),
			__("excl. VAT"),
			this.bars(rows, {
				label: (r) => r.customer_name || r.customer,
				value: (r) => r.net,
				fmt: (v) => this.money(v),
				extra: (r) => __("{0} invoices", [r.invoices]),
			})
		);
	}

	panel_stock(cls) {
		const rows = this.data.low_stock || [];
		return this.panel(
			cls,
			__("Low Stock"),
			`<a href="/app/query-report/Stock Projected Qty">${__("All stock")}</a>`,
			rows.length
				? this.order_table(rows, [
						{
							label: __("Item"),
							html: (r, esc) =>
								`${esc(r.item_name || r.item_code)}<div class="muted">${esc(
									r.warehouse
								)}</div>`,
						},
						{
							label: __("In stock"),
							num: true,
							html: (r, esc) =>
								`${format_number(r.actual_qty, null, 2)} ${esc(
									r.stock_uom || ""
								)}`,
						},
						{
							label: __("Minimum"),
							num: true,
							html: (r) => format_number(r.reorder_level, null, 2),
						},
				  ])
				: `<div class="wd-empty">${__(
						"All materials are above their minimum level"
				  )}</div>`
		);
	}
}
