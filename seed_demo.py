#!/usr/bin/env python3
"""Idempotent, explicitly simulated V1 walkthrough fixtures, isolated port 3460 only."""
import json
from pathlib import Path
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parent;BASE='http://127.0.0.1:3460/api/v1';accounts=json.loads((ROOT/'runtime/accounts.json').read_text());tokens={}
def api(role,method,path,value=None,key=None):
 headers={'Content-Type':'application/json'}
 if role in tokens:headers['Authorization']='Bearer '+tokens[role]
 if key:headers['Idempotency-Key']=key
 try:r=urlopen(Request(BASE+path,data=None if value is None else json.dumps(value).encode(),headers=headers,method=method),timeout=15)
 except HTTPError as e:raise RuntimeError(str(e.code)+' '+e.read().decode())
 return json.loads(r.read())
def post(role,path,value,key):return api(role,'POST','/ops'+path,value,'demo-v1:'+key)
for role,a in accounts.items():tokens[role]=api(None,'POST','/login',{k:a[k]for k in ['username','password']})['token']
shops={s['alias']:s['id']for s in api('boss','GET','/ops/bootstrap')['shops']}
def create(key,title,instructions,aliases,urgent=False):return post('boss','/tasks',{'title':title,'instructions':instructions,'employee_id':2,'shop_ids':[shops[x]for x in aliases],'urgent':urgent},'create:'+key)['id']
base=create('finished','三店开工巡检与资质状态确认','1. 核对三店经营与食品类目权限。\n2. 检查待发货、拍单失败和客服异常。\n3. 无订单也如实记录。\n交付：状态核查记录。\n这是模拟试用任务，不涉及真实店铺操作。',['A','B','C'])
post('employee','/tasks/'+base+'/complete',{'result':'模拟巡检完成：三店状态已核查，无需升级的异常。'},'finish:baseline')
r=next(r for r in api('boss','GET','/ops/bootstrap')['requests']if r['task_id']==base and r['kind']=='completion')
post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'模拟巡检记录完整，验收通过。'},'approve:baseline')
current=create('current','A店 · 上架前核对 SKU 与券后价','1. 对照真实供货资料检查口味、净含量、规格与图片。\n2. 核对券后价、采购、平台费和仓配成本。\n3. 抽检5—10条，发现异常先求助，不自行改价。\n交付：抽检结果与异常截图（无异常可直接完成）。\n数据来源：D01任务的隔离试用样例。',['A'])
create('queue-b','B店 · 核对新增成交 SKU 贡献利润','逐项核对实收、采购、平台费、仓配与实际归属广告。\n未知费用单列，不重复扣费；利润不足3元时提交老板审批。\n不要求逐单重复录入，异常时才附必要说明。',['B'])
create('queue-c','C店 · 补齐可售商品与供货记录','先检查可售数与履约负荷，再补充通过筛选的商品。\n核对SKU、库存与运费；出现订单积压时先降上新量。\n试用样例不连接真实抖店。',['C'])
def problem(key,title,aliases,kind,summary,detail):
 tid=create(key,title,'核实问题并保存证据；需要老板决定的事项，在“遇到问题”提交。\n这是一条模拟验收样例。',aliases,True)
 post('employee','/tasks/'+tid+'/problem',{'kind':kind,'summary':summary,'detail':detail},'problem:'+key)
 return tid
problem('aftersale','B店 · 紧急售后核查',['B'],'aftersale','B店售后临近处理时限，请确认处理方案',{'description':'模拟售后：已核实物流状态，需要老板明确后续处理方式。未连接真实订单；此处不填客户个人信息。'})
problem('approval','A店 · 坚果组合装核价',['A'],'approval','坚果组合装成本待核实，申请老板核价',{'product_name':'模拟坚果零食组合装','sku':'DEMO-A-SNACK-01','order_ref':'未关联真实订单','costs':{'sale_price':'19.80','purchase_cost':'12.40','platform_fee':'0.80','fulfillment_cost':'2.40','advertising_cost':None},'employee_advice':'先核实广告归属费用，再决定是否调整售价；不要自动调价。'})
problem('help','C店 · 新品货源确认',['C'],'help','C店候选商品货源不稳定，需要确认替代方案',{'description':'模拟求助：已保留候选清单，建议先处理下一项，待老板确认后恢复。'})
(ROOT/'runtime/demo-state.json').write_text(json.dumps({'current':current,'source':'隔离模拟试用数据'},ensure_ascii=False,indent=2))
print('V1 demo ready: one employee / three shops; production untouched')
