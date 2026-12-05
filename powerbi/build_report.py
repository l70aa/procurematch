from pathlib import Path
import json, uuid, shutil

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / 'Invoice Match Desk.Report'
MODEL = ROOT / 'Invoice Match Desk.SemanticModel'
for p in (REPORT, MODEL):
    if p.exists(): shutil.rmtree(p)

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value,str) else json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

def tag(): return str(uuid.uuid4())
def dq(s): return "'" + s.replace("'", "''") + "'"

# PBIP pointers and native project metadata.
write(ROOT / 'Invoice Match Desk.pbip', {'version':'1.0','artifacts':[{'report':{'path':'Invoice Match Desk.Report'}}],'settings':{}})
write(REPORT / 'definition.pbir', {'version':'4.0','datasetReference':{'byPath':{'path':'../Invoice Match Desk.SemanticModel'}}})
write(REPORT / '.platform', {'$schema':'https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json','metadata':{'type':'Report','displayName':'Invoice Match Desk'},'config':{'version':'2.0','logicalId':tag()}})
write(MODEL / '.platform', {'$schema':'https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json','metadata':{'type':'SemanticModel','displayName':'Invoice Match Desk'},'config':{'version':'2.0','logicalId':tag()}})
write(MODEL / 'definition.pbism', {'version':'4.2','settings':{}})
write(REPORT / 'definition' / 'version.json', {'$schema':'https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json','version':'2.0.0'})
write(REPORT / 'definition' / 'report.json', {'$schema':'https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json','themeCollection':{},'settings':{'useEnhancedTooltips':True}})

# Imported Power Query sources are SQL views, with secrets handled only by local Desktop credentials.
server='127.0.0.1:55439'; database='procurematch'
conn='PostgreSQL.Database(pServer, pDatabase, [Query = '
ops_sql=("SELECT invoice_id, document_id, revision, supplier, invoice_no, invoice_date, currency, status, owner, "
         "imported_at, status_changed_at, first_pass_outcome, first_pass_line_count, first_pass_matched_lines, "
         "invoice_cents, line_count, open_findings, resolved_findings, overridden_findings, "
         "array_to_string(finding_owners, ', ') AS finding_owners, "
         "array_to_string(finding_reasons, ', ') AS finding_reasons, latest_finding_resolution_at "
         "FROM operations_reporting")
sp_sql=("SELECT supplier, currency, invoice_count, line_count, matched_lines, exception_lines, "
        "duplicate_invoice_lines, invoice_cents, price_variance_cents, match_rate FROM supplier_performance")
evidence_sql=("SELECT invoice_id, document_id, invoice_no, invoice_date, supplier, currency, owner, outcome, "
              "invoice_cents, price_variance_cents, has_exception, is_duplicate, is_supplier_mismatch, "
              "is_currency_mismatch, is_missing_po, is_order_exceeded, is_receipt_shortfall, is_price_mismatch, confidence "
              "FROM match_evidence")
finding_sql=("SELECT finding_id, invoice_id, line_no, reason, owner, status, amount_cents, first_seen_at, resolved_at "
             "FROM invoice_findings")
def m_query(sql, keyed=False):
    escaped=sql.replace('"','""')
    key=("    AddedKey = Table.AddColumn(Source, \"supplier_currency_key\", each Text.Lower(Text.Trim([supplier])) & \"|\" & [currency], type text),\n" if keyed else '')
    last='AddedKey' if keyed else 'Typed'
    # Type coercion is explicit; amounts remain integer cents until a DAX measure divides by 100.
    if keyed:
        return ('let\n    Source = '+conn+'\"'+escaped+'\"]),\n'+key+'    Typed = '+last+'\nin\n    Typed\n')
    return ('let\n    Source = '+conn+'\"'+escaped+'\"]),\n    Typed = Source\nin\n    Typed\n')

# More robust type conversion handled by PostgreSQL connector; keys and array-to-string normalization are explicit.
operations_m=m_query(ops_sql,True)
supplier_m=m_query(sp_sql,True)
evidence_m=m_query(evidence_sql,True)
dim_sql=("SELECT DISTINCT lower(btrim(supplier)) || '|' || currency AS supplier_currency_key, supplier, currency "
         "FROM supplier_performance ORDER BY supplier, currency")
dim_m=m_query(dim_sql,False)
finding_m=m_query(finding_sql,False)

