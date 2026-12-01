import frappe


def execute():
	"""The Dashboard page replaces the Workshop workspace (its number cards and charts stay)."""
	if frappe.db.exists("Workspace", "Workshop"):
		frappe.delete_doc("Workspace", "Workshop", force=True, ignore_permissions=True)
