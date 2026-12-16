const fs = require('node:fs');
const path = require('node:path');
const {chromium}=require('../../erpnext.official/node_modules/playwright');
const OUT=path.resolve(__dirname,'../output/playwright/workbook-import-20261203');
const source=JSON.parse(fs.readFileSync(path.join(OUT,'source.json')));
const ROOT='http://127.0.0.1:18116';
const COMPANY='深圳致信科技有限公司';
const statePath=path.join(OUT,'import-state.json');
const state=fs.existsSync(statePath)?JSON.parse(fs.readFileSync(statePath)): {created:[],reused:[],failures:[],deferred:[],maps:{company:{},groups:{},brands:{},manufacturers:{},departments:{},customers:{},suppliers:{},items:{},warehouses:{},prices:{},quotations:{}}};
state.failure_history=[...(state.failure_history||[]),...state.failures];state.failures=[];
const sheet=(term)=>source.flatMap(b=>b.sheets.map(s=>({...s,file:b.file}))).find(s=>s.sheet.includes(term));
const rows=(term)=>sheet(term).rows;
const stamp=()=>fs.writeFileSync(statePath,JSON.stringify(state,null,2));
function deferred(s,row,reason) {const k=s+'|'+row; const previous=state.deferred.find(x=>x.key===k);if(previous)previous.reason=reason;else state.deferred.push({key:k,sheet:s,row,reason});stamp();}
async function main(){
 const browser=await chromium.launch({headless:true,executablePath:'/home/cst/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome',args:['--no-sandbox','--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1600,height:1000}});
 async function call(method,args={}){return page.evaluate(async({method,args})=>{try{return (await frappe.call({method,args})).message;}catch(e){throw new Error(e?.responseJSON?.exception||e?.responseJSON?._server_messages||e?.message||JSON.stringify(e));}},{method,args});}
 async function list(doctype,filters={},fields=['name']){return call('frappe.client.get_list',{doctype,filters,fields,limit_page_length:2000});}
 const doc=(doctype,name)=>call('frappe.client.get',{doctype,name});
 async function ensure(doctype,filters,values={}){
  const found=await list(doctype,filters);
  if(found.length){if(found.length!==1)throw new Error('Ambiguous existing '+doctype+' '+JSON.stringify(filters));return doc(doctype,found[0].name);}
  const d=await call('frappe.client.insert',{doc:{doctype,...filters,...values}});
  state.created.push({doctype,name:d.name});stamp();return d;
 }
 async function stage(name,fn){
  if(process.env.IMPORT_STAGE&&!name.includes(process.env.IMPORT_STAGE))return;
  try {const r=await fn();console.log('PASS',name,JSON.stringify(r));}
  catch(e){state.failures.push({stage:name,error:String(e)});console.log('FAIL',name,String(e));}
  stamp();
 }
 const excelDate=(v)=>v?new Date(Date.UTC(1899,11,30)+Number(v)*86400000).toISOString().slice(0,10):null;
 try{
  await page.goto(ROOT+'/login');
  await page.locator('#login_email').fill('Administrator');
  await page.locator('#login_password').fill(fs.readFileSync(path.join(__dirname,'.state/config/lab-password'),'utf8').trim());
  await page.locator('button.btn-login').click();
  await page.waitForFunction(()=>window.frappe?.session?.user==='Administrator',{timeout:60000});
  await page.goto(ROOT+'/desk/component-trade');await page.waitForFunction(()=>window.frappe?.call);
  if(process.env.IMPORT_INSPECT==='1'){
   const info={};
   for(const dt of ['Company','Department','Item','Item Group','Brand','Warehouse','Item Price','Quotation','Customer','Supplier','Purchase Taxes and Charges Template','Sales Taxes and Charges Template']) {
    info[dt]=await page.evaluate(async(dt)=>{await frappe.model.with_doctype(dt);return frappe.get_meta(dt).fields.filter(f=>f.reqd||['abbr','create_chart_of_accounts_based_on','existing_company','chart_of_accounts','taxes','company','customer','min_qty','valid_from','valid_upto','custom_component_code'].includes(f.fieldname)).map(f=>({fieldname:f.fieldname,label:f.label,options:f.options,default:f.default,reqd:f.reqd}));},dt);
   }
   info.companies=await list('Company',{},['name','abbr','country','default_currency']);
   info.accounts=await list('Account',{company:'Helmax',is_group:0},['name','account_number','account_type']);
   info.departments=await list('Department',{},['name','company','is_group']);
   info.itemFields=await page.evaluate(()=>frappe.get_meta('Item').fields.filter(f=>f.fieldname.startsWith('custom_component')||f.fieldname.includes('safety')).map(f=>({fieldname:f.fieldname,label:f.label,options:f.options})));
   fs.writeFileSync(path.join(OUT,'site-metadata.json'),JSON.stringify(info,null,2));console.log(JSON.stringify(info));return;
  }
  // Keep source financial identity, never relabel or merge the existing Helmax ledger.
  await stage('公司与部门',async()=>{
   const company=await ensure('Company',{company_name:COMPANY},{abbr:'ZX',default_currency:'CNY',country:'China',create_chart_of_accounts_based_on:'Standard Template',chart_of_accounts:'中国企业会计准则－一般纳税人制造业（1.0）',custom_component_customer_prefix:'C',custom_component_supplier_prefix:'S'});
   state.maps.company.CO01=company.name;
   for(const r of rows('公司与部门')){
    const v=r.values;
    const d=await ensure('Department',{department_name:v.E,company:COMPANY},{is_group:0});
    state.maps.departments[v.E]=d.name;
    deferred('公司与部门',r.row,'已创建部门；负责人姓名保留在来源文件，缺人员标识及账号，未自动授权。');
   }
   return {company:company.name,departments:state.maps.departments};
  });
  await stage('类别品牌原厂',async()=>{
   const parent=await ensure('Item Group',{item_group_name:'电子元器件'},{parent_item_group:'All Item Groups',is_group:1});
   for(const r of rows('物料类别与品牌')){
    const v=r.values;
    if(!state.maps.groups[v.A]){
     const group=await ensure('Item Group',{item_group_name:v.B},{parent_item_group:parent.name,is_group:0,custom_component_group:1});
     state.maps.groups[v.A]=group.name;
    }
    if(!state.maps.brands[v.D]){
     const maker=await ensure('Manufacturer',{short_name:v.F});
     const brand=await ensure('Brand',{brand:v.E},{custom_component_manufacturer:maker.name});
     if(brand.custom_component_manufacturer!==maker.name)throw new Error('品牌已存在但原厂不同 '+v.E);
     state.maps.brands[v.D]=brand.name;state.maps.manufacturers[v.D]=maker.name;
    }
    stamp();
   }
   if(!state.maps.groups.IC){
    const group=await ensure('Item Group',{item_group_name:'集成电路（来源编码IC）'},{parent_item_group:parent.name,is_group:0,custom_component_group:1});
    state.maps.groups.IC=group.name;state.maps.importNotes={...(state.maps.importNotes||{}),group_IC:'来源工作簿中仅物料表引用IC，没有类别名称；暂按通用集成电路类别建档，名称可后续调整。'};
   }
   if(!state.maps.brands.BR03){
    const makers=await list('Manufacturer',{short_name:'原厂待补全（BR03）'});
    const maker=makers[0]?await doc('Manufacturer',makers[0].name):await ensure('Manufacturer',{short_name:'原厂待补全（BR03）'});
    const brand=await ensure('Brand',{brand:'BR03（待补全原厂）'},{custom_component_code:'B3',custom_component_manufacturer:maker.name});
    state.maps.brands.BR03=brand.name;state.maps.manufacturers.BR03=maker.name;
    state.maps.importNotes={...(state.maps.importNotes||{}),brand_BR03:'来源表没有品牌名称和原厂名称；已按BR03建立占位品牌/原厂档案，须业务确认后改为真实值。'};
   }
   return {groups:Object.keys(state.maps.groups).length,brands:Object.keys(state.maps.brands).length};
  });
  let company;
  await stage('仓库账期与价格表',async()=>{
   company=await doc('Company',COMPANY);
   await ensure('UOM',{uom_name:'PCS'},{must_be_whole_number:1});
   await ensure('UOM',{uom_name:'REEL'},{must_be_whole_number:1});
   const parent=(await list('Warehouse',{company:COMPANY,is_group:1}))[0];
   for(const r of rows('仓库与库位')){
    const v=r.values;
    const wh=await ensure('Warehouse',{warehouse_name:v.C,company:COMPANY},{parent_warehouse:parent?.name,is_group:0,custom_component_stock_state:v.F,custom_component_location:v.E});
    state.maps.warehouses[v.B]=wh.name;
    deferred('仓库与库位',r.row,'已导入仓库与物理库位 '+v.E+'；源表库位编码 '+v.D+' 保留在来源映射，保管人 '+v.G+' 缺人员映射，未自动授权。');
   }
   state.maps.terms=state.maps.terms||{};
   for(const days of new Set([...rows('客户档案').map(r=>r.values.I),...rows('供应商档案').map(r=>r.values.G)])){
    const term=await ensure('Payment Term',{payment_term_name:'月结'+days+'天'},{invoice_portion:100,due_date_based_on:'Day(s) after invoice date',credit_days:Number(days)});
    const tpl=await ensure('Payment Terms Template',{template_name:'月结'+days+'天'},{terms:[{payment_term:term.name,invoice_portion:100,due_date_based_on:'Day(s) after invoice date',credit_days:Number(days)}]});
    state.maps.terms[days]=tpl.name;
   }
   for(const [direction,flag] of [['销售','selling'],['采购','buying']])await ensure('Price List',{price_list_name:'致信-'+direction+'A'},{currency:'CNY',enabled:1,[flag]:1,custom_component_grade:'A'});
   return {warehouses:state.maps.warehouses,terms:state.maps.terms};
  });
  await stage('公司税费模板',async()=>{
   company=company||await doc('Company',COMPANY);
   // Copy the existing standard 13% template structure, mapping accounts by number.
   const accounts=await list('Account',{company:COMPANY,is_group:0},['name','account_number','account_type']);
   for(const dt of ['Purchase Taxes and Charges Template','Sales Taxes and Charges Template']){
    const base=(await list(dt,{company:'Helmax',is_default:1}))[0];
    if(!base)throw new Error('缺少已配置13%模板 '+dt);
    const template=await doc(dt,base.name);
    const taxes=[];
    for(const t of template.taxes){
     const sourceAccount=await doc('Account',t.account_head);
     const match=accounts.find(a=>a.account_number&&a.account_number===sourceAccount.account_number);
     if(!match)throw new Error('无法匹配税费科目 '+t.account_head);
     taxes.push({charge_type:t.charge_type,account_head:match.name,description:t.description,rate:t.rate,add_deduct_tax:t.add_deduct_tax,category:t.category,included_in_print_rate:t.included_in_print_rate,cost_center:company.cost_center});
    }
    if(taxes.some(t=>Number(t.rate)!==13))throw new Error('来源默认税费并非单一13%口径');
    const created=await ensure(dt,{title:dt.startsWith('Purchase')?'采购13%增值税':'销售13%增值税',company:COMPANY},{is_default:1,taxes});
    state.maps[dt]=created.name;
   }
   return {purchase:state.maps['Purchase Taxes and Charges Template'],sales:state.maps['Sales Taxes and Charges Template']};
  });
  await stage('客户供应商',async()=>{
   company=company||await doc('Company',COMPANY);
   const regions=await list('Territory',{},['name','custom_component_code']);
   const used=new Set(regions.map(r=>r.custom_component_code));
   const code=['HD','E1','E2','E3'].find(c=>!used.has(c));
   const region=await ensure('Territory',{territory_name:'华东'},{parent_territory:'All Territories',custom_component_code:code});
   if(!region.custom_component_code)throw new Error('华东区域缺编码前缀，需单独配置');
   const cg=(await list('Customer Group',{is_group:0}))[0];
   const sg=(await list('Supplier Group',{is_group:0}))[0];
   const accounts=await list('Account',{company:COMPANY,is_group:0},['name','account_number']);
   for(const [type,term] of [['Customer','客户档案'],['Supplier','供应商档案']])for(const r of rows(term)){
    const v=r.values,c=type==='Customer';
    const code=c?v.L:v.J;
    const account=accounts.find(a=>a.account_number===code);
    if(!account){deferred(term,r.row,'来源往来科目 '+code+' 在目标公司中不存在');continue;}
    const party=await ensure(type,{[type.toLowerCase()+'_name']:v.B},{
     [type.toLowerCase()+'_type']:'Company',custom_component_party:1,custom_component_short_name:v.B,custom_component_company:COMPANY,
     default_currency:c?v.G:v.F,custom_component_settlement:c?v.K:v.I,payment_terms:state.maps.terms[c?v.I:v.G],default_price_list:'致信-'+(c?'销售':'采购')+'A',
     accounts:[{company:COMPANY,account:account.name}],
     ...(c?{customer_group:cg.name,territory:region.name,custom_component_buyer_type:v.C,custom_component_require_rohs:v.N==='是'?1:0,custom_component_require_reach:v.O==='是'?1:0,credit_limits:[{company:COMPANY,credit_limit:Number(v.H)}]}:{supplier_group:sg.name,custom_component_territory:region.name}),
    });
    state.maps[c?'customers':'suppliers'][v.A]=party.name;stamp();
    deferred(term,r.row,'主体与交易条件已导入；源负责人 '+v.E+' 无有效账号映射，未分配负责人；供应商“分销商”保留原表，系统主体类型按公司登记。');
   }
   return {customers:state.maps.customers,suppliers:state.maps.suppliers};
  });
  await stage('物料',async()=>{
   company=company||await doc('Company',COMPANY);
   const countries={'日本':'Japan','韩国':'Korea, Republic of','菲律宾':'Philippines','中国台湾':'Taiwan','英国':'United Kingdom'};
   const alerts=new Map(rows('库存预警').map(r=>[r.values.A,r.values]));
   const accounts=await list('Account',{company:COMPANY,is_group:0},['name','account_number']);
   for(const r of rows('物料档案')){
    const v=r.values;
    if(!state.maps.groups[v.C]||!state.maps.brands[v.D]){deferred('物料档案',r.row,'无法解析来源类别 '+v.C+' 或品牌 '+v.D+'，不推测原厂');continue;}
    try{
     const account=v.L?accounts.find(a=>a.account_number===v.L)?.name:company.default_inventory_account;
     if(!account)throw new Error('缺存货科目配置');
     const existingItem=await list('Item',{item_code:v.A});
     let item;
     if(existingItem.length){
      item=await doc('Item',existingItem[0].name);
      const expectedGroup=state.maps.groups[v.C],expectedBrand=state.maps.brands[v.D];
      if(item.item_group!==expectedGroup||item.brand!==expectedBrand||item.default_manufacturer_part_no!==v.E)throw new Error('现有物料编码已存在但关联属性不同 '+v.A);
     }else item=await ensure('Item',{item_code:v.A},{
      item_name:v.B,item_group:state.maps.groups[v.C],brand:state.maps.brands[v.D],default_manufacturer_part_no:v.E,
      stock_uom:v.H,purchase_uom:v.H,sales_uom:v.H,custom_component_package:v.F,description:v.G,
      custom_component_rohs:v.I==='合格'?'合规':v.I,custom_component_reach:v.J==='合格'?'合规':v.J,
      valuation_method:v.K==='先进先出'?'FIFO':'Moving Average',country_of_origin:countries[v.O],
      is_stock_item:1,is_purchase_item:1,is_sales_item:1,disabled:v.Q==='启用'?0:1,
      has_batch_no:1,create_new_batch:0,safety_stock:Number(alerts.get(v.A)?.C||0),custom_component_idle_days:Number(alerts.get(v.A)?.E||180),
      item_defaults:[{company:COMPANY,default_warehouse:state.maps.warehouses.HQ01,default_inventory_account:account,expense_account:company.default_expense_account,income_account:company.default_income_account}],
     });
     state.maps.items[v.A]=item.name;stamp();
     deferred('包装与其他料号',r.row,'物料及主料号已导入；缺每REEL含PCS数量，未创建REEL换算关系。');
    }catch(e){state.failures.push({stage:'物料',row:r.row,error:String(e)});stamp();}
   }
   return state.maps.items;
  });
  await stage('客户专属价格',async()=>{
   for(const r of rows('客户价格与信用')){
    const v=r.values,customer=state.maps.customers[v.A],item=state.maps.items[v.B];
    if(!customer||!item){deferred('客户价格与信用规则',r.row,'客户或物料未导入');continue;}
    const price=await ensure('Item Price',{item_code:item,price_list:'致信-销售A',customer,currency:v.C,uom:v.D,valid_from:excelDate(v.J)},{price_list_rate:Number(v.E)});
    if(Number(price.price_list_rate)!==Number(v.E))throw new Error('已有客户价格不同，未覆盖 '+price.name);
    state.maps.prices[v.A+'|'+v.B]=price.name;
    deferred('客户价格与信用规则',r.row,'客户专属价格已导入；折扣下限/经理审批政策缺完整审批规则，不自动启用。');stamp();
   }
   return state.maps.prices;
  });
  await stage('小数单价精度',async()=>{
   // Per-field configuration: preserve component unit prices, keep total currency precision unchanged.
   for(const [dt,fields] of [['Item Price',['price_list_rate']],['Quotation Item',['rate','price_list_rate','base_rate','base_price_list_rate','net_rate','base_net_rate','stock_uom_rate','rate_with_margin','base_rate_with_margin']]]){
    for(const field of fields){
     const existing=await list('Property Setter',{doc_type:dt,field_name:field,property:'precision'});
     if(existing.length){
      const p=await doc('Property Setter',existing[0].name);
      if(Number(p.value)<6){p.value='6';await call('frappe.client.save',{doc:p});}
     }else await ensure('Property Setter',{doc_type:dt,field_name:field,property:'precision'},{doctype_or_field:'DocField',property_type:'Data',value:'6',module:'Component Trade'});
    }
   }
   return '仅报价及物料价格单价字段设为6位小数，金额合计保持原精度';
  });
  await stage('销售报价草稿',async()=>{
   const template=await doc('Sales Taxes and Charges Template',state.maps['Sales Taxes and Charges Template']);
   const taxRows=()=>template.taxes.map(t=>({charge_type:t.charge_type,account_head:t.account_head,description:t.description,rate:t.rate,cost_center:t.cost_center,included_in_print_rate:t.included_in_print_rate}));
   for(const r of rows('询价与销售报价')){
    const v=r.values,customer=state.maps.customers[v.E],item=state.maps.items[v.F];
    if(!customer||!item){deferred('询价与销售报价',r.row,'来源客户或物料无法解析，暂缓创建报价');continue;}
    const key='04-销售.xlsx/询价与销售报价/行'+r.row;
    const existing=state.maps.quotations[key];
    if(existing){
     let q=await doc('Quotation',existing);
     if(q.docstatus===0&&(!q.taxes.length||!q.taxes.some(t=>Number(t.rate)===13))){q.taxes=taxRows();q=await call('frappe.client.save',{doc:q});}
     if(q.docstatus!==0||Number(q.items[0].rate)!==Number(v.I)||Number(q.items[0].qty)!==Number(v.G))throw new Error('已有报价与来源不一致 '+existing);
     state.deferred=state.deferred.filter(x=>x.key!=='询价与销售报价|'+r.row);continue;
    }
    let quote=await ensure('Quotation',{company:COMPANY,custom_component_inquiry_ref:key},{
     quotation_to:'Customer',party_name:customer,transaction_date:excelDate(v.D),valid_till:excelDate(v.L),
     order_type:'Sales',currency:v.J,conversion_rate:1,selling_price_list:'致信-销售A',price_list_currency:v.J,plc_conversion_rate:1,
     taxes_and_charges:state.maps['Sales Taxes and Charges Template'],
     taxes:taxRows(),
     items:[{item_code:item,qty:Number(v.G),uom:v.H,conversion_factor:1,rate:Number(v.I),warehouse:state.maps.warehouses.HQ01}],
     custom_component_change_reason:'按来源表逐行导入报价草稿；原报价单号未提供，系统生成新编号。',
    });
    if(quote.docstatus===0 && Number(quote.items[0].rate)!==Number(v.I)){
     quote.items[0].rate=Number(v.I);quote.items[0].price_list_rate=Number(v.I);
     quote=await call('frappe.client.save',{doc:quote});
    }
    if(quote.docstatus!==0||Number(quote.items[0].rate)!==Number(v.I)||Number(quote.items[0].qty)!==Number(v.G))throw new Error('报价草稿数据与来源不一致 '+quote.name);
    state.maps.quotations[key]=quote.name;stamp();
    state.deferred=state.deferred.filter(x=>x.key!=='询价与销售报价|'+r.row);
   }
   return state.maps.quotations;
  });
  await stage('批次档案与期初草稿',async()=>{
   state.maps.batches=state.maps.batches||{};
   const stockRows=[];
   for(const r of rows('批次期初结存')){
    const v=r.values,item=state.maps.items[v.E];
    if(!item||!v.F)continue;
    const batch=await ensure('Batch',{batch_id:v.F},{item,custom_component_original_lot:v.G,custom_component_date_code:v.H});
    if(batch.item!==item)throw new Error('批次编号已属于其他物料 '+v.F);
    state.maps.batches[v.F]=batch.name;stamp();
    if(v.K)stockRows.push({item_code:item,warehouse:state.maps.warehouses[v.C],qty:Number(v.K),batch_no:batch.name,use_serial_batch_fields:1,valuation_rate:null,allow_zero_valuation_rate:0});
   }
   if(stockRows.length){
    const reason='来源03-库存.xlsx期初结存；待补成本，禁止以零成本提交。';
    const temporary=(await list('Account',{company:COMPANY,account_number:'999901',is_group:0}))[0];
    if(!temporary)throw new Error('缺少期初临时平衡科目');
    const reconciliation=await ensure('Stock Reconciliation',{company:COMPANY,custom_component_change_reason:reason},{purpose:'Opening Stock',expense_account:temporary.name,posting_date:excelDate(rows('批次期初结存')[0].values.A),posting_time:'00:00:00',items:stockRows});
    if(reconciliation.docstatus!==0)throw new Error('期初记录应保持草稿');
    state.maps.stockOpeningDraft=reconciliation.name;
   }
   return {batches:state.maps.batches,draft:state.maps.stockOpeningDraft,submitted:false};
  });
  // Record incomplete source rows instead of manufacturing operational facts.
  for(const term of ['询价与阶梯报价','批次期初结存','分批发货明细','人员与岗位','联系地址与开票'])for(const r of rows(term)){
   const reasons={
    '询价与阶梯报价':'缺供应商/来源单号，且物料不在物料档案中，未生成询价或供应商报价。',
    '批次期初结存':'缺库存成本/金额；最后一行还缺数量，未创建库存台账或零成本期初。',
    '分批发货明细':'来源销售订单未提供，无法建立有效出库链路。',
    '人员与岗位':'未提供邮箱及人员标识/完整部门，不编造账号或授权。',
    '联系地址与开票':'CSU001 与客户编码CUS001不一致，且地址缺失，不自行更正客商归属。',
    '询价与销售报价':'未提供报价单号/分组依据，保留来源行，暂不生成或提交报价单。',
   };deferred(term,r.row,reasons[term]);
  }
  await page.goto(ROOT+'/desk/item');await page.waitForTimeout(1500);await page.screenshot({path:path.join(OUT,'items-after-import.png'),fullPage:true});
  state.completed_at=new Date().toISOString();stamp();
  console.log('SUMMARY',JSON.stringify({created:state.created.length,maps:state.maps,failures:state.failures,deferred:state.deferred.length}));
 }finally{stamp();await browser.close();}
}
main().catch(e=>{console.error(String(e));process.exitCode=1;});