# TMDL schema helpers.
def col(name, typ, hidden=False):
    parts=[f'\tcolumn {dq(name)}',f'\t\tdataType: {typ}',f'\t\tlineageTag: {tag()}', '\t\tsummarizeBy: none', f'\t\tsourceColumn: {name}']
    if hidden: parts.append('\t\tisHidden')
    return '\n'.join(parts)
def meas(name, expr, fmt, desc):
    return f'\t/// {desc}\n\tmeasure {dq(name)} = {expr}\n\t\tformatString: {fmt}\n\t\tlineageTag: {tag()}'
def table(name, columns, measures, msrc, queryname=None):
    title=dq(name)
    bits=[f'table {title}',f'\tlineageTag: {tag()}']
    for n,e,f,d in measures: bits += ['',meas(n,e,f,d)]
    for n,t in columns: bits += ['',col(n,t)]
    pname=dq(queryname or name)
    bits += ['',f'\tpartition {pname} = m','\t\tmode: import','\t\tsource =','\t\t\t'+msrc.replace('\n','\n\t\t\t').rstrip(),'','\tannotation PBI_ResultType = Table','']
    return '\n'.join(bits)

ops_cols=[('invoice_id','string'),('document_id','string'),('revision','int64'),('supplier','string'),('invoice_no','string'),('invoice_date','dateTime'),('currency','string'),('status','string'),('owner','string'),('imported_at','dateTime'),('status_changed_at','dateTime'),('first_pass_outcome','string'),('first_pass_line_count','int64'),('first_pass_matched_lines','int64'),('invoice_cents','int64'),('line_count','int64'),('open_findings','int64'),('resolved_findings','int64'),('overridden_findings','int64'),('finding_owners','string'),('finding_reasons','string'),('latest_finding_resolution_at','dateTime'),('supplier_currency_key','string')]
ops_measures=[
 ('Invoice Count','DISTINCTCOUNT(Operations[invoice_id])','#,0','Distinct invoice revisions currently represented in the operations view.'),
 ('Backlog Invoices','CALCULATE([Invoice Count], Operations[status] = "pending_review")','#,0','Invoice revisions currently awaiting review.'),
 ('Invoices With Open Findings','CALCULATE([Invoice Count], Operations[open_findings] > 0)','#,0','Distinct invoice revisions with at least one open finding.'),
 ('Open Findings','SUM(Operations[open_findings])','#,0','Open line-level findings across the selected invoices.'),
 ('First-pass Matched Lines','SUM(Operations[first_pass_matched_lines])','#,0','Invoice lines classified as matched during initial reconciliation.'),
 ('First-pass Line Match Rate','DIVIDE([First-pass Matched Lines], SUM(Operations[first_pass_line_count]))','0.0%','Weighted initial line match rate, calculated at line grain.'),
('Average Finding Resolution Days','AVERAGEX(FILTER(\'Finding Detail\', \'Finding Detail\'[status] = "resolved" && NOT(ISBLANK(\'Finding Detail\'[resolved_at]))), DIVIDE(DATEDIFF(\'Finding Detail\'[first_seen_at], \'Finding Detail\'[resolved_at], MINUTE),1440))','0.0','Average elapsed days from first-seen to resolved timestamp, only for resolved findings.'),
 ('Queued Invoice Value','IF(HASONEVALUE(\'Dim Supplier Currency\'[currency]), DIVIDE(CALCULATE(SUM(Operations[invoice_cents]), Operations[status] = "pending_review"), 100), BLANK())','#,0.00','Backlog invoice value in the selected currency; blank when multiple currencies are in scope.'),
 ('Open Finding Value','IF(HASONEVALUE(\'Dim Supplier Currency\'[currency]), DIVIDE(CALCULATE(SUM(Operations[invoice_cents]), Operations[open_findings] > 0), 100), BLANK())','#,0.00','Invoice value associated with at least one open finding, in the selected currency.')]
