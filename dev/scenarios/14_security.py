"""Exercise Frappe's real login flow for a test-only account and isolated client address."""

import json
import os
import time
from pathlib import Path

import frappe
from frappe.utils.password import update_password
from frappe.auth import LoginManager, get_login_attempt_tracker


def check():
	user = "lock-test@ct.example"
	password = Path("../config/lab-password").read_text().strip()
	if not frappe.db.exists("User", user):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": user,
				"first_name": "联调登录锁定",
				"enabled": 1,
				"send_welcome_email": 0,
			}
		).insert()
		update_password(user, password)
		frappe.db.commit()
	s = frappe.get_single("System Settings")
	assert (
		s.enable_password_policy and s.allow_consecutive_login_attempts > 0 and s.allow_login_after_fail > 0
	)
	# Pass a reserved, isolated test client address to the actual login manager.
	frappe.local.request_ip = "192.0.2.114"
	login = object.__new__(LoginManager)
	for key in (user, frappe.local.request_ip):
		get_login_attempt_tracker(key, False).add_success_attempt()
	for _ in range(s.allow_consecutive_login_attempts + 1):
		try:
			login.authenticate(user, password + "-wrong")
		except frappe.AuthenticationError:
			pass
		except frappe.SecurityException:
			break
		else:
			raise AssertionError("错误密码被接受")
	try:
		login.authenticate(user, password)
	except frappe.SecurityException:
		pass
	else:
		raise AssertionError("锁定期间正确密码意外通过")
	print("正确密码在锁定期被拒", s.allow_consecutive_login_attempts, s.allow_login_after_fail, flush=True)
	start = time.monotonic()
	while time.monotonic() - start < s.allow_login_after_fail + 5:
		if all(
			get_login_attempt_tracker(k, False).is_user_allowed() for k in (user, frappe.local.request_ip)
		):
			break
		time.sleep(1)
	login.authenticate(user, password)
	assert login.user == user
	backup_dir = Path(frappe.get_site_path("private", "backups"))
	print(
		json.dumps(
			{
				"policy": s.enable_password_policy,
				"minimum_score": s.minimum_password_score,
				"allowed_failures": s.allow_consecutive_login_attempts,
				"observed_failures": s.allow_consecutive_login_attempts + 1,
				"locked_seconds": round(time.monotonic() - start),
				"recovered": True,
				"existing_backups": sum(p.is_file() for p in backup_dir.glob("*")),
			},
			ensure_ascii=False,
		)
	)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		check()
	finally:
		frappe.destroy()
