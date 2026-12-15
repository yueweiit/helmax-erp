const fs=require('node:fs'),path=require('node:path');
const {chromium}=require('../../erpnext.official/node_modules/playwright');
const OUT=path.resolve(__dirname,'../output/playwright/workbook-import-20261203');
const state=JSON.parse(fs.readFileSync(path.join(OUT,'import-state.json')));
const books=JSON.parse(fs.readFileSync(path.join(OUT,'source.json')));
const rows=term=>books.flatMap(b=>b.sheets).find(s=>s.sheet.includes(term)).rows;
const company=state.maps.company.CO01;
async function main(){
 const browser=await chromium.launch({headless:true,executablePath:'/home/cst/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome',args:['--no-sandbox','--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1600,height:1000}});
 const checks=[];const snapshots={};
 function check(name,pass,details){checks.push({name,pass:Boolean(pass),details});if(!pass)console.log('FAIL',name,JSON.stringify(details));}
 async function call(method,args={}){return page.evaluate(async({method,args})=>(await frappe.call({method,args})).message,{method,args});}
 const get=(doctype,name)=>call('frappe.client.get',{doctype,name});
 const list=(doctype,filters,fields=['name'])=>call('frappe.client.get_list',{doctype,filters,fields,limit_page_length:2000});
 try{
  await page.goto('http://127.0.0.1:18116/login');await page.locator('#login_email').fill('Administrator');
  await page.locator('#login_password').fill(fs.readFileSync(path.join(__dirname,'.state/config/lab-password'),'utf8').trim());
  await page.locator('button.btn-login').click();await page.waitForFunction(()=>window.frappe?.session?.user==='Administrator',{timeout:60000});
  await page.goto('http://127.0.0.1:18116/desk/component-trade');await page.waitForFunction(()=>window.frappe?.call);
  snapshots.company=await get('Company',company);
  check('公司归属与币种',snapshots.company.default_currency==='CNY'&&snapshots.company.abbr==='ZX',company);
  for(const [sourceCode,name] of Object.entries(state.maps.groups)){const d=await get('Item Group',name);check('类别 '+sourceCode,d.custom_component_group===1&&d.is_group===0,name);}
  for(const [sourceCode,name] of Object.entries(state.maps.brands)){const d=await get('Brand',name);check('品牌原厂 '+sourceCode,d.custom_component_manufacturer===state.maps.manufacturers[sourceCode],name);}
  for(const [type,key] of [['Customer','customers'],['Supplier','suppliers']])for(const [code,name]of Object.entries(state.maps[key])){
   const d=await get(type,name);snapshots[name]=d;
   check(type+'归属 '+code,d.custom_component_company===company&&!d.disabled,{name,payment_terms:d.payment_terms});
   if(type==='Customer')check('客户信用与合规要求',d.credit_limits.some(r=>r.company===company&&Number(r.credit_limit)===10000)&&d.custom_component_require_rohs===1&&d.custom_component_require_reach===1,d.credit_limits);
  }
  const alerts=new Map(rows('库存预警').map(r=>[r.values.A,r.values]));
  for(const r of rows('物料档案')){
   const v=r.values,name=state.maps.items[v.A];if(!name)continue;
   const d=await get('Item',name);snapshots[name]=d;
   check('物料字段 '+v.A,d.item_name===v.B&&d.brand===state.maps.brands[v.D]&&d.default_manufacturer_part_no===v.E&&d.valuation_method==='FIFO'&&!d.disabled&&Number(d.custom_component_idle_days)===Number(alerts.get(v.A).E)&&d.item_defaults.some(x=>x.company===company&&x.default_warehouse===state.maps.warehouses.HQ01),{name,brand:d.brand,warehouse:d.item_defaults});
  }
  for(const code of ['IC','BR03']){
   const map=code==='IC'?state.maps.groups:state.maps.brands;
   check('补充来源映射 '+code,Boolean(map[code]),map[code]);
  }
  for(const r of rows('客户价格与信用')){
   const v=r.values,name=state.maps.prices[v.A+'|'+v.B];if(!name)continue;
   const d=await get('Item Price',name);
   check('客户精确价格 '+v.B,Number(d.price_list_rate)===Number(v.E)&&d.customer===state.maps.customers[v.A],{price:d.price_list_rate,customer:d.customer});
  }
  for(const r of rows('询价与销售报价')){
   const v=r.values,key='04-销售.xlsx/询价与销售报价/行'+r.row,name=state.maps.quotations[key];if(!name)continue;
   const d=await get('Quotation',name);snapshots[name]=d;
   const expectedNet=Math.round(Number(v.G)*Number(v.I)*100)/100;
   check('销售报价 '+name,d.company===company&&d.docstatus===0&&d.items.length===1&&Number(d.items[0].rate)===Number(v.I)&&Number(d.items[0].qty)===Number(v.G)&&Math.abs(Number(d.net_total)-expectedNet)<0.001,{rate:d.items[0].rate,qty:d.items[0].qty,net_total:d.net_total,grand_total:d.grand_total});
   const expectedTax=Math.round(expectedNet*Number(v.K)*100)/100;
   check('报价13%税额 '+name,d.taxes.some(t=>Number(t.rate)===Number(v.K)*100)&&Math.abs(Number(d.total_taxes_and_charges)-expectedTax)<0.001,{expectedTax,actualTax:d.total_taxes_and_charges});
  }
  for(const [name,item]of Object.entries(state.maps.batches)){const d=await get('Batch',item);check('批次 '+name,Boolean(d.item),{item:d.item,date_code:d.custom_component_date_code});}
  const draft=await get('Stock Reconciliation',state.maps.stockOpeningDraft);snapshots.opening=draft;
  check('期初库存保持草稿',draft.docstatus===0&&draft.company===company&&draft.items.length===6&&draft.items.every(r=>!r.allow_zero_valuation_rate),{name:draft.name,docstatus:draft.docstatus,rows:draft.items.length});
  const sle=await list('Stock Ledger Entry',{company});const gl=await list('GL Entry',{company});
  check('未生成库存台账',sle.length===0,sle.length);check('未生成总账',gl.length===0,gl.length);
  const wh=await get('Warehouse',state.maps.warehouses.HQ01);check('仓库与库位',wh.company===company&&wh.custom_component_location==='A区01',{name:wh.name,location:wh.custom_component_location});
  for(const [route,name,label]of [['customer',state.maps.customers.CUS001,'customer'],['item',state.maps.items.CL10C101JB81PNC,'item'],['quotation',Object.values(state.maps.quotations)[0],'quotation'],['stock-reconciliation',state.maps.stockOpeningDraft,'opening-draft']]){
   await page.goto('http://127.0.0.1:18116/desk/'+route+'/'+encodeURIComponent(name));
   await page.waitForFunction(name=>window.cur_frm?.doc?.name===name,name,{timeout:30000});
   await page.screenshot({path:path.join(OUT,label+'-verified.png'),fullPage:true});
   check('表单可打开 '+label,true,name);
  }
  const result={company,checked_at:new Date().toISOString(),passed:checks.filter(c=>c.pass).length,failed:checks.filter(c=>!c.pass).length,checks};
  fs.writeFileSync(path.join(OUT,'verification.json'),JSON.stringify(result,null,2));
  fs.writeFileSync(path.join(OUT,'verified-records.json'),JSON.stringify(snapshots,null,2));
  console.log('VERIFICATION',JSON.stringify({passed:result.passed,failed:result.failed}));if(result.failed)process.exitCode=1;
 }finally{await browser.close();}
}
main().catch(e=>{console.error(String(e));process.exitCode=1;});