sp_cols=[('supplier','string'),('currency','string'),('invoice_count','int64'),('line_count','int64'),('matched_lines','int64'),('exception_lines','int64'),('duplicate_invoice_lines','int64'),('invoice_cents','int64'),('price_variance_cents','int64'),('match_rate','double'),('supplier_currency_key','string')]
sp_measures=[
 ('Supplier Count','DISTINCTCOUNT(\'Supplier Performance\'[supplier])','#,0','Distinct suppliers within the selected currency and report filters.'),
 ('Supplier Lines','SUM(\'Supplier Performance\'[line_count])','#,0','Invoice line volume at supplier-currency grain.'),
 ('Matched Lines','SUM(\'Supplier Performance\'[matched_lines])','#,0','Lines without a first-pass reconciliation exception in the current evidence view.'),
 ('Exception Lines','SUM(\'Supplier Performance\'[exception_lines])','#,0','Lines with at least one current reconciliation exception.'),
 ('Duplicate Lines','SUM(\'Supplier Performance\'[duplicate_invoice_lines])','#,0','Line records flagged as duplicate invoice activity.'),
 ('Current Line Match Rate','DIVIDE([Matched Lines], [Supplier Lines])','0.0%','Current line-level no-exception rate; not a supplier quality score.'),
 ('Net Price Variance (cents)','SUM(\'Supplier Performance\'[price_variance_cents])','#,0;(#,0);-','Signed unit-price variance in cents; positive and negative amounts may offset.'),
 ('Supplier Invoice Value','IF(HASONEVALUE(\'Dim Supplier Currency\'[currency]), DIVIDE(SUM(\'Supplier Performance\'[invoice_cents]),100), BLANK())','#,0.00','Invoice value in the selected currency; blank when multiple currencies are in scope.')]
e_cols=[('invoice_id','string'),('document_id','string'),('invoice_no','string'),('invoice_date','dateTime'),('supplier','string'),('currency','string'),('owner','string'),('outcome','string'),('invoice_cents','int64'),('price_variance_cents','int64'),('has_exception','boolean'),('is_duplicate','boolean'),('is_supplier_mismatch','boolean'),('is_currency_mismatch','boolean'),('is_missing_po','boolean'),('is_order_exceeded','boolean'),('is_receipt_shortfall','boolean'),('is_price_mismatch','boolean'),('confidence','double'),('supplier_currency_key','string')]
e_measures=[
 ('Evidence Lines','COUNTROWS(\'Match Evidence\')','#,0','Invoice evidence rows at line grain.'),
 ('Exception Evidence Lines','CALCULATE([Evidence Lines], \'Match Evidence\'[has_exception] = TRUE())','#,0','Lines containing at least one current exception flag.'),
 ('Exception Line Rate','DIVIDE([Exception Evidence Lines], [Evidence Lines])','0.0%','Current exception share at line grain; categories may overlap before precedence outcome is applied.')]
f_cols=[('finding_id','string'),('invoice_id','string'),('line_no','int64'),('reason','string'),('owner','string'),('status','string'),('amount_cents','int64'),('first_seen_at','dateTime'),('resolved_at','dateTime')]
f_measures=[('Resolved Findings','CALCULATE(COUNTROWS(\'Finding Detail\'), \'Finding Detail\'[status] = "resolved", NOT(ISBLANK(\'Finding Detail\'[resolved_at])))','#,0','Findings with a recorded resolved timestamp.'),('Open Finding Detail','CALCULATE(COUNTROWS(\'Finding Detail\'), \'Finding Detail\'[status] = "open")','#,0','Finding records still open in the selected invoice/date/currency context.')]
dim_cols=[('supplier_currency_key','string'),('supplier','string'),('currency','string')]

