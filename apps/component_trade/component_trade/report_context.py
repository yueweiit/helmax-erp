"""Resolve the active permitted ledger and report periods for Desk and direct report calls."""

import frappe
from frappe.utils import get_first_day, get_last_day, getdate, today


def preferred_companies():
	"""A valid default narrows the view; otherwise keep all companies visible to this user."""
	if not frappe.has_permission("Company", "read"):
		return []
	companies = frappe.get_list("Company", pluck="name", order_by="name", limit=0)
	preferred = frappe.defaults.get_user_default("Company")
	return [preferred] if preferred in companies else companies


def active_company(requested=None):
	if requested:
		if frappe.get_list("Company", filters={"name": requested}, pluck="name", limit=1):
			return requested
		frappe.throw("当前岗位无权查看该公司。", frappe.PermissionError)
	companies = preferred_companies()
	if len(companies) == 1:
		return companies[0]
	if not companies:
		frappe.throw("当前账号没有可用账套，请联系管理员分配公司权限。", frappe.PermissionError)
	frappe.throw("当前账号有多个可用账套，请在用户默认设置中设置默认公司。")


def company_filters(filters=None):
	f = frappe._dict(filters or {})
	f.company = active_company(f.company)
	return f


def period_filters(filters=None, statement=False):
	f = company_filters(filters)
	if statement and not f.from_date and not f.to_date:
		closed = frappe.db.get_value(
			"China Closing Run",
			{"company": f.company, "status": "Closed"},
			["from_date", "to_date"],
			order_by="to_date desc, closed_on desc",
		)
		if closed:
			f.from_date, f.to_date = closed
	f.from_date = str(getdate(f.from_date or get_first_day(f.to_date or today())))
	f.to_date = str(getdate(f.to_date or get_last_day(f.from_date)))
	if f.to_date < f.from_date:
		frappe.throw("截止日期不能早于起始日期。")
	if statement and (
		getdate(f.from_date) != get_first_day(f.to_date) or getdate(f.to_date) != get_last_day(f.from_date)
	):
		frappe.throw("财务报表请选择同一个日历月的月初和月末。")
	return f
