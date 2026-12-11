"""IndicWiki local multi-user prototype. Run from the existing project root."""
import csv, hashlib, hmac, os, secrets, sqlite3, subprocess, sys, time, shutil
from pathlib import Path
import streamlit as st
import fcntl

ROOT = Path(__file__).resolve().parent
STATE = ROOT / '.portal'
STATE.mkdir(mode=0o700, exist_ok=True)
DB = STATE / 'users.db'
LOCK = STATE / 'engine.lock'
LANGS = {'Telugu':'te','Hindi':'hi','Tamil':'ta','Bengali':'bn','Kannada':'kn','Gujarati':'gu','Marathi':'mr'}
TARGETS = {'te':30000,'hi':30000, **{k:5000 for k in ('ta','bn','kn','gu','mr')}}

def db():
    return sqlite3.connect(DB, timeout=15)

def digest(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()

def add_user(name, password, role):
    salt = secrets.token_hex(16)
    with db() as c:
        c.execute('INSERT INTO users VALUES (?,?,?,?)',(name,salt,digest(password,salt),role))

def init():
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,salt TEXT,hash TEXT,role TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,owner TEXT,label TEXT,status TEXT,created REAL)')
        count = c.execute('SELECT count(*) FROM users').fetchone()[0]
        if not count:
            password = os.getenv('INDICWIKI_ADMIN_PASSWORD','')
            if len(password)<12:
                st.error('First setup: set INDICWIKI_ADMIN_PASSWORD to a password of at least 12 characters in the terminal, then restart.')
                st.stop()
            salt=secrets.token_hex(16)
            c.execute('INSERT OR IGNORE INTO users VALUES (?,?,?,?)',('admin',salt,digest(password,salt),'admin'))

def role_of(name):
    with db() as c:
        row=c.execute('SELECT role FROM users WHERE name=?',(name,)).fetchone()
    return row[0] if row else None