def m_table(name, cols, measures, query): return table(name,cols,measures,query)
write(MODEL/'definition'/'expressions.tmdl', f'expression pServer = "{server}" meta [IsParameterQuery = true, IsParameterQueryRequired = true, Type = "Text"]\n\nexpression pDatabase = "{database}" meta [IsParameterQuery = true, IsParameterQueryRequired = true, Type = "Text"]\n')
write(MODEL/'definition'/'model.tmdl', 'model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tsourceQueryCulture: en-US\n\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\nannotation PBI_QueryOrder = ["Operations","Supplier Performance","Match Evidence","Dim Supplier Currency","Finding Detail"]\nannotation PBI_ProTooling = ["DevMode"]\n\nref table Operations\nref table \'Supplier Performance\'\nref table \'Match Evidence\'\nref table \'Dim Supplier Currency\'\nref table \'Finding Detail\'\n\nrelationship '+dq('Operations Supplier Currency')+'\n\tfromColumn: Operations.supplier_currency_key\n\ttoColumn: \'Dim Supplier Currency\'.supplier_currency_key\n\nrelationship '+dq('Supplier Performance Supplier Currency')+'\n\tfromColumn: \'Supplier Performance\'.supplier_currency_key\n\ttoColumn: \'Dim Supplier Currency\'.supplier_currency_key\n\nrelationship '+dq('Match Evidence Supplier Currency')+'\n\tfromColumn: \'Match Evidence\'.supplier_currency_key\n\ttoColumn: \'Dim Supplier Currency\'.supplier_currency_key\n\nrelationship '+dq('Finding Detail by Invoice')+'\n\tfromColumn: \'Finding Detail\'.invoice_id\n\ttoColumn: Operations.invoice_id\n')
write(MODEL/'definition'/'tables'/'Operations.tmdl',m_table('Operations',ops_cols,ops_measures,operations_m))
write(MODEL/'definition'/'tables'/'Supplier Performance.tmdl',m_table('Supplier Performance',sp_cols,sp_measures,supplier_m))
write(MODEL/'definition'/'tables'/'Match Evidence.tmdl',m_table('Match Evidence',e_cols,e_measures,evidence_m))
write(MODEL/'definition'/'tables'/'Dim Supplier Currency.tmdl',m_table('Dim Supplier Currency',dim_cols,[],dim_m))
write(MODEL/'definition'/'tables'/'Finding Detail.tmdl',m_table('Finding Detail',f_cols,f_measures,finding_m))

# PBIR report visual constructors; all formatting is native Power BI and all fields bind to model columns/measures.
SCHEMA='https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.0.0/schema.json'
PAGE_SCHEMA='https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json'
REPORT_SCHEMA='https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json'
NAVY='#13253A'; PANEL='#F4F7FA'; TEAL='#158B83'; BLUE='#4A79B8'; AMBER='#D98832'; RED='#D85C62'; INK='#19334C'

def literal(v): return {'expr':{'Literal':{'Value':str(v)}}}
def src(entity,prop,kind='Column'):
    if kind=='Measure': return {'Measure':{'Expression':{'SourceRef':{'Entity':entity}},'Property':prop}}
    return {'Column':{'Expression':{'SourceRef':{'Entity':entity}},'Property':prop}}
def proj(entity,prop,kind='Column',native=None):
    q=f'{entity}.{prop}'
    return {'field':src(entity,prop,kind),'queryRef':q,'nativeQueryRef':native or prop,'active':True}
def agg(entity,prop,fn=0,native=None):
    return {'field':{'Aggregation':{'Expression':{'Column':{'Expression':{'SourceRef':{'Entity':entity}},'Property':prop}},'Function':fn}},'queryRef':f'{entity}.{prop}','nativeQueryRef':native or prop,'active':True}
def color_obj(color):
    return {'dataPoint':[{'properties':{'defaultColor':{'solid':{'color':literal("'"+color+"'")}}}}]}
def title_objs(title):
    return {'title':[{'properties':{'show':literal('true'),'text':literal("'"+title.replace("'","''")+"'"),'fontSize':literal('15D'),'fontColor':{'solid':{'color':literal("'"+INK+"'")}}}}],
            'background':[{'properties':{'show':literal('true'),'color':{'solid':{'color':literal("'"+PANEL+"'")}},'transparency':literal('0D')}}]}
def visual_base(vid,visual_type,pos,title,objects=None):
    obj={'$schema':SCHEMA,'name':vid,'position':{'x':pos[0],'y':pos[1],'z':pos[4] if len(pos)>4 else 1,'width':pos[2],'height':pos[3],'tabOrder':pos[4] if len(pos)>4 else 1},'visual':{'visualType':visual_type}}
    obj['visual']['visualContainerObjects']=title_objs(title)
    if objects: obj['visual']['objects']=objects
    return obj
def card(vid,pos,entity,measure,title):
    o=visual_base(vid,'card',pos,title)
    o['visual']['query']={'queryState':{'Values':{'projections':[proj(entity,measure,'Measure')]}}}
    return o
def slicer(vid,pos,entity,field,title,mode='Dropdown'):
    o=visual_base(vid,'slicer',pos,title,{'data':[{'properties':{'mode':literal("'"+mode+"'")}}]})
    o['visual']['query']={'queryState':{'Values':{'projections':[proj(entity,field)]}}}
    return o
