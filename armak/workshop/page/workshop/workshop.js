// /desk/workshop (the address of the Workshop sidebar, and older bookmarks) opens the Dashboard
frappe.pages["workshop"].on_page_show = function () {
	frappe.set_route("workshop-dashboard");
};
