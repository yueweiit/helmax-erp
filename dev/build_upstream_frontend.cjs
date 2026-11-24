// Build the locked ERPNext Desk entry with the same HTML template compiler as Frappe.
const fs = require("node:fs/promises");
const path = require("node:path");
const bench = process.cwd();
const esbuild = require(path.join(bench, "apps/frappe/node_modules/esbuild"));
const html = require(path.join(bench, "apps/frappe/esbuild/frappe-html"));

async function build() {
    const assets = path.join(bench, "sites/assets");
    const result = await esbuild.build({
        entryPoints: ["apps/erpnext/erpnext/public/js/erpnext.bundle.js"],
        outdir: path.join(assets, "aji"),
        entryNames: "[name].[hash]",
        bundle: true,
        minify: true,
        metafile: true,
        target: "es2017",
        plugins: [html],
    });
    const [bundle] = Object.keys(result.metafile.outputs);
    const manifest = JSON.parse(await fs.readFile("/workspace/base-assets/assets.json", "utf8"));
    manifest["erpnext.bundle.js"] = "/assets/aji/" + path.basename(bundle);
    const temporary = path.join(assets, `assets-${process.pid}.tmp`);
    await fs.writeFile(temporary, JSON.stringify(manifest));
    await fs.rename(temporary, path.join(assets, "assets.json"));
    console.log("ERPNext Desk", manifest["erpnext.bundle.js"]);
}

build().catch((error) => {
    console.error(error);
    process.exitCode = 1;
});