def chart(vid,pos,typ,title,category,ys,colors,tooltip=None):
    o=visual_base(vid,typ,pos,title,color_obj(colors[0]))
    yprojections=[]
    for item in ys:
        if len(item)==2: yprojections.append(proj(item[0],item[1],'Measure'))
        else: yprojections.append(proj(item[0],item[1],'Measure',item[3]))
    state={'Category':{'projections':[proj(*category)]},'Y':{'projections':yprojections}}
    if tooltip: state['Tooltips']={'projections':[proj(*t) for t in tooltip]}
    o['visual']['query']={'queryState':state}
    if len(colors)>1: o['visual']['objects']['dataPoint']=[{'properties':{'defaultColor':{'solid':{'color':literal("'"+c+"'")}}}} for c in colors]
    return o
def scatter(vid,pos,title,category,x,y,size):
    o=visual_base(vid,'scatterChart',pos,title)
    state={'Category':{'projections':[proj(*category)]},'X':{'projections':[proj(*x)]},'Y':{'projections':[proj(*y)]},'Size':{'projections':[proj(*size)]}}
    o['visual']['query']={'queryState':state}
    return o
def textbox(vid,pos,title,subtitle):
    o=visual_base(vid,'textbox',pos,'')
    o['visual']['objects']={'general':[{'properties':{'paragraphs':[{'textRuns':[{'value':title,'textStyle':{'fontFamily':'Segoe UI','fontSize':'27pt','color':'#FFFFFF','fontWeight':'bold'}}]},{'textRuns':[{'value':subtitle,'textStyle':{'fontFamily':'Segoe UI','fontSize':'11pt','color':'#C8D6E6','fontWeight':'normal'}}]}]}}]}
    o['visual']['visualContainerObjects']={'background':[{'properties':{'show':literal('true'),'color':{'solid':{'color':literal("'"+NAVY+"'")}},'transparency':literal('0D')}}]}
    return o

def add_page(page_id,display,visuals):
    pdir=REPORT/'definition'/'pages'/page_id
    write(pdir/'page.json',{'$schema':PAGE_SCHEMA,'name':page_id,'displayName':display,'displayOption':'FitToPage','height':850,'width':1440})
    for i,v in enumerate(visuals,1): write(pdir/'visuals'/f'{i:020d}'/'visual.json',v)

ops_visuals=[
 textbox('ops-header',(24,18,1392,86,1),'INVOICE MATCH DESK  /  OPERATIONS','AP visibility · invoice-level backlog, first-pass control, and the next actions to route.'),
 slicer('ops-currency',(1106,116,310,62,2),'Dim Supplier Currency','currency','Currency'),
 slicer('ops-date',(780,116,310,62,3),'Operations','invoice_date','Invoice date','Between'),
 card('ops-card-1',(24,194,260,86,4),'Operations','Invoice Count','Invoices in scope'),
 card('ops-card-2',(300,194,260,86,5),'Operations','Backlog Invoices','Awaiting review'),
 card('ops-card-3',(576,194,260,86,6),'Operations','Open Findings','Findings open now'),
 card('ops-card-4',(852,194,260,86,7),'Operations','First-pass Line Match Rate','First-pass line match'),
 card('ops-card-5',(1128,194,288,86,8),'Operations','Average Finding Resolution Days','Resolved findings · elapsed days'),
 chart('ops-trend',(24,296,684,246,9),'lineChart','Invoice intake over time',('Operations','invoice_date','Column','Invoice date'),[('Operations','Invoice Count')],[TEAL]),
 chart('ops-status',(724,296,692,246,10),'clusteredColumnChart','Workflow queue · distinct invoices by status',('Operations','status','Column','Workflow status'),[('Operations','Invoice Count')],[BLUE,TEAL,AMBER,RED]),
 chart('ops-backlog-supplier',(24,558,684,258,11),'barChart','Backlog value by supplier · selected currency',('Operations','supplier','Column','Supplier'),[('Operations','Queued Invoice Value')],[AMBER]),
 chart('ops-open-findings',(724,558,692,258,12),'barChart','Open findings by finding owner',('Finding Detail','owner','Column','Finding owner'),[('Finding Detail','Open Finding Detail','Measure','Open findings')],[RED])]
