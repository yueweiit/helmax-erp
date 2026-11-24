"""Seed synthetic throughput data in the isolated lab and restrict credentials to its private config."""

import json
import os
from pathlib import Path

import frappe
from component_trade.access import FINANCE
from frappe.core.doctype.user.user import generate_keys
from frappe.utils.password import get_decrypted_password, update_password

CO = "CT Performance Lab"
CODE = "CT-PERF-LEDGER"
WH = "Stores - CPL"
DATE = "2026-09-15"
COUNT = 100000


def seed():
	if frappe.local.site != "component-trade.localhost":
		raise RuntimeError("仅适用于本项目的本地联调站点")
	if not frappe.db.exists("Company", CO):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": CO,
				"abbr": "CPL",
				"default_currency": "CNY",
				"country": "China",
				"chart_of_accounts": "Standard",
			}
		).insert()
	if not frappe.db.exists("Item", CODE):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": CODE,
				"item_name": "十万行台账负载样件",
				"item_group": "Products",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"valuation_method": "Moving Average",
			}
		).insert()
	anchors = []
	for purpose in ("Material Receipt", "Material Issue"):
		tag = "负载样本来源 " + purpose
		name = frappe.db.get_value("Stock Entry", {"company": CO, "remarks": tag, "docstatus": 1})
		if not name:
			row = {"item_code": CODE, "qty": 1, "uom": "Nos", "conversion_factor": 1}
			if purpose == "Material Receipt":
				row.update(t_warehouse=WH, basic_rate=1, set_basic_rate_manually=1)
			else:
				row["s_warehouse"] = WH
			doc = (
				frappe.get_doc(
					{
						"doctype": "Stock Entry",
						"stock_entry_type": purpose,
						"company": CO,
						"remarks": tag,
						"set_posting_time": 1,
						"posting_date": "2026-09-14",
						"posting_time": "10:00:00" if purpose == "Material Receipt" else "10:01:00",
						"items": [row],
					}
				)
				.insert()
				.submit()
			)
			name = doc.name
		anchors.append(frappe.get_doc("Stock Entry", name))
	current = frappe.db.count("Stock Ledger Entry", {"company": CO, "item_code": CODE, "posting_date": DATE})
	if current not in (0, COUNT):
		raise RuntimeError("该测试期间存在与样本不相符的行数")
	if not current:
		# These are generated query fixtures, separate from transaction acceptance. Their net
		# movement is zero. Both reference documents and warehouses exist on the test site.
		frappe.db.sql(
			"""INSERT INTO `tabStock Ledger Entry` (name,creation,modified,owner,modified_by,docstatus,idx,company,item_code,warehouse,posting_date,posting_time,posting_datetime,voucher_type,voucher_no,voucher_detail_no,actual_qty,qty_after_transaction,valuation_rate,stock_value,stock_value_difference,incoming_rate,outgoing_rate,stock_uom,is_cancelled)
		SELECT CONCAT('CT-PERF-SLE-',LPAD(seq,6,'0')),TIMESTAMP(%(day)s)+INTERVAL seq MICROSECOND,TIMESTAMP(%(day)s)+INTERVAL seq MICROSECOND,'Administrator','Administrator',1,1,%(co)s,%(item)s,%(wh)s,%(day)s,SEC_TO_TIME(FLOOR(seq/2)),TIMESTAMP(%(day)s)+INTERVAL FLOOR(seq/2) SECOND,'Stock Entry',IF(MOD(seq,2),%(r)s,%(i)s),IF(MOD(seq,2),%(rd)s,%(id)s),IF(MOD(seq,2),1,-1),MOD(seq,2),1,MOD(seq,2),IF(MOD(seq,2),1,-1),MOD(seq,2),1-MOD(seq,2),'Nos',0 FROM seq_1_to_100000""",
			{
				"co": CO,
				"day": DATE,
				"item": CODE,
				"wh": WH,
				"r": anchors[0].name,
				"i": anchors[1].name,
				"rd": anchors[0].items[0].name,
				"id": anchors[1].items[0].name,
			},
		)
	frappe.db.commit()
	print(
		"样本",
		frappe.db.sql(
			"""SELECT COUNT(*), SUM(IF(actual_qty>0,actual_qty,0)),SUM(IF(actual_qty<0,-actual_qty,0)),SUM(stock_value_difference) FROM `tabStock Ledger Entry` WHERE company=%s AND posting_date=%s""",
			(CO, DATE),
		),
	)
	path = Path("../config/performance-users.json")
	profiles = []
	for i in range(50):
		name = f"load-{i + 1:02}@ct.example"
		if not frappe.db.exists("User", name):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": name,
					"first_name": f"联调并发{i + 1:02}",
					"enabled": 1,
					"send_welcome_email": 0,
					"role_profiles": [{"role_profile": FINANCE}],
				}
			).insert()
			update_password(name, Path("../config/lab-password").read_text().strip())
		key = frappe.db.get_value("User", name, "api_key")
		sec = get_decrypted_password("User", name, "api_secret", raise_exception=False) if key else None
		if not sec:
			sec = generate_keys(name)
			key = frappe.db.get_value("User", name, "api_key")
		if isinstance(sec, dict):
			sec = sec["api_secret"]
		profiles.append([key, sec])
	frappe.db.commit()
	with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
		json.dump(profiles, file)
	drafts = []
	for n in range(10):
		label = f"并发写入样单 {n + 1:02}"
		name = frappe.db.get_value("Journal Entry", {"company": CO, "user_remark": label, "docstatus": 0})
		if not name:
			name = (
				frappe.get_doc(
					{
						"doctype": "Journal Entry",
						"company": CO,
						"posting_date": DATE,
						"user_remark": label,
						"accounts": [
							{
								"account": "Print and Stationery - CPL",
								"cost_center": "Main - CPL",
								"debit_in_account_currency": 1,
							},
							{
								"account": "Stock Adjustment - CPL",
								"cost_center": "Main - CPL",
								"credit_in_account_currency": 1,
							},
						],
					}
				)
				.insert()
				.name
			)
		drafts.append(name)
	frappe.db.commit()
	Path("../config/performance-drafts.json").write_text(json.dumps(drafts))
	print("本地独立压测身份", len(profiles))


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		seed()
	finally:
		frappe.destroy()
