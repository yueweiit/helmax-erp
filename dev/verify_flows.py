"""Run each business area's integration cases on the local site and retain a compact result."""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "dev" / ".state"
MODULES = (
	"items",
	"tax_defaults",
	"access",
	"approvals",
	"receiving",
	"inventory",
	"sales",
	"settlement",
	"tax_invoices",
	"vouchers",
	"closing",
	"reports",
	"customs",
	"quality",
	"acceptance_controls",
)


def main():
	if not (ROOT / "dev" / ".env").exists():
		raise SystemExit("请先启动并配置本地联调站点。")
	STATE.mkdir(exist_ok=True)
	bench = [
		"docker",
		"compose",
		"--env-file",
		"dev/.env",
		"-f",
		"dev/compose.yaml",
		"exec",
		"-T",
		"bench",
		"bench",
		"--site",
		"component-trade.localhost",
		"run-tests",
		"--module",
	]
	results = []
	for module in MODULES:
		path = STATE / f"flow-{module}.log"
		with path.open("w") as log:
			p = subprocess.run(
				[*bench, f"component_trade.tests.test_{module}"],
				cwd=ROOT,
				stdout=log,
				stderr=subprocess.STDOUT,
			)
		content = path.read_text()
		match = re.search(r"^Ran (\d+) tests? in", content, re.M)
		ok = p.returncode == 0 and match and re.search(r"^OK\s*$", content, re.M)
		results.append({"flow": module, "cases": int(match.group(1)) if match else 0, "passed": bool(ok)})
		print(module, results[-1]["cases"], "通过" if ok else f"失败，见 {path.name}", flush=True)
	(STATE / "full-flow-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
	if not all(r["passed"] for r in results):
		raise SystemExit(1)


if __name__ == "__main__":
	main()
