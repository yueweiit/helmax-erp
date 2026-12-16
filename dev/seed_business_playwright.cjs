// Browser-driven local UAT data preparation. Never prints authentication secrets.
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');
const ROOT = 'http://127.0.0.1:18116';
const OUT = path.resolve(__dirname, '../output/playwright/business-data');
const TAG = 'PW-UAT-20261129';
const crypto = require('node:crypto');

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({
    executablePath: '/home/cst/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome',
    headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  const result = { tag: TAG, records: [], checks: [], failures: [] };
  async function call(method, args = {}) {
    return page.evaluate(async ({ method, args }) => {
      try {
        const r = await frappe.call({ method, args });
        return r.message;
      } catch (e) {
        throw new Error(e?.responseJSON?.exception || JSON.stringify(e));
      }
    }, { method, args });
  }
  async function list(doctype, fields = ['name'], filters = {}) {
    return call('frappe.client.get_list', { doctype, fields, filters, limit_page_length: 500 });
  }
  async function doc(doctype, name) { return call('frappe.client.get', { doctype, name }); }
  async function ensure(doctype, filters, values) {
    const found = await list(doctype, ['name'], filters);
    if (found.length) return doc(doctype, found[0].name);
    const d = await call('frappe.client.insert', { doc: { doctype, ...filters, ...values } });
    result.records.push({ doctype, name: d.name });
    return d;
  }
  async function save(d) { return call('frappe.client.save', { doc: d }); }
  async function submit(d) {
    return d.docstatus === 1 ? d : call('frappe.client.submit', { doc: d });
  }
  async function stage(name, fn) {
    if(process.env.PW_STAGE && !name.includes(process.env.PW_STAGE)) return null;
    try { const details = await fn(); result.checks.push({ name, passed: true, details }); console.log('PASS', name, JSON.stringify(details)); return details; }
    catch (e) { result.failures.push({ stage: name, error: e.message }); console.log('FAIL', name, e.message); return null; }
    finally { fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(result, null, 2)); }
  }
  try {
    await page.goto(ROOT + '/login');
    await page.locator('#login_email').fill('Administrator');
    await page.locator('#login_password').fill(fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim());
    await page.locator('button.btn-login').click();
    await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 30000 });
    await page.goto(ROOT + '/desk/component-trade');
    await page.waitForFunction(() => window.frappe?.call);
    const types = ['Company','Item Group','Brand','Manufacturer','UOM','Item','Customer','Supplier',
      'Address','Contact','Warehouse','Price List','Item Price','Payment Terms Template',
      'Purchase Taxes and Charges Template','Sales Taxes and Charges Template','Item Tax Template',
      'Bank Account','Component Approval Rule','Purchase Order','Sales Order','Purchase Receipt',
      'Sales Invoice','Purchase Invoice','China Accounting Voucher'];
    result.inventory = {};
    for (const type of types) {
      try { const rows = await list(type); result.inventory[type] = { count: rows.length, sample: rows.slice(0, 5) }; }
      catch (e) { result.inventory[type] = { error: e.message }; }
    }
    result.configuration = {};
    result.configuration.company = await doc('Company', 'Helmax');
    result.configuration.accounts = await list('Account', ['name','account_type','root_type','is_group'], {company:'Helmax'});
    result.configuration.fiscalYears = await list('Fiscal Year', ['name','year_start_date','year_end_date']);
    result.configuration.settings = {};
    for (const dt of ['Stock Settings','Accounts Settings','Selling Settings','Buying Settings']) {
      result.configuration.settings[dt] = await doc(dt, dt);
    }
    if(process.env.PW_DIAG==='1'){
      const u=await doc('User','pw-review@example.invalid'); console.log('users',JSON.stringify({name:u.name,roles:u.roles.map(r=>r.role),enabled:u.enabled,user_type:u.user_type}));
      console.log('employees',JSON.stringify(await list('Employee',['name','user_id','company','status'])));
      console.log('finance',JSON.stringify(await doc('China Finance Settings','Helmax')));
      console.log('cash templates',JSON.stringify(await list('China Financial Statement Template',['name','statement_type','effective_from','effective_to'])));
      console.log('monthly readiness',JSON.stringify(await call('china_finance.services.closing.preview_closing_checks',{company:'Helmax',from_date:'2026-10-01',to_date:'2026-10-31'})));
      return;
    }
    if (process.env.PW_AUDIT_ONLY === '1') return;
    const COMPANY = 'Helmax', DAY = '2026-11-29', DUE = '2026-12-06';
    let company = await doc('Company', COMPANY);
    const existingManifest = path.join(OUT, 'manifest.json');
    const manifest = fs.existsSync(existingManifest) ? JSON.parse(fs.readFileSync(existingManifest, 'utf8')) : { tag: TAG, masters: {}, flows: {} };
    function checkpoint() { fs.writeFileSync(existingManifest, JSON.stringify(manifest, null, 2)); }
    const masters = manifest.masters;
    await stage('基础字典、仓库、税率、银行及账期', async () => {
      for (const uom of ['PCS', 'REEL', 'TRAY']) await ensure('UOM', { uom_name: uom }, { must_be_whole_number: 1 });
      for (const [label, code] of [['集成电路','IC'],['被动器件','PS'],['连接器','CN'],['分立器件','DS']]) {
        await ensure('Item Group', { item_group_name: '测试-' + label }, { parent_item_group:'All Item Groups', is_group:0, custom_component_group:1, custom_component_code:code });
      }
      for (const [label, code] of [['晶芯','JX'],['元芯','YX'],['联芯','LX']]) {
        const maker = await ensure('Manufacturer', {short_name:label+'原厂（测试）'}, {});
        await ensure('Brand', {brand:label+'（测试）'}, {custom_component_code:code,custom_component_manufacturer:maker.name});
      }
      for (const [name, code] of [['华南','GD'],['华东','HD'],['海外','OS']]) {
        await ensure('Territory', {territory_name:name+'（测试）'}, {parent_territory:'All Territories',custom_component_code:code});
      }
      const parent = (await list('Warehouse',['name'],{company:COMPANY,is_group:1}))[0].name;
      masters.warehouses = {};
      for (const name of ['合格仓','待检仓','不良品仓','退货隔离仓','中转仓']) {
        const wh = await ensure('Warehouse',{warehouse_name:'测试-'+name,company:COMPANY},{parent_warehouse:parent,is_group:0,account:company.default_inventory_account});
        const state=name==='待检仓'?'待检冻结':['不良品仓','退货隔离仓'].includes(name)?'不合格':'可用';
        if(wh.custom_component_stock_state!==state){wh.custom_component_stock_state=state;await save(wh);}
        masters.warehouses[name] = wh.name;
      }
      const term = await ensure('Payment Term',{payment_term_name:'测试-月结30天'},{invoice_portion:100,due_date_based_on:'Day(s) after invoice date',credit_days:30});
      masters.terms = (await ensure('Payment Terms Template',{template_name:'测试-月结30天'},{terms:[{payment_term:term.name,invoice_portion:100,due_date_based_on:'Day(s) after invoice date',credit_days:30}]})).name;
      for (const [field, label] of [['buying','采购'],['selling','销售']]) for (const grade of ['A','B','C']) {
        await ensure('Price List',{price_list_name:`测试-${label}${grade}`},{currency:'CNY',enabled:1,[field]:1,custom_component_grade:grade});
      }
      masters.buyTax = (await list('Purchase Taxes and Charges Template',['name'],{company:COMPANY}))[0].name;
      masters.sellTax = (await list('Sales Taxes and Charges Template',['name'],{company:COMPANY}))[0].name;
      for (const [type,name] of [['Purchase Taxes and Charges Template',masters.buyTax],['Sales Taxes and Charges Template',masters.sellTax]]) {
        const template=await doc(type,name); if (!template.is_default) { template.is_default=1; await save(template); }
      }
      masters.itemTaxes = (await list('Item Tax Template',['name'],{company:COMPANY})).map(r=>r.name);
      masters.bank = (await ensure('Bank',{bank_name:'测试银行（模拟数据）'},{})).name;
      masters.bankAccount = (await ensure('Bank Account',{account_name:'测试-Helmax结算户'},{bank:masters.bank,bank_account_no:'TEST-HELMax-0001',is_company_account:1,company:COMPANY,account:company.default_bank_account})).name;
      checkpoint(); return {warehouses:Object.keys(masters.warehouses).length,terms:masters.terms,bankAccount:masters.bankAccount};
    });
    await stage('客户、供应商、地址、联系人和开票银行', async () => {
      masters.customers = []; masters.suppliers = [];
      const cg = (await list('Customer Group',['name'],{is_group:0}))[0].name;
      const sg = (await list('Supplier Group',['name'],{is_group:0}))[0].name;
      for (const type of ['Customer','Supplier']) for (let i=0;i<3;i++) {
        const isCustomer = type === 'Customer', key = type.toLowerCase()+'_name';
        let party = await ensure(type, {[key]:`测试-${isCustomer?'客户':'供应商'}${i+1}（模拟）`}, {
          [type.toLowerCase()+'_type']:'Company',custom_component_party:1,custom_component_short_name:`测试${isCustomer?'客':'供'}${i+1}`,
          custom_component_company:COMPANY,custom_component_settlement:'电汇',default_currency:'CNY',
          payment_terms:masters.terms,default_price_list:`测试-${isCustomer?'销售':'采购'}${'ABC'[i]}`,
          tax_id:`TEST-${isCustomer?'CUSTOMER':'SUPPLIER'}-${i+1}`,custom_component_tax_kind:isCustomer?'数电专用发票':undefined,
          ...(isCustomer?{customer_group:cg,territory:['华南','华东','海外'][i]+'（测试）',custom_component_buyer_type:['贸易商','终端工厂','分销商'][i],credit_limits:[{company:COMPANY,credit_limit:1000000}]}:
            {supplier_group:sg,custom_component_territory:['华南','华东','海外'][i]+'（测试）',custom_component_credit:1000000}),
          accounts:[{company:COMPANY,account:isCustomer?company.default_receivable_account:company.default_payable_account}],
        });
        const link = [{link_doctype:type,link_name:party.name}];
        const address = await ensure('Address',{address_title:party[key],address_type:'Billing'},{address_line1:'测试路100号（模拟地址）',city:'深圳',state:'广东',country:'China',pincode:'518000',is_primary_address:1,is_shipping_address:1,links:link});
        const contact = await ensure('Contact',{first_name:`测试${isCustomer?'客户':'供应商'}联系人${i+1}`},{is_primary_contact:1,links:link,email_ids:[{email_id:`${isCustomer?'customer':'supplier'}${i+1}@example.invalid`,is_primary:1}],phone_nos:[{phone:`13800000${isCustomer?'1':'2'}0${i+1}`,is_primary_mobile_no:1}]});
        const bank = await ensure('Bank Account',{account_name:`测试-${type}-${party.name}`},{bank:masters.bank,bank_account_no:`TEST-${party.name}-0001`,party_type:type,party:party.name,is_company_account:0});
        party[type.toLowerCase()+'_primary_address'] = address.name;
        party[type.toLowerCase()+'_primary_contact'] = contact.name;
        party.custom_component_tax_bank = bank.name;
        await save(party);
        (isCustomer?masters.customers:masters.suppliers).push(party.name);
        checkpoint();
      }
      masters.companyAddress = (await ensure('Address',{address_title:'测试-Helmax公司地址',address_type:'Billing'},{address_line1:'测试园区1号（模拟地址）',city:'深圳',country:'China',is_primary_address:1,is_shipping_address:1,is_your_company_address:1,links:[{link_doctype:'Company',link_name:COMPANY}]})).name;
      checkpoint(); return {customers:masters.customers,suppliers:masters.suppliers};
    });
    await stage('物料及品牌原厂、包装换算、批次、合规和价格', async () => {
      masters.items = [];
      const specs = [
        ['LDO33-A','3.3V稳压器','集成电路','晶芯','SOT-23',10],['LDO33-B','3.3V替代稳压器','集成电路','元芯','SOT-23',9],
        ['MCU32','32位微控制器','集成电路','联芯','LQFP-48',18],['R10K','10K电阻','被动器件','晶芯','0603',0.1],
        ['C100N','100nF电容','被动器件','元芯','0402',0.2],['CON10','10针连接器','连接器','联芯','2.54mm',2],
        ['MOS30','30V MOS管','分立器件','晶芯','SOT-23',1.5],['DIODE','肖特基二极管','分立器件','元芯','SMA',0.5],
        ['FIFO','先进先出测试料','集成电路','晶芯','SOIC-8',5],['AVG','移动平均测试料','集成电路','元芯','SOIC-8',5],
      ];
      for (const [mpn,title,group,brand,pkg,rate] of specs) {
        const item = await ensure('Item',{default_manufacturer_part_no:'PW-'+mpn,brand:brand+'（测试）'},{
          item_name:'测试-'+title,item_group:'测试-'+group,stock_uom:'PCS',purchase_uom:'PCS',sales_uom:'PCS',
          custom_component_pack_uom:'REEL',uoms:[{uom:'PCS',conversion_factor:1},{uom:'REEL',conversion_factor:1000},{uom:'TRAY',conversion_factor:100}],
          custom_component_package:pkg,description:`${TAG} 模拟电子元器件；用于采购、库存、销售及追溯验证`,
          custom_component_rohs:'合规',custom_component_reach:'合规',country_of_origin:'China',
          has_batch_no:1,create_new_batch:1,batch_number_series:'PW-BATCH-.#####',shelf_life_in_days:730,safety_stock:50,
          valuation_method:mpn==='AVG'?'Moving Average':'FIFO',is_stock_item:1,is_purchase_item:1,is_sales_item:1,allow_alternative_item:1,
          item_defaults:[{company:COMPANY,default_warehouse:masters.warehouses['合格仓'],expense_account:company.default_expense_account,income_account:company.default_income_account}],
          supplier_items:masters.suppliers.map((supplier,i)=>({supplier,supplier_part_no:`PW-${mpn}-S${i+1}`})),
        });
        for (const [direction,mult] of [['采购',1],['销售',1.5]]) for (const [i,grade] of ['A','B','C'].entries()) {
          await ensure('Item Price',{item_code:item.name,price_list:`测试-${direction}${grade}`},{uom:'PCS',currency:'CNY',price_list_rate:Number((rate*mult*(1+i*0.05)).toFixed(4))});
        }
        masters.items.push({name:item.name,mpn,rate}); checkpoint();
      }
      for (const it of masters.items.slice(0,2)) { const d=await doc('Item',it.name); if(!d.allow_alternative_item) {d.allow_alternative_item=1;await save(d);} }
      await ensure('Item Alternative',{item_code:masters.items[0].name,alternative_item_code:masters.items[1].name},{two_way:1});
      await ensure('Customs Tariff Number',{tariff_number:'8542399000'},{description:'测试-其他集成电路'});
      for (const it of masters.items) { const d = await doc('Item',it.name); d.customs_tariff_number='8542399000'; await save(d); }
      checkpoint(); return {items:masters.items.length,prices:masters.items.length*6};
    });
    await stage('公司业务参数与独立财务测试岗位', async () => {
      const settings = await ensure('China Finance Settings',{company:COMPANY},{activation_date:'2026-01-01',enabled:1});
      masters.financeSettings=settings.name;
      const secretPath = path.join(OUT,'.credentials.json');
      let credentials = fs.existsSync(secretPath)?JSON.parse(fs.readFileSync(secretPath,'utf8')):{};
      for (const [id,label,role] of [['review','测试财务复核','China Finance Auditor'],['post','测试财务记账','China Finance Manager']]) {
        const email=`pw-${id}@example.invalid`;
        if (!credentials[email]) credentials[email]=crypto.randomBytes(24).toString('base64url');
        await ensure('User',{email},{first_name:label,enabled:1,send_welcome_email:0,new_password:credentials[email],roles:[{role:'System Manager'},{role}]});
      }
      fs.writeFileSync(secretPath,JSON.stringify(credentials),{mode:0o600});
      company=await doc('Company',COMPANY);
      company.custom_component_receiving=1; company.custom_component_defer_gl=1;
      company.custom_component_tax_control=1; company.custom_component_month_close=1;
      company.tax_id=company.tax_id||'TEST-HELMAX-TAX-ID';
      await save(company);
      const ss=await doc('Stock Settings','Stock Settings');
      ss.enable_serial_and_batch_no_for_item=1; ss.use_serial_batch_fields=1; await save(ss);
      checkpoint(); return {company:COMPANY,receiving:true,deferredPosting:true,taxControl:true};
    });
    // Flow checks below use the same whitelisted operations as Desk buttons.
    const WH=masters.warehouses['合格仓'];
    const item=masters.items?.[0];
    const flows=manifest.flows;
    async function tracked(key,type,filters,factory,finalize=true) {
      let d;
      if(flows[key]) d=await doc(type,flows[key]);
      else {
        const found=await list(type,['name'],filters);
        d=found.length?await doc(type,found[0].name):await factory();
        if(d.__islocal || !d.name || d.name.startsWith('new-')) {
          d=await call('frappe.client.insert',{doc:d});
        }
        flows[key]=d.name; checkpoint();
      }
      if(finalize) d=await submit(d);
      return d;
    }
    async function insert(d) {
      const created=await call('frappe.client.insert',{doc:d});
      result.records.push({doctype:created.doctype,name:created.name}); return created;
    }
    const line=(it,qty,rate)=>({item_code:it.name,qty,rate,uom:'PCS',conversion_factor:1,warehouse:WH,schedule_date:DUE,delivery_date:DUE});
    let reviewPage,postPage;
    async function financePage(id) {
      const p=await browser.newPage();
      const credentials=JSON.parse(fs.readFileSync(path.join(OUT,'.credentials.json'),'utf8'));
      await p.goto(ROOT+'/login'); await p.locator('#login_email').fill(`pw-${id}@example.invalid`);
      await p.locator('#login_password').fill(credentials[`pw-${id}@example.invalid`]);
      await p.locator('button.btn-login').click();
      await p.waitForFunction(() => window.frappe?.session?.user && frappe.session.user!=='Guest');
      return p;
    }
    async function financialCall(p,method,args) {
      return p.evaluate(async ({method,args})=>{
        try {return (await frappe.call({method,args})).message;}
        catch(e){throw new Error(e?.responseJSON?.exception||JSON.stringify(e));}
      },{method,args});
    }
    async function postSource(source) {
      const vouchers=await list('China Accounting Voucher',['name'],{source_key:`Posting|${source.doctype}|${source.name}`});
      if(!vouchers.length&&source.doctype==='Stock Entry'&&['Repack','Material Transfer'].includes(source.purpose)&&!source.total_additional_costs) {
        const entries=await list('Stock Ledger Entry',['stock_value_difference'],{voucher_type:source.doctype,voucher_no:source.name,is_cancelled:0});
        if(entries.length&&Math.abs(entries.reduce((sum,r)=>sum+r.stock_value_difference,0))<.01) return '无金额分录：库存内部流转';
      }
      if(!vouchers.length) throw new Error('未生成来源凭证 '+source.name);
      const name=vouchers[0].name;
      let v=await doc('China Accounting Voucher',name);
      if(v.custom_component_review_state!=='已过账') {
        reviewPage ||= await financePage('review'); postPage ||= await financePage('post');
        await financialCall(reviewPage,'component_trade.finance.review',{name,reason:TAG+' 核对来源、数量、税额及科目'});
        await financialCall(postPage,'component_trade.finance.post',{name});
        v=await doc('China Accounting Voucher',name);
      }
      if(v.custom_component_review_state!=='已过账') throw new Error('凭证未正式过账 '+name);
      return name;
    }
    await stage('采购订单界面：供应商自动带出地址联系人',async()=>{
      await page.evaluate(()=>frappe.new_doc('Purchase Order'));
      await page.waitForFunction(()=>window.cur_frm?.doctype==='Purchase Order'&&cur_frm.is_new());
      await page.evaluate(async ({supplier,company})=>{await cur_frm.set_value('company',company);await cur_frm.set_value('supplier',supplier); await new Promise(r=>frappe.after_ajax(r));},{supplier:masters.suppliers[0],company:COMPANY});
      await page.waitForFunction(()=>cur_frm.doc.supplier_address&&cur_frm.doc.contact_person,{timeout:10000}).catch(()=>{});
      const values=await page.evaluate(()=>({supplier:cur_frm.doc.supplier,address:cur_frm.doc.supplier_address,contact:cur_frm.doc.contact_person,shipping:cur_frm.doc.shipping_address,billing:cur_frm.doc.billing_address}));
      await page.screenshot({path:path.join(OUT,'purchase-supplier-defaults.png'),fullPage:true});
      if(!values.address||!values.contact) throw new Error('选择供应商未自动带出地址/联系人 '+JSON.stringify(values));
      return values;
    });
    await stage('采购询价→供应商报价→采购订单→分批验收→合格入库→财务过账',async()=>{
      if(!item) throw new Error('物料准备未完成');
      const rfq=await tracked('rfq','Request for Quotation',{subject:TAG+' 采购询价'},()=>insert({doctype:'Request for Quotation',subject:TAG+' 采购询价',company:COMPANY,transaction_date:DAY,message_for_supplier:'模拟询价，请勿发送外部邮件',suppliers:masters.suppliers.slice(0,2).map(supplier=>({supplier,send_email:0})),items:[line(item,100,10)]}));
      let quote=await tracked('supplierQuote','Supplier Quotation',{quotation_number:TAG+' 报价'},async()=>{
        const q=await call('erpnext.buying.doctype.request_for_quotation.request_for_quotation.make_supplier_quotation_from_rfq',{source_name:rfq.name,for_supplier:masters.suppliers[0]});
        q.quotation_number=TAG+' 报价';q.valid_till=DUE;
        q.items[0].rate=10;q.items[0].qty=100;q.items[0].custom_component_price_break=100;
        return insert(q);
      });
      let po=await tracked('purchaseOrder','Purchase Order',{custom_component_change_reason:TAG+' 采购主链'},async()=>{
        const p=await call('erpnext.buying.doctype.supplier_quotation.supplier_quotation.make_purchase_order',{source_name:quote.name});
        p.custom_component_change_reason=TAG+' 采购主链';p.schedule_date=DUE;p.items[0].schedule_date=DUE;p.items[0].warehouse=WH;
        return insert(p);
      });
      for(const [i,qty] of [60,40].entries()) {
        const arrival=await tracked('arrival'+i,'Component Goods Arrival',{purchase_order:po.name,remarks:TAG+' 批次'+i},async()=>{
          const n=await call('component_trade.receiving.prepare_notice',{order:po.name});
          n.remarks=TAG+' 批次'+i;n.arrival_on=DAY;
          Object.assign(n.lines[0],{notified:qty,arrived:qty,qualified:qty,rejected:0,original_lot:TAG+'-LOT-'+i,date_code:'2648',manufactured_on:'2026-11-01'});
          return insert(n);
        });
        const receipt=await doc('Purchase Receipt',arrival.receipt);
        flows['receipt'+i]=receipt.name;flows['batch'+i]=receipt.items[0].batch_no;checkpoint();
        await postSource(receipt);
      }
      po=await doc('Purchase Order',po.name);
      if(po.items[0].received_qty!==100||po.items[0].custom_component_pending_qty!==0) throw new Error('到货数量未正确回写');
      return {rfq:rfq.name,quotation:quote.name,order:po.name,received:100,pending:0,receipts:[flows.receipt0,flows.receipt1]};
    });
    await stage('采购到票→应付确认→付款核销',async()=>{
      const pi=await tracked('purchaseInvoice','Purchase Invoice',{bill_no:TAG+' 采购发票'},async()=>{
        const p=await call('erpnext.stock.doctype.purchase_receipt.purchase_receipt.make_purchase_invoice',{source_name:flows.receipt0});
        p.bill_no=TAG+' 采购发票';p.bill_date=DAY;p.posting_date=DAY;p.set_posting_time=1; return insert(p);
      });
      await postSource(pi);
      const pe=await tracked('supplierPayment','Payment Entry',{reference_no:TAG+' 付款'},async()=>{
        const p=await call('erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry',{dt:pi.doctype,dn:pi.name,bank_account:company.default_bank_account});
        p.reference_no=TAG+' 付款';p.reference_date=DAY;p.posting_date=DAY;return insert(p);
      });
      await postSource(pe);
      const after=await doc(pi.doctype,pi.name);
      if(Math.abs(after.outstanding_amount)>0.01) throw new Error('付款核销后仍有应付余额');
      return {invoice:pi.name,payment:pe.name,outstanding:after.outstanding_amount};
    });
    await stage('客户询价→销售报价→销售订单→发货→应收→收款核销',async()=>{
      const op=await tracked('opportunity','Opportunity',{title:TAG+' 客户询价'},()=>insert({doctype:'Opportunity',title:TAG+' 客户询价',opportunity_from:'Customer',party_name:masters.customers[0],company:COMPANY,transaction_date:DAY,currency:'CNY',conversion_rate:1,with_items:1,items:[line(item,20,15)]}),false);
      const q=await tracked('salesQuote','Quotation',{custom_component_change_reason:TAG+' 销售报价'},async()=>{
        const q=await call('erpnext.crm.doctype.opportunity.opportunity.make_quotation',{source_name:op.name});
        q.custom_component_change_reason=TAG+' 销售报价';q.valid_till=DUE;Object.assign(q.items[0],line(item,20,15));return insert(q);
      });
      const so=await tracked('salesOrder','Sales Order',{po_no:TAG+' 销售主链'},async()=>{
        const s=await call('erpnext.selling.doctype.quotation.quotation.make_sales_order',{source_name:q.name});
        s.po_no=TAG+' 销售主链';s.delivery_date=DUE;Object.assign(s.items[0],line(item,20,15));return insert(s);
      });
      const dn=await tracked('delivery','Delivery Note',{custom_component_change_reason:TAG+' 发货'},async()=>{
        const d=await call('erpnext.selling.doctype.sales_order.sales_order.make_delivery_note',{source_name:so.name});
        d.custom_component_change_reason=TAG+' 发货';d.posting_date=DAY;d.set_posting_time=1;
        d.items[0].batch_no=flows.batch0;d.items[0].use_serial_batch_fields=1;return insert(d);
      });
      await postSource(dn);
      const si=await tracked('salesInvoice','Sales Invoice',{custom_component_change_reason:TAG+' 销售应收'},async()=>{
        const s=await call('erpnext.stock.doctype.delivery_note.delivery_note.make_sales_invoice',{source_name:dn.name});
        s.custom_component_change_reason=TAG+' 销售应收';s.posting_date=DAY;s.set_posting_time=1;return insert(s);
      });
      await postSource(si);
      const pe=await tracked('customerPayment','Payment Entry',{reference_no:TAG+' 收款'},async()=>{
        const p=await call('erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry',{dt:si.doctype,dn:si.name,bank_account:company.default_bank_account});
        p.reference_no=TAG+' 收款';p.reference_date=DAY;p.posting_date=DAY;return insert(p);
      });
      await postSource(pe);
      const after=await doc(si.doctype,si.name);
      if(Math.abs(after.outstanding_amount)>0.01) throw new Error('收款核销后仍有应收余额');
      return {opportunity:op.name,quotation:q.name,order:so.name,delivery:dn.name,invoice:si.name,payment:pe.name,outstanding:after.outstanding_amount};
    });
    const TAXAPI='china_finance.services.tax_invoice_request.';
    async function issueTax(request,key) {
      let req=await doc('China Tax Invoice Request',request);
      if(req.status==='Invoiced'&&req.tax_invoice) return req.tax_invoice;
      if(req.status==='Draft') await call(TAXAPI+'submit_request',{name:request});
      req=await doc(req.doctype,request);
      if(req.status==='Pending Approval') await call(TAXAPI+'approve_request',{name:request});
      const draft=await call(TAXAPI+'create_tax_invoice_draft',{name:request});
      let tax=await doc('China Tax Invoice',draft.name);
      if(!tax.docstatus) {
        const file=await ensure('File',{file_name:key+'.txt',attached_to_doctype:'China Tax Invoice',attached_to_name:tax.name},{is_private:1,content:'仅用于本地测试，不是真实税票。\n'+key});
        await call(TAXAPI+'feedback_tax_invoice',{name:tax.name,invoice_number:key,invoice_date:DAY,original_file:file.file_url});
      }
      return tax.name;
    }
    await stage('销项开票申请→审批→模拟蓝票回填',async()=>{
      if(!flows.salesTaxRequest) {
        flows.salesTaxRequest=await call('component_trade.tax.part_request',{sales_invoice:flows.salesInvoice,ratio:100});checkpoint();
      }
      flows.salesTax=await issueTax(flows.salesTaxRequest,TAG+'-SALE-BLUE');checkpoint();
      return {request:flows.salesTaxRequest,invoice:flows.salesTax};
    });
    await stage('采购进项税票→用途确认→验证→抵扣',async()=>{
      const pi=await doc('Purchase Invoice',flows.purchaseInvoice);
      let tax=await tracked('purchaseTax','China Tax Invoice',{invoice_number:TAG+'-BUY-BLUE'},()=>insert({
        doctype:'China Tax Invoice',company:COMPANY,direction:'进项',invoice_status:'蓝票',invoice_type:'数电专用发票',
        invoice_number:TAG+'-BUY-BLUE',invoice_date:DAY,seller_name:pi.supplier_name,seller_tax_id:'TEST-SUPPLIER-1',
        buyer_name:COMPANY,buyer_tax_id:company.tax_id,
        items:pi.items.map(r=>({item_name:r.item_name,quantity:r.qty,unit:r.uom,net_amount:r.net_amount,tax_rate:13,tax_amount:Number((r.net_amount*.13).toFixed(2))})),
        allocations:pi.items.map(r=>({reference_doctype:pi.doctype,reference_name:pi.name,custom_component_source_line:r.name,allocated_net_amount:r.net_amount,allocated_tax_amount:Number((r.net_amount*.13).toFixed(2))})),
      }));
      await call('component_trade.tax.confirm_usage',{name:tax.name,confirmation_date:DAY,evidence:TAG+' 模拟用途确认，采购货物用于应税销售'});
      const base='china_finance.services.input_tax_deduction.';
      tax=await doc(tax.doctype,tax.name);
      if(tax.deduction_status!=='Deducted'&&tax.deduction_status!=='已抵扣') {
        await call(base+'verify_input_invoices',{tax_invoices:[tax.name]});
        if(!flows.deductionBatch) {flows.deductionBatch=(await call(base+'create_input_tax_deduction_batch',{company:COMPANY,deduction_period:'2026-11-01',tax_invoices:[tax.name],remarks:TAG})).name;checkpoint();}
        const batch=await doc('China Input Tax Deduction Batch',flows.deductionBatch);
        if(batch.status==='Draft') await call(base+'select_input_tax_deduction_batch',{name:batch.name});
        await call(base+'deduct_input_tax_batch',{name:batch.name});
      }
      return {invoice:tax.name,batch:flows.deductionBatch,status:(await doc(tax.doctype,tax.name)).deduction_status};
    });
    await stage('库存拆盘→批次追溯→仓间调拨',async()=>{
      const split=await call('component_trade.inventory.split_reel',{batch:flows.batch0,warehouse:WH,qty:10,new_batch:TAG+'-CHILD'});
      flows.split=split;checkpoint();await postSource(await doc('Stock Entry',split));
      const move=await tracked('transfer','Stock Entry',{custom_component_change_reason:TAG+' 调拨'},()=>insert({
        doctype:'Stock Entry',company:COMPANY,stock_entry_type:'Material Transfer',posting_date:DAY,set_posting_time:1,custom_component_change_reason:TAG+' 调拨',
        items:[{item_code:item.name,qty:5,s_warehouse:WH,t_warehouse:masters.warehouses['中转仓'],uom:'PCS',conversion_factor:1,batch_no:TAG+'-CHILD',use_serial_batch_fields:1}],
      }));
      await postSource(move);
      const child=await doc('Batch',TAG+'-CHILD');
      if(child.parent_batch!==flows.batch0) throw new Error('拆盘追溯关系缺失');
      return {split,transfer:move.name,child:child.name,parent:child.parent_batch};
    });
    await stage('进口报关→关税分摊到岸成本→海关应付款凭证',async()=>{
      const receipt=await doc('Purchase Receipt',flows.receipt1);
      const accounts=result.configuration.accounts;
      const clearing=accounts.find(a=>a.account_type==='Expenses Included In Valuation')?.name||(await ensure('Account',{account_name:'测试-进口费用计入成本',company:COMPANY},{parent_account:(await doc('Account',company.default_expense_account)).parent_account,account_type:'Expenses Included In Valuation',account_currency:'CNY'})).name;
      const input=accounts.find(a=>a.name.startsWith('22210101 '))?.name||accounts.find(a=>a.account_type==='Tax'&&a.root_type==='Asset')?.name;
      if(!clearing||!input) throw new Error('缺少进口关税清算/进项税科目 '+JSON.stringify({clearing,input}));
      const decl=await tracked('customs','Component Customs Declaration',{declaration_no:TAG+'-IMPORT'},()=>insert({
        doctype:'Component Customs Declaration',company:COMPANY,posting_date:DAY,declaration_no:TAG+'-IMPORT',currency:'CNY',exchange_rate:1,duty_total:40,vat_total:57.2,
        clearing_account:clearing,input_account:input,payable_account:company.stock_received_but_not_billed,cost_center:company.cost_center,
        lines:[{receipt:receipt.name,receipt_row:receipt.items[0].name,origin:'China',hs_code:'8542399000',qty:40,cif:400,duty_rate:10,vat_rate:13}],
      }));
      await postSource(await doc('Journal Entry',decl.journal));
      return {declaration:decl.name,landedCost:decl.landed_cost,journal:decl.journal};
    });
    await stage('费用报销→凭证复核→过账',async()=>{
      const expense=result.configuration.accounts.find(a=>a.root_type==='Expense'&&!a.is_group&&a.name.startsWith('6602'))?.name||company.default_expense_account;
      const dept=(await list('Department',['name'],{is_group:0}))[0]?.name;
      const e=await tracked('expense','Component Expense Request',{expense_type:TAG+' 办公耗材'},()=>insert({
        doctype:'Component Expense Request',company:COMPANY,posting_date:DAY,expense_type:TAG+' 办公耗材',department:dept,cost_center:company.cost_center,bearer:'测试财务',amount:80,expense_account:expense,payment_account:company.default_bank_account,remarks:TAG+' 模拟费用',
      }));
      const voucher=await postSource(await doc('Journal Entry',e.journal_entry));
      return {expense:e.name,journal:e.journal_entry,voucher};
    });
    await stage('银行流水→收款匹配→已对账',async()=>{
      const pe=await doc('Payment Entry',flows.customerPayment);
      const tx=await tracked('bankTransaction','Bank Transaction',{transaction_id:TAG+'-BANK'},()=>insert({doctype:'Bank Transaction',bank_account:masters.bankAccount,date:DAY,deposit:pe.paid_amount,currency:'CNY',transaction_id:TAG+'-BANK',description:TAG+' 模拟银行流水'}));
      if(tx.unallocated_amount>0) await call('erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.reconcile_vouchers',{bank_transaction_name:tx.name,vouchers:JSON.stringify([{payment_doctype:'Payment Entry',payment_name:pe.name,amount:pe.paid_amount}])});
      const after=await doc(tx.doctype,tx.name);
      if(after.unallocated_amount>0.01) throw new Error('银行流水尚未匹配');
      return {transaction:tx.name,unallocated:after.unallocated_amount};
    });
    await stage('其余物料批量采购入库，形成可继续测试的库存',async()=>{
      const rest=masters.items.slice(1);
      const po=await tracked('stockOrder','Purchase Order',{custom_component_change_reason:TAG+' 备货'},()=>insert({doctype:'Purchase Order',company:COMPANY,supplier:masters.suppliers[0],transaction_date:DAY,schedule_date:DUE,custom_component_change_reason:TAG+' 备货',items:rest.map(it=>line(it,100,it.rate))}));
      const arrival=await tracked('stockArrival','Component Goods Arrival',{purchase_order:po.name,remarks:TAG+' 备货入库'},async()=>{
        const a=await call('component_trade.receiving.prepare_notice',{order:po.name});a.arrival_on=DAY;a.remarks=TAG+' 备货入库';
        for(const r of a.lines) Object.assign(r,{arrived:r.notified,qualified:r.notified,original_lot:TAG+'-STOCK-'+r.item_code,date_code:'2648',manufactured_on:'2026-11-01'});
        return insert(a);
      });
      await postSource(await doc('Purchase Receipt',arrival.receipt));
      return {order:po.name,receipt:arrival.receipt,items:rest.length};
    });
    await stage('质量客诉→退库隔离→贷项红票→报损→原厂索赔→赔付结案',async()=>{
      const delivery=await doc('Delivery Note',flows.delivery);
      let issue=await tracked('issue','Issue',{subject:TAG+' 质量客诉'},()=>insert({doctype:'Issue',subject:TAG+' 质量客诉',description:'模拟同批次2件来料故障，测试退货、退款及原厂索赔',company:COMPANY,customer:delivery.customer,
        custom_component_complaint:1,custom_component_delivery:delivery.name,custom_component_delivery_row:delivery.items[0].name,custom_component_lot:flows.batch0,custom_component_return_qty:2,custom_component_policy:'退货退款'}),false);
      if(!issue.custom_component_liability||issue.custom_component_liability==='待判定') await call('component_trade.quality.inspect',{name:issue.name,liability:'原厂',decision:'接受',reason:TAG+' 模拟检测记录'});
      const returned=await call('component_trade.quality.receive',{name:issue.name,warehouse:masters.warehouses['退货隔离仓']});
      await postSource(await doc('Delivery Note',returned));
      const credit=await call('component_trade.quality.credit',{name:issue.name,invoice:flows.salesInvoice,blue:flows.salesTax});
      await postSource(await doc('Sales Invoice',credit));
      issue=await doc('Issue',issue.name);
      const red=await issueTax(issue.custom_component_red_request,TAG+'-SALE-RED');
      const disposed=await call('component_trade.quality.dispose',{name:issue.name,decision:'报损',account:company.stock_adjustment_account});
      await postSource(await doc('Stock Entry',disposed));
      const ledger=await list('Stock Ledger Entry',['stock_value_difference'],{voucher_no:disposed,is_cancelled:0});
      const loss=Number((-ledger.reduce((a,r)=>a+r.stock_value_difference,0)).toFixed(2));
      const asset=(await ensure('Account',{account_name:'测试-原厂索赔应收款',company:COMPANY},{parent_account:(await doc('Account',company.default_receivable_account)).parent_account,account_currency:'CNY'})).name;
      let cashMapping=await ensure('China Financial Statement Mapping',{company:COMPANY,template:'企业会计准则|Cash Flow|3.0',account:asset,effective_from:'2026-11-01'},
        {row_code:'OTHER_OPERATING_RECEIPTS',cash_inflow_row_code:'OTHER_OPERATING_RECEIPTS',cash_outflow_row_code:'OTHER_OPERATING_PAYMENTS',sign_multiplier:'1'});
      cashMapping.cash_inflow_row_code='OTHER_OPERATING_RECEIPTS';cashMapping.cash_outflow_row_code='OTHER_OPERATING_PAYMENTS';await save(cashMapping);
      await call('china_finance.services.statement_mapping_review.set_mapping_reviewed',{name:cashMapping.name,review_notes:TAG+' 模拟原厂赔款按其他经营现金收付列示'});
      const claim=await tracked('claim','Component Factory Claim',{issue:issue.name},()=>insert({doctype:'Component Factory Claim',company:COMPANY,issue:issue.name,supplier:masters.suppliers[0],posting_date:DAY,qty:2,loss,requested:loss,confirmed:loss*.75,basis:TAG+' 原厂模拟同意赔付75%',asset_account:asset,loss_account:company.stock_adjustment_account,cost_center:company.cost_center}));
      await postSource(await doc('Journal Entry',claim.journal));
      const settlement=await tracked('claimSettlement','Component Claim Settlement',{reference:TAG+' 原厂赔付'},()=>insert({doctype:'Component Claim Settlement',company:COMPANY,claim:claim.name,method:'收款',reference:TAG+' 原厂赔付',amount:claim.confirmed,account:company.default_bank_account,posting_date:DAY}));
      await postSource(await doc('Journal Entry',settlement.journal));
      await call('component_trade.quality.complete',{name:issue.name});
      const after=await doc(claim.doctype,claim.name);
      if(after.open_amount!==0) throw new Error('索赔赔付后余额未清零');
      return {issue:issue.name,returned,credit,red,disposed,claim:claim.name,settlement:settlement.name,openAmount:after.open_amount};
    });
    await stage('测试部门、岗位员工、成本中心及大额采购审批',async()=>{
      const dept=(await ensure('Department',{department_name:'测试-财务部',company:COMPANY},{is_group:0})).name;
      const reviewer=await doc('User','pw-review@example.invalid');
      if(!reviewer.roles.some(r=>r.role==='Purchase Manager')) {reviewer.roles.push({role:'Purchase Manager'});await save(reviewer);}
      for(const [id,name] of [['review','测试财务复核员'],['post','测试财务记账员']]) await ensure('Employee',{user_id:`pw-${id}@example.invalid`},{first_name:name,gender:'Other',date_of_birth:'1990-01-01',date_of_joining:'2026-01-01',status:'Active',company:COMPANY,department:dept,create_user_permission:0});
      const workflowName='测试-大额采购审批';
      for(const s of ['测试财务审核','已通过','已驳回']) await ensure('Workflow State',{workflow_state_name:s},{});
      for(const a of ['同意','驳回']) await ensure('Workflow Action Master',{workflow_action_name:a},{});
      await ensure('Workflow',{workflow_name:workflowName},{document_type:'Component Approval Request',workflow_state_field:'current_node',is_active:0,
        states:['测试财务审核','已通过','已驳回'].map(state=>({state,doc_status:'0',allow_edit:'China Finance Auditor',custom_component_mode:'或签',custom_component_scope:'同公司',custom_component_hours:8})),
        transitions:[{state:'测试财务审核',action:'同意',next_state:'已通过',allowed:'China Finance Auditor'},{state:'测试财务审核',action:'驳回',next_state:'已驳回',allowed:'China Finance Auditor'}]});
      await ensure('Component Approval Rule',{title:'测试-十万元以上采购审批'},{company:COMPANY,source_type:'Purchase Order',workflow:workflowName,active:1,min_amount:100000,max_amount:0,priority:10,notify_email:0});
      let po=await tracked('approvalOrder','Purchase Order',{custom_component_change_reason:TAG+' 审批样单'},()=>insert({doctype:'Purchase Order',company:COMPANY,supplier:masters.suppliers[0],transaction_date:DAY,schedule_date:DUE,custom_component_change_reason:TAG+' 审批样单',items:[line(item,10000,10)]}),false);
      if(po.docstatus===0){
        flows.approvalRequest=await call('component_trade.approval.start',{doctype:po.doctype,name:po.name});checkpoint();
        reviewPage ||= await financePage('review');
        await financialCall(reviewPage,'component_trade.approval.decide',{name:flows.approvalRequest,action:'同意',comment:TAG+' 模拟核对采购金额及供应商',step:1});
      }
      po=await doc(po.doctype,po.name);
      if(po.docstatus!==1) throw new Error('审批未提交来源采购订单');
      return {order:po.name,request:flows.approvalRequest,docstatus:po.docstatus};
    });
    await stage('FIFO与移动平均：两批入库后实物出库成本核对',async()=>{
      const selected=masters.items.filter(it=>['FIFO','AVG'].includes(it.mpn));
      const first=await doc('Purchase Receipt',(await doc('Component Goods Arrival',flows.stockArrival)).receipt);
      const po=await tracked('costOrder','Purchase Order',{custom_component_change_reason:TAG+' 第二批成本'},()=>insert({doctype:'Purchase Order',company:COMPANY,supplier:masters.suppliers[0],transaction_date:DAY,schedule_date:DUE,custom_component_change_reason:TAG+' 第二批成本',items:selected.map(it=>line(it,100,7))}));
      const arrival=await tracked('costArrival','Component Goods Arrival',{purchase_order:po.name,remarks:TAG+' 第二批成本入库'},async()=>{
        const a=await call('component_trade.receiving.prepare_notice',{order:po.name});a.arrival_on=DAY;a.remarks=TAG+' 第二批成本入库';
        for(const r of a.lines) Object.assign(r,{arrived:r.notified,qualified:r.notified,original_lot:TAG+'-COST-'+r.item_code,date_code:'2648',manufactured_on:'2026-11-01'});
        return insert(a);
      });
      const second=await doc('Purchase Receipt',arrival.receipt);await postSource(second);
      const values=[];
      for(const it of selected){
        const f=first.items.find(r=>r.item_code===it.name),s=second.items.find(r=>r.item_code===it.name);
        const issue=await tracked('costIssue'+it.mpn,'Stock Entry',{custom_component_change_reason:TAG+' 成本出库'+it.mpn},()=>insert({doctype:'Stock Entry',company:COMPANY,stock_entry_type:'Material Issue',posting_date:DAY,set_posting_time:1,custom_component_change_reason:TAG+' 成本出库'+it.mpn,
          items:[[f,100],[s,20]].map(([r,qty])=>({item_code:it.name,qty,s_warehouse:WH,uom:'PCS',conversion_factor:1,batch_no:r.batch_no,use_serial_batch_fields:1,expense_account:company.stock_adjustment_account,cost_center:company.cost_center}))}));
        await postSource(issue);
        const rows=await list('Stock Ledger Entry',['stock_value_difference'],{voucher_no:issue.name,is_cancelled:0});
        const actual=Number((-rows.reduce((sum,r)=>sum+r.stock_value_difference,0)).toFixed(2));
        const batchwise=(await doc('Batch',f.batch_no)).use_batchwise_valuation;
        const expected=it.mpn==='FIFO'||batchwise?640:720;
        if(Math.abs(actual-expected)>.01) throw new Error(`${it.mpn}成本异常：预期${expected}，实际${actual}`);
        values.push({method:it.mpn,batchwise:Boolean(batchwise),issue:issue.name,quantity:120,actual,expected,note:batchwise?'当前按选定批次计价，不代表仓库跨批移动平均':'按物料设置计价'});
      }
      return values;
    });
    await stage('外币汇率及采购订单本外币金额',async()=>{
      await ensure('Currency Exchange',{date:DAY,from_currency:'USD',to_currency:'CNY'},{exchange_rate:7.2,for_buying:1,for_selling:1});
      const p=await tracked('foreignOrder','Purchase Order',{custom_component_change_reason:TAG+' 美元采购'},()=>insert({doctype:'Purchase Order',company:COMPANY,supplier:masters.suppliers[2],currency:'USD',conversion_rate:7.2,transaction_date:DAY,schedule_date:DUE,custom_component_change_reason:TAG+' 美元采购',items:[line(item,2,10)]}));
      if(Math.abs(p.base_grand_total-162.72)>.01) throw new Error('本位币金额与汇率不一致 '+p.base_grand_total);
      return {order:p.name,currency:p.currency,total:p.grand_total,baseTotal:p.base_grand_total,exchangeRate:p.conversion_rate};
    });
    await stage('售后退款付款单与往来核销',async()=>{
      const issue=await doc('Issue',flows.issue);
      const credit=await doc('Sales Invoice',issue.custom_component_credit);
      const pe=await tracked('customerRefund','Payment Entry',{reference_no:TAG+' 客诉退款'},async()=>{
        const p=await call('erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry',{dt:credit.doctype,dn:credit.name,bank_account:company.default_bank_account});
        p.reference_no=TAG+' 客诉退款';p.reference_date=DAY;p.posting_date=DAY;return insert(p);
      });
      await postSource(pe);
      const after=await doc(credit.doctype,credit.name);
      if(Math.abs(after.outstanding_amount)>.01) throw new Error('售后退款未核销 '+after.outstanding_amount);
      return {credit:credit.name,refund:pe.name,outstanding:after.outstanding_amount};
    });
    await stage('客户、供应商与银行对账基础资料',async()=>{
      const scopes=[];
      for(const [type,names] of [['Customer',masters.customers],['Supplier',masters.suppliers],['Bank',[masters.bankAccount]]]) for(const name of names){
        const scope=await ensure('China Reconciliation Scope',{company:COMPANY,scope_type:type,reference_name:name},{enabled:1,effective_from:'2026-11-01',confirmation_method:type==='Bank'?'Bank Statement':'Internal Review',amount_tolerance:.01,notes:TAG+' 测试对账范围'});
        scopes.push(scope.name);
      }
      // The standard setup warehouses are empty and inherit the same inventory account.
      for(const row of await list('Warehouse',['name','account'],{company:COMPANY,is_group:0})) if(!row.account){const w=await doc('Warehouse',row.name);w.account=company.default_inventory_account;await save(w);}
      for(const [type,name,direction] of [['Purchase Taxes and Charges Template',masters.buyTax,'Input'],['Sales Taxes and Charges Template',masters.sellTax,'Output']]){
        const template=await doc(type,name);
        await ensure('China Tax Account Mapping',{company:COMPANY,direction,account:template.taxes[0].account_head},{enabled:1,effective_from:'2026-11-01',notes:TAG+' 对应现有13%购销税模板'});
      }
      return {scopes:scopes.length,taxAccountMappings:2};
    });
    await stage('九类模拟会计政策、替代料组与成本中心',async()=>{
      const policies={
        '财务报表编制基础':'模拟账套按企业会计准则、权责发生制、持续经营假设及人民币本位币编制。仅用于功能测试。',
        '收入确认':'模拟销售在货物控制权转移且交易价格可计量时确认收入，税额单独核算；退货按原业务冲回。',
        '存货':'模拟电子料按成本入账，成本包含采购及分摊关税。保留批次追溯；本次启用按批次计价。FIFO和移动平均按系统实际配置分别核验。',
        '固定资产':'模拟固定资产以成本初始计量，达到可使用状态后按预计使用年限及残值计提折旧；本批无固定资产交易。',
        '无形资产及研发支出':'模拟无形资产以成本初始计量，有限使用年限内摊销；研究阶段支出费用化。本批无相关交易。',
        '金融工具及减值':'模拟应收按摊余成本和预期信用损失口径核算；本批模拟客户信用良好，无额外减值计提。',
        '外币折算':'模拟外币交易按交易日汇率折算，期末货币性余额按期末汇率重估；测试USD/CNY为7.2。',
        '职工薪酬':'模拟职工提供服务期间确认薪酬费用及负债；本批无薪酬业务。',
        '所得税':'模拟账套按适用税法确认当期所得税及应纳税暂时性差异；本批不模拟所得税申报。',
      };
      for(const [category,policy_text] of Object.entries(policies)) await submit(await ensure('China Accounting Policy',{company:COMPANY,category,version:'PW-UAT-1.0'},
        {accounting_standard:'企业会计准则',title:'测试-'+category,effective_from:'2026-11-01',measurement_basis:'历史成本',policy_text,change_type:'首次制定'}));
      const group=await ensure('Component Alternative Group',{group_name:'测试-3.3V稳压器替代料组'},{});
      for(const it of masters.items.slice(0,2)){const d=await doc('Item',it.name);d.custom_component_alternative_group=group.name;await save(d);}
      const parent=(await doc('Cost Center',company.cost_center)).parent_cost_center;
      const cc=await ensure('Cost Center',{cost_center_name:'测试-业务验收',company:COMPANY},{parent_cost_center:parent,is_group:0});
      return {policies:9,alternativeGroup:group.name,costCenter:cc.name};
    });
    await stage('模拟银行全流水及客户供应商对账确认',async()=>{
      // Upstream's supplier statement hook queries this documented relation but
      // the current site has never installed the corresponding custom field.
      await ensure('Custom Field',{dt:'Purchase Invoice',fieldname:'custom_purchase_follow_up'},
        {label:'采购跟进单',fieldtype:'Link',options:'Purchase Follow Up',insert_after:'supplier',read_only:1,no_copy:1});
      const bankGL=await list('GL Entry',['voucher_type','voucher_no','debit','credit'],{company:COMPANY,account:company.default_bank_account,is_cancelled:0});
      const sums=new Map();
      for(const row of bankGL){const key=row.voucher_type+'|'+row.voucher_no;const old=sums.get(key)||{type:row.voucher_type,name:row.voucher_no,amount:0};old.amount+=row.debit-row.credit;sums.set(key,old);}
      for(const v of sums.values()){
        if(Math.abs(v.amount)<.01||v.name===flows.customerPayment) continue;
        const tx=await submit(await ensure('Bank Transaction',{transaction_id:TAG+'-BANK-'+v.name},{bank_account:masters.bankAccount,date:DAY,currency:'CNY',deposit:v.amount>0?v.amount:0,withdrawal:v.amount<0?-v.amount:0,description:TAG+' 根据模拟业务生成 '+v.name}));
        if(tx.unallocated_amount>.01) await call('erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.reconcile_vouchers',{bank_transaction_name:tx.name,vouchers:JSON.stringify([{payment_doctype:v.type,payment_name:v.name,amount:Math.abs(v.amount)}])});
      }
      const confirmed=[];
      for(const scope of await list('China Reconciliation Scope',['name','scope_type'],{company:COMPANY})){
        const filters={scope:scope.name,from_date:'2026-11-01',to_date:'2026-11-30'};
        const found=await list('China Reconciliation Statement',['name'],filters);
        let statement=found.length?await doc('China Reconciliation Statement',found[0].name):await doc('China Reconciliation Statement',(await call('china_finance.services.reconciliation.generate_statement',{company:COMPANY,statement_type:scope.scope_type,from_date:'2026-11-01',to_date:'2026-11-30',scope:scope.name})).name);
        if(!statement.docstatus){
          if(scope.scope_type==='Bank'){
            const file=await ensure('File',{file_name:TAG+'-bank-statement.txt',attached_to_doctype:statement.doctype,attached_to_name:statement.name},{is_private:1,content:TAG+' 模拟银行流水依据。\n'+JSON.stringify([...sums.values()])});
            statement.confirmation_file=file.file_url;
          }else statement.internal_review_reason=TAG+' 根据本批模拟单据、收付款及退款核对往来余额';
          statement.counterparty_balance=scope.scope_type==='Bank'?statement.calculated_bank_balance:statement.closing_balance;
          statement=await submit(await save(statement));
        }
        confirmed.push(statement.name);
      }
      return {statements:confirmed};
    });
    await stage('经营报表：采购、销售、库存、应收应付及凭证核对',async()=>{
      const reports=['Component Trade Reports','Component Purchase Comparison','Component Inventory Valuation','Component Voucher Reconciliation'];
      const checks=[];
      for(const report of reports){
        const args={report_name:report,filters:{company:COMPANY,from_date:'2026-11-01',to_date:'2026-11-30',view:'采购明细表'},ignore_prepared_report:1};
        const r=await call('frappe.desk.query_report.run',args);
        checks.push({report,rows:r.result?.length||0});
      }
      return checks;
    });
    await stage('销售缺口→采购申请；有货销售→拣货→出库',async()=>{
      const shortageItem=masters.items.find(r=>r.mpn==='MCU32');
      const shortage=await tracked('shortageOrder','Sales Order',{po_no:TAG+' 缺口补货'},()=>insert({doctype:'Sales Order',company:COMPANY,customer:masters.customers[1],transaction_date:DAY,delivery_date:DUE,po_no:TAG+' 缺口补货',items:[line(shortageItem,150,27)]}));
      if(!flows.materialRequest){flows.materialRequest=await call('component_trade.sales.shortage_request',{name:shortage.name});checkpoint();}
      const mr=await submit(await doc('Material Request',flows.materialRequest));
      const pickingItem=masters.items.find(r=>r.mpn==='CON10');
      const so=await tracked('pickOrder','Sales Order',{po_no:TAG+' 拣货发货'},()=>insert({doctype:'Sales Order',company:COMPANY,customer:masters.customers[2],transaction_date:DAY,delivery_date:DUE,po_no:TAG+' 拣货发货',items:[line(pickingItem,5,3)]}));
      let pick=await tracked('pickList','Pick List',{name:flows.pickList||'__new__'},async()=>{
        const p=await call('erpnext.selling.doctype.sales_order.sales_order.create_pick_list',{source_name:so.name});
        for(const r of p.locations)r.picked_qty=r.stock_qty;
        return insert(p);
      });
      const dn=await tracked('pickDelivery','Delivery Note',{custom_component_change_reason:TAG+' 拣货转出库'},async()=>{
        const d=await call('erpnext.stock.doctype.pick_list.pick_list.create_delivery_note',{source_name:pick.name});
        d.custom_component_change_reason=TAG+' 拣货转出库';return insert(d);
      });
      await postSource(dn);
      if(!dn.items.every(r=>r.against_pick_list===pick.name))throw new Error('出库单未保留拣货来源');
      return {shortageOrder:shortage.name,request:mr.name,shortageQty:mr.items[0].qty,pickOrder:so.name,pick:pick.name,delivery:dn.name};
    });
    await stage('基础资料页面、采购与销售单据可正常打开',async()=>{
      const views=[['item',masters.items[0].name],['customer',masters.customers[0]],['supplier',masters.suppliers[0]],['purchase-order',flows.purchaseOrder],['sales-order',flows.salesOrder]];
      for(const [slug,name] of views){
        await page.goto(ROOT+'/desk/'+slug+'/'+encodeURIComponent(name));
        await page.waitForFunction(name=>window.cur_frm?.doc?.name===name,name);
        await page.evaluate(()=>new Promise(r=>frappe.after_ajax(r)));
        await page.screenshot({path:path.join(OUT,slug+'.png'),fullPage:true});
      }
      return views.map(([doctype,name])=>({doctype,name}));
    });
    result.monthlyReadiness=await call('china_finance.services.closing.preview_closing_checks',{company:COMPANY,from_date:'2026-11-01',to_date:'2026-11-30'});
    result.monthlyBlockers=result.monthlyReadiness.filter(r=>!r.passed&&r.severity==='Blocking');
    console.log('MONTHLY BLOCKERS',JSON.stringify(result.monthlyBlockers));
    result.finalCounts={};
    for(const type of types) result.finalCounts[type]=(await list(type)).length;
    if(result.monthlyBlockers.length) result.failures.push({stage:'正式月结及四表一注',error:'月结预检仍有阻塞项，详见 monthlyBlockers；不计为业务全流程通过'});
    result.summary={masters:manifest.masters,flows:manifest.flows,passed:result.checks.length,failed:result.failures.length,monthlyPassed:result.monthlyBlockers.length===0};
    process.exitCode=result.failures.length?1:0;
  } catch (e) {
    result.failures.push({ stage: 'runner', error: e.message });
    console.error(e.message);
    process.exitCode = 1;
  } finally {
    fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(result, null, 2));
    await page.screenshot({ path: path.join(OUT, 'last-page.png'), fullPage: true }).catch(() => {});
    await browser.close();
  }
}
main();