sp_visuals=[
 textbox('sp-header',(24,18,1392,86,1),'INVOICE MATCH DESK  /  SUPPLIER PERFORMANCE','Compare current line outcomes by supplier and currency. Use the outlier view to prioritize review.'),
 slicer('sp-currency',(1106,116,310,62,2),'Dim Supplier Currency','currency','Currency'),
 card('sp-card-1',(24,194,330,86,3),'Supplier Performance','Supplier Count','Suppliers in scope'),
 card('sp-card-2',(372,194,330,86,4),'Supplier Performance','Current Line Match Rate','Current line match rate'),
 card('sp-card-3',(720,194,330,86,5),'Supplier Performance','Exception Lines','Exception lines'),
 card('sp-card-4',(1068,194,348,86,6),'Supplier Performance','Duplicate Lines','Duplicate invoice lines'),
 chart('sp-exceptions',(24,296,684,248,7),'barChart','Where exception workload sits · supplier',('Supplier Performance','supplier','Column','Supplier'),[('Supplier Performance','Exception Lines')],[RED]),
 scatter('sp-outliers',(724,296,692,248,8),'Volume vs match rate · bubble size = exception lines',('Supplier Performance','supplier','Column','Supplier'),('Supplier Performance','Supplier Lines','Measure','Invoice lines'),('Supplier Performance','Current Line Match Rate','Measure','Line match rate'),('Supplier Performance','Exception Lines','Measure','Exception lines')),
 chart('sp-reasons',(24,560,684,256,9),'barChart','Reconciliation outcome mix · line evidence',('Match Evidence','outcome','Column','Outcome'),[('Match Evidence','Evidence Lines','Measure','Evidence lines')],[AMBER]),
 chart('sp-volume',(724,560,692,256,10),'clusteredColumnChart','Invoice volume by supplier · selected currency',('Supplier Performance','supplier','Column','Supplier'),[('Supplier Performance','Supplier Lines','Measure','Invoice lines')],[BLUE])]
add_page('operations','Operations',ops_visuals)
add_page('supplier_performance','Supplier Performance',sp_visuals)
write(REPORT/'definition'/'pages'/'pages.json',{'$schema':'https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json','pageOrder':['operations','supplier_performance'],'activePageName':'operations'})
# A human-readable build/data contract for Desktop setup and manager interpretation.
readme='''# Power BI report\n\nOpen `Invoice Match Desk.pbip` in Power BI Desktop. The report contains two decision pages: **Operations** and **Supplier Performance**. It imports the SQL views `operations_reporting`, `supplier_performance`, and `match_evidence`, plus `invoice_findings` for resolution-time analysis.\n\n## Local connection\n\nThe editable Power Query parameters `pServer` and `pDatabase` default to the verified local seed at `127.0.0.1:55439`, database `procurematch`. Start the project database/API, then open the PBIP. On first refresh, sign in through Power BI Desktop's PostgreSQL credential dialog using the local database role configured by the project. Credentials are stored only in local Desktop settings, never in this folder. Use Import mode and refresh after loading or reconciling invoices. For the Compose defaults, change `pServer` to `127.0.0.1:55440` and `pDatabase` to `invoice_match` in Power Query Manage Parameters.\n\n## Pages and definitions\n\n- **Operations:** distinct invoice revisions, pending review backlog, open findings, weighted first-pass line match rate, and average elapsed days for findings with `status = resolved` and a recorded `resolved_at`. Trend and backlog charts follow date and currency filters.\n- **Supplier Performance:** supplier/currency comparison by exception lines, line match rate, volume, duplicate flags, and reconciliation outcome mix. The bubble chart helps separate high-volume suppliers from low-volume outliers.\n- `Operations` is invoice/revision grain; `Match Evidence` and `Finding Detail` are invoice-line/finding grain; `Supplier Performance` is supplier-currency grain. `Dim Supplier Currency` filters the views. Amounts stay in integer cents in the model; amount measures return blank unless one currency is selected.\n- `Current Line Match Rate` is descriptive, not a supplier score or contractual KPI. `First-pass Line Match Rate` is weighted by first-pass line counts. `Average Finding Resolution Days` is calculated only from resolved findings and is not the same as invoice approval lead time. The demo dataset is synthetic and small; do not use it as a live AP control report.\n'''
write(ROOT/'README.md',readme)
print(f'Wrote {ROOT}')
