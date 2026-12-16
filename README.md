# Helmax 业务管理系统

基于 Frappe 16 和 ajiERP 的电子元器件贸易应用。工作台覆盖物料与往来单位、询比价和采购入库、批次库存、销售报价和分批发货、往来结算、财务凭证、报关、售后与经营报表。

## 本地启动

1. 准备 Docker Compose、Git、OpenSSL 和 Python 3.12 或更高版本。
2. 准备一个可挂载到容器内 `/workspace/development/frappe-bench` 的 Linux Bench。联调使用 Frappe 16.23.0、ERPNext 16.23.0 编译资源和安装好运行依赖的 Linux Python 3.14 虚拟环境。Bench 中需要有 `env/`、`apps/frappe/`（含已安装的 Node 依赖和构建资源）、`apps/erpnext/erpnext/public/dist/` 和含 `assets.json` 的 `sites/assets/`。
3. 在仓库根目录运行以下命令，最后一个参数替换成该 Bench 的实际路径。

```sh
docker pull frappe/bench:latest
docker pull mariadb:11.8
docker pull redis:7-alpine
./dev/start.sh /path/to/development/frappe-bench
```

首次启动会根据[上游版本清单](dev/upstream.lock.json)准备七个固定提交，优先从传入 Bench 的 `apps/<应用名>` 读取 Git 对象，缺少时从公开的 [Pazuma/ajiERP](https://github.com/Pazuma/ajiERP) 下载。站点安装 ERPNext、中国财务、custom_filters、桌面品牌、草稿通知和本仓库的贸易应用。再次启动运行 `./dev/start.sh`。

开发容器复用传入 Bench 的 `env/`，因此镜像必须包含该虚拟环境所指向的 Python 解释器路径。若 `frappe/bench:latest` 更新后出现解释器不存在的错误，不要修改共享虚拟环境；为兼容的本地镜像设置固定标签，并在 `dev/.env` 中添加 `COMPONENT_BENCH_IMAGE=你的镜像标签`。该镜像需要在本机可用，启动脚本不会自动拉取它。

打开 [本机工作台](http://127.0.0.1:18116)，用 `Administrator` 登录。首次启动会分别生成管理员密码和数据库密码。可在自己的终端读取管理员密码。

```sh
sed -n 's/^COMPONENT_ADMIN_PASSWORD=//p' dev/.env
```

首次登录后按向导建立公司。要运行随附演示场景，请使用公司名 `Component Trade Lab`、简称 `CTL`、国家「中国」、本位币 `CNY`、标准科目表和 2026 会计年度。演示角色由场景脚本建立，初始密码沿用该开发站点生成的管理员密码。

## 代码与验证

- [贸易应用](apps/component_trade) 包含业务单据、报表、工作台、品牌资源和集成测试。
- [本地场景](dev/scenarios) 包含各业务环节使用的模拟数据和验收脚本。
- 运行 `python3 dev/verify_flows.py` 可在配置好的联调站点执行模块集成测试。详细结果保存在 `dev/.state/`。
- 浏览器验收脚本在 `dev/verify_*.cjs`，需要本机安装 Google Chrome 和可供 Node.js 加载的 Playwright，部分脚本还需对应场景数据。

上游来源参考 [ajiERP 随附的许可文本](third_party/ajiERP/license.txt)。各上游应用的许可见其固定提交中的许可文件。