def launch(owner, label, commands, move=()):
    # Fixed server-generated arguments only; worker holds an OS lock across sessions.
    import json
    job=secrets.token_hex(12)
    with db() as c:
        c.execute('INSERT INTO jobs VALUES (?,?,?,?,?)',(job,owner,label,'Queued',time.time()))
    spec=STATE/f'{job}.json'
    spec.write_text(json.dumps({'commands':commands,'move':list(move)}))
    with (STATE/f'{job}.log').open('wb') as out:
        subprocess.Popen([sys.executable,str(ROOT/'app.py'),'--worker',job],cwd=ROOT,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
    return job

def worker(job):
    import json
    spec=json.loads((STATE/f'{job}.json').read_text())
    def status(s):
        with db() as c: c.execute('UPDATE jobs SET status=? WHERE id=?',(s,job))
    try:
        with LOCK.open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            status('Running')
            for rel in spec['move']:
                source=ROOT/rel
                if source.exists():
                    dest=STATE/'backups'/job/rel
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.move(str(source),str(dest))
                    print('Backed up:',rel,flush=True)
            env=os.environ.copy(); env['PYTHONUNBUFFERED']='1'
            for cmd in spec['commands']:
                print('Running:', ' '.join(cmd),flush=True)
                subprocess.run([sys.executable,*cmd],cwd=ROOT,env=env,check=True)
            status('Completed')
    except Exception as e:
        print('Job stopped:',e,flush=True); status('Failed')
    finally:
        (STATE/f'{job}.json').unlink(missing_ok=True)

if __name__=='__main__' and len(sys.argv)==3 and sys.argv[1]=='--worker':
    worker(sys.argv[2]); sys.exit(0)

# Article library: reads existing manifests and XML, without modifying engine files.
import html, re, xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlsplit
from collections import Counter


def article_index():
    rows=[]; errors=[]
    for path in sorted((ROOT/'output').glob('**/manifest_*.csv')):
        try:
            with path.open(encoding='utf-8-sig', newline='') as f:
                for r in csv.DictReader(f):
                    if not r.get('title') or not r.get('page_id') or not r.get('chunk_file'): continue
                    lang=r.get('lang') or path.stem.split('_')[-1]
                    domain=r.get('domain') or ('species' if path.parent.parent.parent.name=='output' else path.parent.parent.parent.name)
                    if lang not in TARGETS: continue
                    title=r['title']; words=int(r.get('words') or 0)
                    kind='Category' if title.startswith('Category:') else ('Article' if words>0 else 'Redirect')
                    xml=path.parent/Path(r['chunk_file']).name
                    rows.append(dict(title=title,lang=lang,domain=domain,batch=path.parent.name,words=words,kind=kind,id=r['page_id'],qid=r.get('qid',''),xml=xml,manifest=path))
        except (OSError, ValueError, csv.Error) as e: errors.append(f'{path.name}: {e}')
    return rows, errors


def load_page(row):
    # Exports may contain an incomplete final XML file while generation is running.
    for _, el in ET.iterparse(row['xml'],events=('end',)):
        if el.tag.rsplit('}',1)[-1]=='page':
            pid=el.findtext('{*}id'); title=el.findtext('{*}title')
            if pid==row['id'] and title==row['title']:
                return el.findtext('{*}revision/{*}text') or ''
            el.clear()
    raise ValueError('Page not found in the XML export.')


def safe_url(url):
    try:
        u=urlsplit(url)
        return url if u.scheme in ('https','http') and u.netloc and not u.username and not u.password and not any(c.isspace() or ord(c)<32 for c in url) else ''
    except ValueError: return ''


def wiki_url(base,title):
    return base.rstrip('/')+'/'+quote(title.replace(' ','_'),safe=':') if safe_url(base) and not urlsplit(base).query and not urlsplit(base).fragment else ''


def render_preview(text, title, lang, wiki_base=''):
    """Limited renderer for the actual engine's generated wikitext dialect.
    All source text is escaped; no source HTML or template code is executed.
    """
    esc=lambda x: html.escape(str(x),quote=True)
    refs=[]; named={}; cats=[]; related=[]; omitted=[]
    token=re.compile(r'<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*?/>|\[\[[^\n]*?\]\]|\[https?://[^\]\n]+\]|\{\{[^{}\n]*\}\}|\x00REF\d+\x00|\x00LIST\x00',re.I|re.S)
    def link(href,label):
        return f'<a href="{esc(href)}" target="_blank" rel="noopener noreferrer">{label}</a>' if safe_url(href) else label
    def format_text(s):
        s=esc(s)
        s=re.sub(r"&#x27;{1}(?:&#x27;){2}(.*?)&#x27;(?:&#x27;){2}",r'<strong>\1</strong>',s)
        s=re.sub(r"(?:&#x27;){2}(.*?)(?:&#x27;){2}",r'<em>\1</em>',s)
        return s
    def inline(s):
        out=[]; pos=0
        for m in token.finditer(s):
            out.append(format_text(s[pos:m.start()])); t=m.group(); pos=m.end()
            if t.startswith('\x00REF'):
                n=int(t[4:-1]); out.append(f'<sup><a href="#ref{n}">[{n}]</a></sup>')
            elif t=='\x00LIST\x00': out.append('')
            elif t.startswith('[['):
                parts=t[2:-2].split('|'); target=parts[0].strip(); label=parts[-1] if len(parts)>1 else target.lstrip(':')
                if target.lower().startswith(('file:','image:')):
                    filename=unquote(target.split(':',1)[1]).replace(' ','_'); url='https://commons.wikimedia.org/wiki/Special:FilePath/'+quote(filename,safe='')+'?width=360'
                    filepage='https://commons.wikimedia.org/wiki/File:'+quote(filename,safe='')
                    out.append(f'<figure><a href="{esc(filepage)}" target="_blank" rel="noopener noreferrer"><img src="{esc(url)}" alt="{esc(filename)}" loading="lazy"></a><figcaption>{link(filepage,"Image source · Wikimedia Commons")}</figcaption></figure>')
                elif target.lower().startswith('category:'):
                    cats.append(target.split(':',1)[1]); continue
                else:
                    related.append(target.lstrip(':')); out.append(link(wiki_url(wiki_base,target.lstrip(':')),format_text(label)) if wiki_base else f'<span class="wikilink">{format_text(label)}</span>')
            elif t.startswith('[http'):
                u,_,label=t[1:-1].partition(' '); out.append(link(u,format_text(label or u)))
            elif t.startswith('{{'):
                name=t[2:-2].split('|')[0].strip()
                if name.lower()=='taxonbar':
                    q=re.search(r'\bQ\d+\b',t); out.append(link('https://www.wikidata.org/wiki/'+q.group(),'Wikidata · '+q.group()) if q else '')
                elif name.lower()!='reflist': omitted.append(name)
            else: out.append(format_text(t))
        out.append(format_text(s[pos:])); return ''.join(out)
    def ref_replace(m):
        t=m.group(); name=re.search(r'\bname\s*=\s*["\']([^"\']+)["\']',t,re.I); key=name.group(1) if name else None
        body=re.sub(r'^<ref\b[^>]*>|</ref\s*>$','',t,flags=re.I|re.S) if not t.endswith('/>') else ''
        if key and key in named:
            n=named[key]
            if body and not refs[n-1]: refs[n-1]=body
        else:
            refs.append(body); n=len(refs)
            if key: named[key]=n
        return f'\x00REF{n}\x00'
    text=re.sub(r'<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*?/>',ref_replace,text,flags=re.I|re.S)
    text=re.sub(r'\{\{\s*Reflist\s*\}\}|<references\s*/>', '\x00LIST\x00',text,flags=re.I)
    def references():
        return '<ol class="refs">'+''.join(f'<li id="ref{i}">{inline(r) if r else "Reference text unavailable"}</li>' for i,r in enumerate(refs,1))+'</ol>'
    def cells(line,tag):
        # Split only the engine's cell separator; link pipes are not cell separators.
        parts=re.split(r'\s*(?:!!|\|\|)\s*',line)
        result=[]
        for p in parts:
            col=''
            if re.match(r'^\s*(?:colspan|style|class)\s*=',p):
                attrs,_,p=p.partition('|'); n=re.search(r'colspan\s*=\s*["\']?(\d+)',attrs)
                if n: col=f' colspan="{min(8,int(n.group(1)))}"'
            result.append(f'<{tag}{col}>{inline(p.strip())}</{tag}>')
        return ''.join(result)
    body=[]; toc=[]; table=False; row=False; list_tag=None; refs_done=False
    def close_list():
        nonlocal list_tag
        if list_tag: body.append('</'+list_tag+'>'); list_tag=None
    def close_row():
        nonlocal row
        if row: body.append('</tr>'); row=False
    for line in text.splitlines():
        line=line.strip()
        if line.startswith('{|'):
            close_list(); table=True; body.append('<table class="'+('infobox' if 'infobox' in line else 'wikitable')+'">'); continue
        if table:
            if line.startswith('|}'):
                close_row(); body.append('</table>'); table=False
            elif line.startswith('|-'): close_row()
            elif line.startswith(('!','|')):
                if not row: body.append('<tr>'); row=True
                body.append(cells(line[1:], 'th' if line.startswith('!') else 'td'))
            continue
        if line.startswith(('*','#')) and not line.upper().startswith('#REDIRECT'):
            typ='ul' if line.startswith('*') else 'ol'
            if list_tag!=typ: close_list(); body.append('<'+typ+'>'); list_tag=typ
            body.append('<li>'+inline(line.lstrip('*# '))+'</li>'); continue
        close_list()
        if not line: continue
        m=re.match(r'^(={2,6})\s*(.*?)\s*\1$',line)
        if m:
            label=m.group(2); anchor=f'section{len(toc)+1}'; toc.append((anchor,label)); level=len(m.group(1)); body.append(f'<h{level} id="{anchor}">{inline(label)}</h{level}>')
        elif line=='\x00LIST\x00': body.append(references()); refs_done=True
        elif line.upper().startswith('#REDIRECT'): body.append('<p>Redirects to '+inline(line[len('#REDIRECT'):].strip())+'</p>')
        else:
            content=inline(line)
            if content.strip(): body.append('<p>'+content+'</p>')
    close_list(); close_row()
    if table: body.append('</table>')
    if refs and not refs_done: body.append('<h2>References</h2>'+references())
    if cats: body.append('<div class="categories"><strong>Categories:</strong> '+ ' · '.join(link(wiki_url(wiki_base,'Category:'+c),esc(c)) for c in dict.fromkeys(cats))+'</div>')
    nav='<nav><strong>Contents</strong><ul>'+''.join(f'<li><a href="#{a}">{esc(t)}</a></li>' for a,t in toc)+'</ul></nav>' if toc else ''
    css='''body{font-family:system-ui,sans-serif;color:#202122;background:#fff;margin:0;line-height:1.75}main{max-width:1100px;margin:auto;padding:24px;overflow:auto}h1,h2{font-family:Georgia,serif;font-weight:normal;border-bottom:1px solid #a2a9b1;line-height:1.4}h1{font-size:2em}h2{margin-top:1.6em}a,.wikilink{color:#0645ad}a{text-decoration:none}a:hover{text-decoration:underline}p{margin:.7em 0}table{border-collapse:collapse;margin:1em 0;background:#f8f9fa;max-width:100%}th,td{border:1px solid #a2a9b1;padding:7px 10px;text-align:left;overflow-wrap:anywhere}th{background:#eaecf0}.infobox{float:right;width:32%;min-width:235px;margin:0 0 1em 1.4em;font-size:.9em}.infobox th[colspan]{text-align:center;background:#e3e9e3;font-size:1.15em}figure{margin:0;text-align:center}img{max-width:100%;height:auto}figcaption{font-size:.8em}nav{border:1px solid #ddd;background:#f8f9fa;padding:10px 16px;display:table;font-size:.9em;margin:1em 0}.categories{clear:both;border:1px solid #ddd;padding:10px;margin-top:25px}.refs{font-size:.9em}sup{font-size:.75em}@media(max-width:650px){.infobox{float:none;width:100%;margin:0 0 1em}main{padding:12px}}'''
    # Put contents after the infobox and lead, before first heading.
    first=next((i for i,b in enumerate(body) if b.startswith('<h')),len(body)); body.insert(first,nav)
    document=f'<!doctype html><html lang="{esc(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)}</title><style>{css}</style></head><body><main><h1>{esc(title)}</h1>'+''.join(body)+'</main></body></html>'
    return document,list(dict.fromkeys(related)),list(dict.fromkeys(omitted))


def library():
    import streamlit.components.v1 as components
    st.header('Browse articles')
    st.caption('Search generated pages from terminal runs and website jobs. Preview does not publish anything.')
    rows,errors=article_index()
    if errors: st.warning('Some manifests could not be read: '+ '; '.join(errors[:4]))
    if not rows: st.info('No generated articles yet. Choose Generate articles first.'); return
    a,b,c,d=st.columns(4)
    lang=a.selectbox('Language',['All',*LANGS],index=0,key='lib_lang')
    subset=[r for r in rows if lang=='All' or r['lang']==LANGS[lang]]
    domain=b.selectbox('Topic',['All',*sorted({r['domain'] for r in subset})],key='lib_domain')
    subset=[r for r in subset if domain=='All' or r['domain']==domain]
    batch=c.selectbox('Batch',['All',*sorted({r['batch'] for r in subset},key=lambda s:int(s[5:]) if s.startswith('batch') and s[5:].isdigit() else 0,reverse=True)],key='lib_batch')
    kind=d.selectbox('Page type',['Article','Category','Redirect','All'],key='lib_kind')
    subset=[r for r in subset if (batch=='All' or r['batch']==batch) and (kind=='All' or r['kind']==kind)]
    query=st.text_input('Search title, scientific name, Wikidata ID or page ID',key='lib_search').strip().casefold()
    full=st.checkbox('Also search inside article text',help='Searches XML files in the selected filters. Select a language and batch first for faster results.')
    if query:
        direct=[r for r in subset if any(query in str(r[k]).casefold() for k in ('title','qid','id'))]
        if full:
            found=set(); files={r['xml'] for r in subset}
            for file in files:
                try:
                    for _, el in ET.iterparse(file,events=('end',)):
                        if el.tag.rsplit('}',1)[-1]=='page':
                            if query in (el.findtext('{*}revision/{*}text') or '').casefold(): found.add((file,el.findtext('{*}id')))
                            el.clear()
                except (OSError,ET.ParseError): continue
            direct_keys={(r['xml'],r['id']) for r in direct}
            subset=[r for r in subset if (r['xml'],r['id']) in direct_keys or (r['xml'],r['id']) in found]
        else: subset=direct
    subset.sort(key=lambda r:int(r['id']) if r['id'].isdigit() else 0,reverse=True)
    st.write(f'**{len(subset):,} matching pages**')
    if not subset: st.info('No matches. Try another search or filter.'); return
    per=50; page_num=st.number_input('Results page',min_value=1,max_value=max(1,(len(subset)+per-1)//per),value=1,key='lib_results_'+str((lang,domain,batch,kind,query)))
    visible=subset[(page_num-1)*per:page_num*per]
    st.dataframe([{ 'Title':r['title'],'Language':r['lang'],'Batch':r['batch'],'Words':r['words'],'Page ID':r['id']} for r in visible],hide_index=True,use_container_width=True)
    row=st.selectbox('Select a page to read',visible,format_func=lambda r:f"{r['title']} · {r['lang']} · {r['batch']} · {r['id']}",key='lib_article')
    try: text=load_page(row)
    except (OSError,ET.ParseError,ValueError) as e: st.warning(f'Cannot read this page yet: {e}'); return
    st.divider(); x,y,z=st.columns(3); x.metric('Words',row['words']); y.metric('Page ID',row['id']); z.metric('Page type',row['kind'])
    base=st.text_input('MediaWiki article URL prefix (optional)',value=os.environ.get('INDICWIKI_WIKI_BASE',''),help='Example: http://localhost/mediawiki/index.php or http://localhost/wiki — use the prefix before an article title in your own wiki. Pages must already be imported.').strip()
    if base and not wiki_url(base,row['title']): st.warning('Enter an HTTP or HTTPS article URL prefix without a query or fragment.'); base=''
    doc,related,omitted=render_preview(text,row['title'],row['lang'],base)
    preview,details=st.tabs(['Read article','Details and downloads'])
    with preview:
        st.caption('Local Wikipedia-style preview · images load from Wikimedia Commons when available.')
        components.html(doc,height=1100,scrolling=True)
        st.download_button('Download browser-ready HTML',doc,file_name=f"article_{row['id']}.html",mime='text/html',help='Open the downloaded HTML file in Firefox or Chrome to read outside Streamlit.')
        if base: st.link_button('Open in MediaWiki (if imported)',wiki_url(base,row['title']))
        if omitted: st.caption('Templates not rendered in this local preview: '+', '.join(omitted))
        if related:
            matches=[r for r in rows if r['lang']==row['lang'] and r['title'] in related and r['id']!=row['id']]
            if matches:
                rr=st.selectbox('Read a related generated page',matches,format_func=lambda r:r['title'])
                if st.button('Preview related page'):
                    try: components.html(render_preview(load_page(rr),rr['title'],rr['lang'],base)[0],height=850,scrolling=True)
                    except (OSError,ET.ParseError,ValueError) as e: st.warning(str(e))
    with details:
        st.write({'Topic':row['domain'],'Batch':row['batch'],'Wikidata / source ID':row['qid'],'XML file':row['xml'].name})
        st.write('Length check: '+('300 words or more' if row['words']>=300 else 'Below 300 words' if row['kind']=='Article' else 'Not applicable'))
        st.caption('Length is from the export manifest. Translation accuracy and factual correctness still need human review.')
        st.download_button('Download article wikitext',text,f"article_{row['id']}.wiki")
        st.download_button('Download XML import file',row['xml'].read_bytes(),row['xml'].name,mime='application/xml')
        st.download_button('Download batch manifest',row['manifest'].read_bytes(),row['manifest'].name,mime='text/csv')
        with st.expander('Original wiki markup'): st.code(text,language=None)


st.set_page_config(page_title='IndicWiki',page_icon='📚',layout='wide')
init()
st.title('IndicWiki · Article workspace')
if 'user' not in st.session_state:
    with st.form('login'):
        name=st.text_input('Username'); password=st.text_input('Password',type='password')
        if st.form_submit_button('Sign in'):
            with db() as c: row=c.execute('SELECT salt,hash FROM users WHERE name=?',(name,)).fetchone()
            if row and hmac.compare_digest(digest(password,row[0]),row[1]):
                st.session_state.user=name; st.rerun()
            st.error('Incorrect username or password.')
    st.stop()
user=st.session_state.user
role=role_of(user)
if not role:
    del st.session_state.user; st.rerun()
admin=role=='admin'
st.sidebar.write(f'Signed in as **{user}** ({role})')
if st.sidebar.button('Sign out'):
    del st.session_state.user; st.rerun()
pages=['Home','Browse articles','Generate articles','Quality reports','My jobs','Help']
if admin: pages+=['Translations','Names in local script','Data management','Manage users']
page=st.sidebar.radio('Go to',pages)

def submit(label,commands,move=()):
    if not admin and page!='Generate articles': st.error('Administrator access required.'); return
    with db() as c:
        active=c.execute("SELECT count(*) FROM jobs WHERE owner=? AND status IN ('Queued','Running')",(user,)).fetchone()[0]
    if active: st.warning('You already have a pending job. Open My jobs.'); return
    job=launch(user,label,commands,move); st.success(f'Job submitted. Open My jobs to see progress. ID: {job[:8]}')

if page=='Home':
    st.write('Create encyclopedia articles in Indian languages. Choose Generate articles to start.')
    st.metric('Total article target','85,000')
    rows, errors=article_index()
    counts=Counter(r['lang'] for r in rows if r['kind']=='Article')
    st.metric('Generated articles',sum(counts.values()))
    st.table([{'Language':n,'Target':TARGETS[k],'Generated':counts[k],'Remaining':max(0,TARGETS[k]-counts[k])} for n,k in LANGS.items()])
    if errors: st.warning('Some manifests could not be read.')
    st.caption('Targets are project goals, not verified available article counts. Output is shared on the server.')
elif page=='Browse articles':
    library()
elif page=='Quality reports':
    st.header('Article quality reports')
    rows,errors=article_index()
    lang=LANGS[st.selectbox('Language',list(LANGS))]
    articles=[r for r in rows if r['lang']==lang and r['kind']=='Article']
    short=[r for r in articles if r['words']<300]
    a,b,c=st.columns(3); a.metric('Articles',len(articles)); b.metric('Below 300 words',len(short)); c.metric('At least 300 words',len(articles)-len(short))
    if short: st.dataframe([{'Title':r['title'],'Words':r['words'],'Batch':r['batch']} for r in short],hide_index=True)
    st.caption('Manifest-based length report only. See My jobs for engine language checks; human review is required for accuracy.')
    if errors: st.warning('Some manifests could not be read.')
elif page=='Generate articles':
    lang=LANGS[st.selectbox('Language',list(LANGS))]
    domain=st.selectbox('Topic',['species','galaxies'],format_func=lambda d:{'species':'Animals and species','galaxies':'Galaxies'}[d])
    count=st.number_input('How many articles?',1,500 if admin else 20,5)
    enrich=st.checkbox('Add photos and extra scientific information',value=False,disabled=domain!='species',help='May look up the entire species dataset and take a long time.')
    st.info('Uses existing translations and name dictionary. Does not call translation services automatically. Quality checks remain enabled.')
    if st.button('Generate articles',type='primary'):
        submit('Generate '+lang,[['make.py','--lang',lang,'--domain',domain,'--count',str(count)]+(['--enrich'] if enrich and domain=='species' else [])])
elif page=='My jobs':
    if st.button('Refresh progress'): st.rerun()
    with db() as c:
        rows=c.execute('SELECT id,owner,label,status,created FROM jobs '+('' if admin else 'WHERE owner=? ')+'ORDER BY created DESC',() if admin else (user,)).fetchall()
    if not rows: st.info('No jobs yet.')
    else:
        st.table([{'ID':r[0][:8],'User':r[1],'Task':r[2],'Status':r[3]} for r in rows])
        chosen=st.selectbox('View job log',rows,format_func=lambda r:f'{r[0][:8]} · {r[2]} · {r[3]}')
        log=STATE/f'{chosen[0]}.log'
        if log.exists():
            with log.open('rb') as f:
                f.seek(max(0,log.stat().st_size-40000)); st.code(f.read().decode(errors='replace'))
        st.caption('Refresh to see updates. Jobs are serialized to protect shared files.')
elif page=='Translations' and admin:
    lang=LANGS[st.selectbox('Language',list(LANGS))]
    service=st.selectbox('Translation service',['sarvam','gemini'])
    limit=st.number_input('Maximum new translations',1,500,5)
    st.info('Existing translations are preserved by default. Translation may use paid API credits. Use the corrected seed_phrases.py.')
    if st.button('Prepare translation draft'): submit('Export '+lang,[['seed_phrases.py','export','--lang',lang]])
    if st.button('Translate missing sentences'): submit('Translate '+lang,[['backend_api.py','--lang',lang,'--provider',service,'--limit',str(limit)]])
    if st.button('Import translations'): submit('Import '+lang,[['seed_phrases.py','import','--lang',lang,'--machine']])
    if st.button('Check sentence templates'): submit('Check '+lang,[['seed_phrases.py','check','--lang',lang]])
    if st.button('Prepare meaning review'): submit('Review '+lang,[['review_phrases.py','export','--lang',lang,'--phrase-dir','phrases/species']])
    for path in [ROOT/'drafts'/f'{lang}_strings.csv',ROOT/'review'/f'{lang}_backtrans.csv']:
        if path.exists(): st.download_button('Download '+path.name,path.read_bytes(),path.name,key=str(path))
elif page=='Names in local script' and admin:
    lang=LANGS[st.selectbox('Language',list(LANGS))]
    category=st.selectbox('Name type',['place','authority','taxon_family'])
    limit=st.number_input('Maximum names',1,500,25)
    st.caption('Requires AI4Bharat IndicXlit and an existing terminology ledger. Review machine results before relying on them.')
    if st.button('Prepare technical dictionary'): submit('Extract terms '+lang,[['terms_ledger.py','extract','--lang',lang]])
    if st.button('Convert names'): submit('Transliterate '+lang,[['backend_translit.py','--lang',lang,'--only',category,'--limit',str(limit)]])
    p=ROOT/'ledger'/f'{lang}_terms.csv'
    if p.exists(): st.download_button('Download dictionary',p.read_bytes(),p.name)
elif page=='Data management' and admin:
    st.warning('These actions change shared source data. Selected old files are moved to .portal/backups, not permanently deleted. Article output and progress are retained.')
    choices={'Source trait databases':'data/traitdata','Species records':'data/raw/animals.jsonl','Wikidata lookup cache':'data/wikidata_cache.json'}
    selected=st.multiselect('Move old data to backup',list(choices))
    confirm=st.checkbox('I understand this affects all users.')
    if st.button('Back up selected data',disabled=not(selected and confirm)):
        submit('Backup data',[],[choices[x] for x in selected])
    if st.button('Download and prepare species data'):
        submit('Prepare species data',[['traitsource.py','fetch'],['traitsource.py','build','--out','data/raw/animals.jsonl']])
    if st.button('Fetch fresh Wikidata information'):
        submit('Wikidata lookup',[['enrich_wikidata.py','enrich','--source','data/raw/animals.jsonl']])
elif page=='Manage users' and admin:
    with db() as c: st.table([{'Username':r[0],'Role':r[1]} for r in c.execute('SELECT name,role FROM users ORDER BY name')])
    with st.form('newuser',clear_on_submit=True):
        name=st.text_input('New username'); password=st.text_input('Temporary password (12+ characters)',type='password'); newrole=st.selectbox('Role',['user','admin'])
        if st.form_submit_button('Create account'):
            if not name.strip() or len(password)<12: st.error('Enter a username and a password of at least 12 characters.')
            else:
                try: add_user(name.strip(),password,newrole); st.success('Account created.')
                except sqlite3.IntegrityError: st.error('Username already exists.')
elif page=='Help':
    st.markdown('''### Getting started
1. Choose **Generate articles**, a language and a topic.
2. Start with five articles. Photos are optional and can require many lookups.
3. Open **My jobs** and refresh to see the result.
4. Open **Browse articles** to search, read formatted previews or download HTML for your browser.
5. Ask an admin to prepare missing translations or review quality warnings.

**Administrator:** Prepare the draft, translate missing sentences, import, then check templates. Name conversion is separate. The engine writes article files under `output/`. A completed job is not a guarantee that every requested article passed QA. This prototype does not publish articles online.

**Safety:** Use this app on a trusted local machine. Do not run terminal pipeline jobs alongside portal jobs. API keys belong in server environment variables.''')
