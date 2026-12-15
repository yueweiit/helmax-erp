import frappe

BRAND_NAME = "Helmax 业务管理系统"
BRAND_MARK = "/assets/component_trade/images/helmax-mark.svg"
BRAND_WORDMARK = "/assets/component_trade/images/helmax-wordmark.svg"
MANIFEST = "/assets/component_trade/helmax.webmanifest"


def install_site_brand():
	# The upstream branding app sets these same site defaults on each migration.
	for doctype, values in (
		("System Settings", {"app_name": BRAND_NAME}),
		("Navbar Settings", {"app_logo": BRAND_MARK}),
		(
			"Website Settings",
			{"app_name": BRAND_NAME, "app_logo": BRAND_MARK, "favicon": BRAND_MARK, "splash_image": BRAND_WORDMARK},
		),
	):
		frappe.db.set_single_value(doctype, values, update_modified=False)


def restore_migrated_brand():
	# The pinned Deeplinkerp migration finishes by clearing the entire site's cache,
	# sometimes after this app's migration has already set the customer brand.
	if (
		frappe.flags.in_migrate
		and frappe.db.get_single_value("System Settings", "app_name", cache=False) == "Deeplinkerp"
	):
		install_site_brand()


def apply_website_brand(context):
	context["app_name"] = BRAND_NAME
	response_context = frappe.local.response.get("context") or {}
	if response_context.get("fullpage") and response_context.get("primary_action") and frappe.session.user != "Guest":
		response_context.update(primary_action="/logout", primary_label="退出登录")
	# Website pages apply response.context after all installed apps' context hooks.
	# The older lab site runs the upstream brand hook after the trade app.
	frappe.local.response.setdefault("context", {}).update(favicon=BRAND_MARK, splash_image=BRAND_WORDMARK)
	if context.get("base_template_path") in (
		"templates/base.html",
		"deeplinkerp_branding/templates/deeplinkerp_branding_base.html",
	):
		context["base_template_path"] = "component_trade/templates/helmax_base.html"
	if context.get("route") == "login":
		context.update(title=BRAND_NAME, logo=BRAND_WORDMARK)
		for key in ("title", "og:title", "twitter:title"):
			context["metatags"][key] = BRAND_NAME

	# The upstream Desk script resets the tab icon on every route change; its
	# web stylesheet crops the login logo into a square. Keep all other assets.
	for key, old_asset in (
		("app_include_js", "/assets/deeplinkerp_branding/js/deeplinkerp_branding.js"),
		("web_include_css", "/assets/deeplinkerp_branding/css/deeplinkerp_branding.css"),
	):
		if key in context:
			context[key] = [url for url in context[key] if url.partition("?")[0] != old_asset]


def redirect_brand_asset(request, response):
	# Frappe uses the first matching redirect; the upstream brand registers these before us.
	if response.headers.get("Location", "").startswith("/assets/deeplinkerp_branding/"):
		targets = {
			"/favicon.ico": BRAND_MARK,
			"/apple-touch-icon.png": BRAND_MARK,
			"/apple-touch-icon-precomposed.png": BRAND_MARK,
			"/site.webmanifest": MANIFEST,
		}
		if request.path in targets:
			response.headers["Location"] = targets[request.path]
