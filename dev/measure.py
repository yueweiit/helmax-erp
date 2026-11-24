"""Measure authenticated business reads and a complete XLSX download against the isolated site."""

import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Barrier
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from openpyxl import load_workbook

STATE = Path(__file__).resolve().parent / ".state"
BASE = "http://127.0.0.1:18116/api/method/"
REPORT = "frappe.desk.query_report.run"
NORMAL = {"company": "Component Trade Lab", "from_date": "2026-11-01", "to_date": "2026-11-30"}
BULK = {
	"company": "CT Performance Lab",
	"from_date": "2026-09-15",
	"to_date": "2026-09-15",
	"warehouse": "Stores - CPL",
	"item_code": "CT-PERF-LEDGER",
}
VIEWS = [
	("库存批次明细", {**NORMAL, "view": "库存台账"}),
	("销售列单", {**NORMAL, "view": "销售明细表"}),
	("采购到票明细", {**NORMAL, "view": "采购明细表"}),
	("十万行收发存", {**BULK, "view": "收发存汇总表"}),
	("客户贡献度", {**NORMAL, "view": "客户贡献度排行"}),
]


def call(auth, method, args, post=False):
	request = Request(
		BASE + method + ("" if post else "?" + urlencode(args)),
		data=urlencode(args).encode() if post else None,
		headers={"Authorization": "token " + ":".join(auth)},
	)
	with urlopen(request, timeout=120) as response:
		return response.read()


def query(auth, filters):
	start = time.perf_counter()
	res = json.loads(
		call(
			auth,
			REPORT,
			{
				"report_name": "Component Trade Reports",
				"filters": json.dumps(filters),
				"ignore_prepared_report": 1,
			},
		)
	)
	assert res["message"]["result"], res.keys()
	return round(time.perf_counter() - start, 3)


def save_draft(auth, name):
	start = time.perf_counter()
	doc = json.loads(call(auth, "frappe.client.get", {"doctype": "Journal Entry", "name": name}))["message"]
	assert doc["company"] == "CT Performance Lab" and doc["docstatus"] == 0
	amount = 2 if doc["total_debit"] == 1 else 1
	for row in doc["accounts"]:
		key = (
			"debit_in_account_currency" if row["debit_in_account_currency"] else "credit_in_account_currency"
		)
		row[key] = amount
	saved = json.loads(call(auth, "frappe.client.save", {"doc": json.dumps(doc)}, post=True))["message"]
	assert (
		saved["name"] == name
		and saved["docstatus"] == 0
		and saved["total_debit"] == saved["total_credit"] == amount
	)
	return round(time.perf_counter() - start, 3)


def main():
	profiles = json.loads((STATE / "config/performance-users.json").read_text())
	assert len(set(a[0] for a in profiles)) == 50
	out = {"serial": {}}
	for label, f in VIEWS:
		out["serial"][label] = [query(profiles[0], f) for _ in range(3)]
	start = time.perf_counter()
	content = call(
		profiles[0],
		"component_trade.reporting.export_inventory",
		{"filters": json.dumps({**BULK, "view": "库存台账"})},
	)
	duration = time.perf_counter() - start
	wb = load_workbook(BytesIO(content), read_only=True, data_only=True)
	tab = wb.active
	it = tab.values
	headers = list(next(it))
	q = headers.index("数量（库存单位）")
	amt = headers.index("价值变动")
	ins = outs = value = count = 0
	for r in it:
		n = r[q]
		ins += max(n, 0)
		outs += max(-n, 0)
		value += r[amt]
		count += 1
	assert (count, ins, outs, value) == (100000, 50000, 50000, 0)
	out["export"] = {
		"seconds": round(duration, 3),
		"xlsx_bytes": len(content),
		"data_rows": count,
		"stock_in": ins,
		"stock_out": outs,
		"value_change": value,
	}
	wb.close()
	drafts = json.loads((STATE / "config/performance-drafts.json").read_text())
	assert len(set(drafts)) == 10
	barrier = Barrier(50)

	def read(i):
		label, filters = VIEWS[i % len(VIEWS)]
		try:
			barrier.wait(timeout=20)
			if i >= 40:
				label = "保存财务草稿"
				return {"query": label, "seconds": save_draft(profiles[i], drafts[i - 40]), "ok": True}
			return {"query": label, "seconds": query(profiles[i], filters), "ok": True}
		except Exception as e:
			return {"query": label, "error": str(e), "ok": False}

	with ThreadPoolExecutor(50) as pool:
		result = list(pool.map(read, range(50)))
	times = sorted(r["seconds"] for r in result if r["ok"])
	out["concurrency"] = {
		"users": 50,
		"reads": 40,
		"writes": 10,
		"ok": len(times),
		"p50": statistics.median(times) if times else None,
		"p95": times[math.ceil(len(times) * 0.95) - 1] if times else None,
		"max": max(times) if times else None,
		"errors": [r for r in result if not r["ok"]],
	}
	(STATE / "performance-result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))
	print(json.dumps(out, ensure_ascii=False))
	if len(times) != 50:
		raise SystemExit(1)


if __name__ == "__main__":
	main()
