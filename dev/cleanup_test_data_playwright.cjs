// Clean explicitly identified local test records through browser-authenticated Frappe APIs.
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');
const root = 'http://127.0.0.1:18116';
const out = path.resolve(__dirname, '../output/playwright/test-cleanup-20261203' + (process.env.CLEANUP_RUN ? '-' + process.env.CLEANUP_RUN : ''));
const manifest = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../output/playwright/business-data/manifest.json')));
const types = [
 'China Input Tax Deduction Batch','Component Claim Settlement','Component Factory Claim','Issue',
 'China Tax Invoice','China Tax Invoice Request','Bank Transaction','Payment Entry',
 'Component Customs Declaration','Landed Cost Voucher','Journal Entry','China Accounting Voucher','Purchase Invoice','Sales Invoice',
 'Delivery Note','Pick List','Stock Entry','Stock Reconciliation','Component Goods Arrival',
 'Purchase Receipt','Purchase Order','Sales Order','Material Request','Supplier Quotation',
 'Request for Quotation','Quotation','Opportunity','Component Expense Request',
 'Component Approval Request','Batch','Item Alternative','Item Price','Item Manufacturer',
 'Bank Account','Contact','Address','Item','Customer','Supplier','Component Approval Rule',
 'Employee','User Permission','Warehouse','Price List','Payment Terms Template','Payment Term',
 'Brand','Manufacturer','Item Group','Territory','Bank',
];
const testText = /测试|模拟|PW-UAT|PW-|pw-.*@example\.invalid/i;
const protectedTypes = new Set(['Component Approval Request']);
const transactional = new Set(types.slice(0, types.indexOf('Component Approval Request')));
async function main() {
 fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({executablePath:'/home/cst/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome',headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
 const page=await browser.newPage();
const result={site:root,mode:process.env.CLEANUP_DISABLE==='1'?'disable':process.env.CLEANUP_APPLY==='1'?'apply':'inventory',inventory:{},targets:[],deleted:[],cancelled:[],disabled:[],blocked:[],errors:[]};
 const persist=()=>fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2));
 async function call(method,args={}) {
  return page.evaluate(async ({method,args})=>{
   try {const r=await frappe.call({method,args});return r.message;}
   catch(e) {throw new Error(e?.responseJSON?.exception || e?.responseJSON?._server_messages || e?.message || JSON.stringify(e));}
  },{method,args});
 }
 try {
  await page.goto(root+'/login');
  await page.locator('#login_email').fill('Administrator');
  await page.locator('#login_password').fill(fs.readFileSync(path.join(__dirname,'.state/config/lab-password'),'utf8').trim());
  await page.locator('button.btn-login').click();
  await page.waitForFunction(()=>window.frappe?.session?.user==='Administrator',{timeout:60000});
  await page.goto(root+'/desk/component-trade');
  await page.waitForFunction(()=>window.frappe?.call);
  const docs=[];
  for(const type of types) {
   try {
    const rows=await call('frappe.client.get_list',{doctype:type,fields:['name'],limit_page_length:2000});
    result.inventory[type]=rows.length;
    for(const row of rows) docs.push(await call('frappe.client.get',{doctype:type,name:row.name}));
   } catch(e) {result.errors.push({type,error:String(e)});}
  }
  const known=new Set(Object.values(manifest.flows));
  const masterIds=new Set([...manifest.masters.items.map(x=>x.name),...manifest.masters.customers,...manifest.masters.suppliers]);
  const targets=new Map();
  for(const d of docs) {
   // Only human-entered identity/description fields; never match arbitrary nested labels.
   const identity=[d.name,d.item_name,d.customer_name,d.supplier_name,d.warehouse_name,d.brand,d.short_name,d.first_name,d.address_title,d.remarks,d.description,d.custom_component_change_reason,d.subject,d.account_name,d.template_name,d.payment_term_name,d.price_list_name,d.manufacturer_part_no].filter(Boolean).join(' ');
   if(known.has(d.name)||masterIds.has(d.name)||testText.test(identity)) targets.set(d.doctype+'|'+d.name,d);
  }
  // Include dependent business documents and link records, never shared standard configuration.
  const dependent=new Set([...transactional,'Batch','Item Alternative','Item Price','Item Manufacturer','Bank Account','Address','Contact','User Permission','Component Approval Request']);
  let changed=true;
  while(changed) {
   changed=false;
   const ids=new Set([...targets.values()].map(d=>d.name));
   function hasRef(v) {if(typeof v==='string')return ids.has(v);if(Array.isArray(v))return v.some(hasRef);if(v&&typeof v==='object')return Object.entries(v).some(([k,x])=>!['name','owner','modified_by','parent','doctype'].includes(k)&&hasRef(x));return false;}
   for(const d of docs) if(dependent.has(d.doctype)&&!targets.has(d.doctype+'|'+d.name)&&hasRef(d)) {targets.set(d.doctype+'|'+d.name,d);changed=true;}
  }
  result.targets=[...targets.values()].map(d=>({doctype:d.doctype,name:d.name,docstatus:d.docstatus}));
  fs.writeFileSync(path.join(out,'target-snapshot.json'),JSON.stringify([...targets.values()],null,2));
  persist();
  console.log('INVENTORY',JSON.stringify({counts:result.inventory,targets:result.targets,errors:result.errors}));
  if(result.mode==='disable') {
   const fields={Item:['disabled',1],Customer:['disabled',1],Supplier:['disabled',1],'Component Approval Rule':['active',0]};
   for(const d of targets.values())if(fields[d.doctype]) {
    const [field,value]=fields[d.doctype];
    try {
     const current=await call('frappe.client.get',{doctype:d.doctype,name:d.name});
     current[field]=value;
     await call('frappe.client.save',{doc:current});
     const verified=await call('frappe.client.get',{doctype:d.doctype,name:d.name});
     if(Number(verified[field])!==value)throw new Error('停用后核对失败');
     result.disabled.push({doctype:d.doctype,name:d.name,field,value});
    } catch(e){result.blocked.push({doctype:d.doctype,name:d.name,error:String(e)});}
    persist();
   }
   console.log('DISABLED',JSON.stringify({disabled:result.disabled,blocked:result.blocked}));
   return;
  }
  if(result.mode!=='apply')return;
  const pending=[...targets.values()].filter(d=>!protectedTypes.has(d.doctype));
  for(let pass=0;pass<5&&pending.length;pass++) {
   let progress=0;
   for(const type of types) for(const d of [...pending].filter(x=>x.doctype===type)) {
    try {
     let current=await call('frappe.client.get',{doctype:type,name:d.name});
     if(current.docstatus===1) {
      await call('component_trade.audit.cancel_with_reason',{doctype:type,name:d.name,reason:'清理已备份测试数据，用户授权于2026-12-03'});
      result.cancelled.push({doctype:type,name:d.name});
     }
     await call('frappe.client.delete',{doctype:type,name:d.name});
     pending.splice(pending.indexOf(d),1);progress++;
     result.deleted.push({doctype:type,name:d.name});
     console.log('DELETED',type,d.name);persist();
    } catch(e) {d.cleanup_error=String(e);}
   }
   console.log('PASS',pass+1,'deleted',progress,'remaining',pending.length);
   if(!progress)break;
  }
  result.blocked=pending.map(d=>({doctype:d.doctype,name:d.name,error:d.cleanup_error}));
  for(const d of targets.values())if(protectedTypes.has(d.doctype))result.blocked.push({doctype:d.doctype,name:d.name,error:'系统要求保留审批历史，不删除'});
  persist();
  console.log('SUMMARY',JSON.stringify({deleted:result.deleted.length,cancelled:result.cancelled.length,blocked:result.blocked}));
 } finally {persist();await browser.close();}
}
main().catch(e=>{console.error(String(e));process.exitCode=1;});
