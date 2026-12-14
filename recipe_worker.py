"""Isolated public recipe reader. No app database, cookies, credentials or scripts."""
import json, time, sys, zlib, os
import http.client as wn_http
import socket as wn_socket
import ssl as wn_ssl
import ipaddress as wn_ip
import html as wn_html
from html.parser import HTMLParser as WnHTMLParser
from urllib.parse import urlsplit as wn_urlsplit, urljoin as wn_urljoin
import re as wn_re

WN_RECIPE_MAX = 3_000_000
# Public DNS hostnames only. Each redirect is checked and TLS is pinned
# to a validated public IPv4 address. No cookies, credentials or proxy.
WN_RECIPE_RAW_LIMIT = 600
_RECIPE_SITES = (
    'allrecipes.com', 'budgetbytes.com', 'recipetineats.com',
    'simplyrecipes.com', 'spendwithpennies.com', 'loveandlemons.com',
    'tastesbetterfromscratch.com', 'natashaskitchen.com', 'skinnytaste.com',
    'foodnetwork.com', 'bbcgoodfood.com', 'sallysbakingaddiction.com',
    'thekitchn.com', 'delish.com', 'eatingwell.com', 'food.com',
    'gimmesomeoven.com', 'damndelicious.net', 'thepioneerwoman.com',
    'tasteofhome.com', 'wellplated.com', 'minimalistbaker.com',
    'cookieandkate.com', 'seriouseats.com', 'cookingclassy.com',
    'pinchofyum.com', 'inspiredtaste.net', 'cafedelites.com',
)
WN_RECIPE_HOSTS = frozenset(h for site in _RECIPE_SITES for h in (site,'www.'+site))

# Wider destinations are enabled only by the isolated local test runner.
WN_RECIPE_PUBLIC_TEST = os.environ.get("WN_RECIPE_PUBLIC_TEST") == "true"

def wn_recipe_url(raw):
    if not isinstance(raw,str) or not 1 <= len(raw) <= 2048 or any(ord(c)<33 or ord(c)>126 for c in raw) or '\\' in raw:
        raise ValueError('Invalid recipe URL')
    u=wn_urlsplit(raw)
    host=u.hostname or ''
    # DNS names only, no custom ports, credentials, IP literals, or local names.
    if u.scheme!='https' or u.netloc.lower()!=host or len(host)>253 or not wn_re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?',host):
        raise ValueError('Invalid recipe URL')
    if host.rsplit('.',1)[-1] in {'localhost','local','internal','test','invalid','example','onion','lan','home','corp','arpa'}:
        raise ValueError('Invalid recipe URL')
    if any(host == d or host.endswith('.'+d) for d in ('supabase.co','supabase.com','onrender.com','amazonaws.com','googleapis.com','azurewebsites.net','cloudapp.azure.com')):
        raise ValueError('Invalid recipe URL')
    if not WN_RECIPE_PUBLIC_TEST and host not in WN_RECIPE_HOSTS:raise ValueError('recipe_site_unsupported')
    path=u.path or '/'
    if not path.startswith('/') or path.startswith('//') or wn_re.search(r'%(?:00|0a|0d|5c)',path,wn_re.I):
        raise ValueError('Invalid recipe URL')
    # Strip query and fragment to avoid forwarding tracking tokens or credentials.
    return host,path


def wn_recipe_address(host):
    # Use absolute DNS names, IPv4 only, and reject all non-public answers.
    # IPv6-only sites are not supported by this local pilot.
    addresses=wn_socket.getaddrinfo(host+'.',443, family=wn_socket.AF_INET, type=wn_socket.SOCK_STREAM)
    if not addresses:raise ValueError('Invalid recipe destination')
    for a in addresses:
        ip=wn_ip.ip_address(a[4][0])
        if ip.version!=4 or not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            raise ValueError('Invalid recipe destination')
    return addresses[0][4][0]


class WnRecipeHTTPS(wn_http.HTTPSConnection):
    def connect(self):
        # Pin the checked address, while verifying TLS against the original host.
        raw=wn_socket.create_connection((wn_recipe_address(self.host),443),timeout=5)
        try:
            self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except BaseException:
            raw.close();raise


def wn_recipe_fetch(host,path):
    deadline=time.monotonic()+20
    seen=set()
    for hop in range(4):
        if (host,path) in seen or time.monotonic()>deadline:raise ValueError('Recipe page timed out or redirected repeatedly')
        seen.add((host,path))
        conn=WnRecipeHTTPS(host,timeout=5,context=wn_ssl.create_default_context())
        try:
            conn.request('GET',path,headers={'User-Agent':'WutNeed-Recipe/1.0','Accept':'text/html,application/xhtml+xml','Accept-Encoding':'gzip, identity','Connection':'close'})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308):
                loc=response.getheader('Location')
                if not loc or len(loc)>2048 or hop==3:raise ValueError('Recipe redirect unavailable')
                # Every hop is revalidated and DNS-pinned independently.
                host,path=wn_recipe_url(wn_urljoin('https://'+host+path,loc))
                continue
            if response.status in (401,403,429,451):raise ValueError('recipe_access_blocked')
            encoding=response.getheader('Content-Encoding','identity').strip().lower()
            if response.status!=200 or response.headers.get_content_type() not in ('text/html','application/xhtml+xml') or encoding not in ('identity','gzip'):
                raise ValueError('recipe_page_unavailable')
            length=response.getheader('Content-Length')
            if length is not None and not 0<=int(length)<=WN_RECIPE_MAX:raise ValueError('Recipe page too large')
            chunks=[];total=0;expanded=0
            inflater=zlib.decompressobj(16+zlib.MAX_WBITS) if encoding=='gzip' else None
            while True:
                if time.monotonic()>deadline:raise ValueError('Recipe page timed out')
                chunk=response.read1(min(32768,WN_RECIPE_MAX+1-total))
                if not chunk:break
                total+=len(chunk)
                if total>WN_RECIPE_MAX:raise ValueError('Recipe page too large')
                if inflater is not None:
                    chunk=inflater.decompress(chunk,WN_RECIPE_MAX+1-expanded)
                    if inflater.unconsumed_tail or inflater.unused_data:raise ValueError('Recipe page too large or invalid gzip')
                expanded+=len(chunk)
                if expanded>WN_RECIPE_MAX:raise ValueError('Recipe page too large')
                chunks.append(chunk)
            if inflater is not None and not inflater.eof:raise ValueError('Invalid gzip')
            return b''.join(chunks).decode('utf-8','replace')
        finally:conn.close()
    raise ValueError('Recipe redirect unavailable')


class WnRecipeMarkup(WnHTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.active=False;self.parts=[];self.blocks=[]
    def handle_starttag(self,tag,attrs):
        if tag=='script' and (dict(attrs).get('type') or '').lower().strip()=='application/ld+json':self.active=True;self.parts=[]
    def handle_data(self,data):
        if self.active:self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=='script' and self.active:
            self.active=False;self.blocks.append(''.join(self.parts));self.parts=[]


class WnRecipeMicrodata(WnHTMLParser):
    # Read explicit schema.org ingredient markup only; never execute page code.
    VOID={'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
    def __init__(self):
        super().__init__(convert_charrefs=True);self.stack=[];self.recipes=[]
    def handle_starttag(self,tag,attrs):
        if len(self.stack)>256:raise ValueError('Recipe markup too complex')
        a=dict(attrs);parent=self.stack[-1] if self.stack else None
        recipe=parent['recipe'] if parent else None
        hidden=(parent and parent['hidden']) or tag in {'script','style','template','noscript'}
        types=(a.get('itemtype') or '').split()
        if not hidden and 'itemscope' in a:
            if any(t in {'https://schema.org/Recipe','http://schema.org/Recipe'} for t in types):
                recipe={'@type':'Recipe','name':None,'recipeIngredient':[]};self.recipes.append(recipe)
            else:recipe=None
        props=(a.get('itemprop') or '').split()
        prop=next((x for x in props if x in {'name','recipeIngredient'}),None) if recipe is not None and not hidden and 'itemscope' not in a else None
        frame={'tag':tag,'recipe':recipe,'hidden':hidden,'prop':prop,'parts':[],'content':a.get('content')}
        self.stack.append(frame)
        if tag in self.VOID:self.finish()
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.VOID:self.handle_endtag(tag)
    def handle_data(self,data):
        if not self.stack or self.stack[-1]['hidden']:return
        for frame in reversed(self.stack):
            if frame['recipe'] is not self.stack[-1]['recipe']:break
            if frame['prop']:
                frame['parts'].append(data);break
    def finish(self):
        f=self.stack.pop();r=f['recipe'];prop=f['prop']
        if prop and r is not None:
            value=f['content'] if f['content'] is not None else ''.join(f['parts'])
            if prop=='name' and r['name'] is None:r['name']=value
            elif prop=='recipeIngredient':r[prop].append(value)
    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i]['tag']==tag:
                while len(self.stack)>i:self.finish()
                break
    def close(self):
        super().close()
        while self.stack:self.finish()


def wn_recipe_text(raw,limit):
    if not isinstance(raw,str):raise ValueError('Invalid ingredient text')
    value=' '.join(wn_html.unescape(raw).split())
    if not value or len(value)>limit or any(ord(c)<32 or 127<=ord(c)<=159 or 0xD800<=ord(c)<=0xDFFF for c in value) or '<' in value or '>' in value:
        raise ValueError('Ingredient needs manual review')
    return value


# Keep source quantities, units, qualifiers and repeated ingredients.
# The parent allows 40 strings of 100 characters. Reassemble long rows for
# editing in the preview. Never save a shortened line without review.
def wn_recipe_clean_items(items):
    rows=[]
    for raw in items:
        line=wn_recipe_text(raw,WN_RECIPE_RAW_LIMIT)
        if len(line)<=100 and not line.startswith("⟦wn:"):
            rows.append(line)
        else:
            parts=[line[i:i+80] for i in range(0,len(line),80)]
            for i,part in enumerate(parts,1):
                rows.append(f"⟦wn:{i}/{len(parts)}⟧{part}⟦/⟧")
    if len(rows)>40:raise ValueError("Ingredient needs manual review")
    return rows


def wn_recipe_extract(page):
    parser=WnRecipeMarkup();parser.feed(page);parser.close()
    found=[]
    for block in parser.blocks:
        try:doc=json.loads(block)
        except (ValueError,RecursionError):continue
        queue=[doc];seen=0
        while queue:
            obj=queue.pop();seen+=1
            if seen>20000:raise ValueError('Recipe metadata too complex')
            if isinstance(obj,list):queue.extend(obj)
            elif isinstance(obj,dict):
                types=obj.get('@type',[]);types=[types] if isinstance(types,str) else types
                if isinstance(types,list) and any(t in ('Recipe','https://schema.org/Recipe','http://schema.org/Recipe') for t in types):
                    found.append(obj)
                queue.extend(v for v in obj.values() if isinstance(v,(dict,list)))
    def collect(found):
        results=[]
        for r in found:
            ingredients=r.get('recipeIngredient')
            if not isinstance(ingredients,list) or not 1<=len(ingredients)<=40:continue
            try:result={'name':wn_recipe_text(r.get('name'),160)[:60], 'items':wn_recipe_clean_items(ingredients)}
            except ValueError:continue
            if result not in results:results.append(result)
        return results
    results=collect(found)
    if not results:
        micro=WnRecipeMicrodata();micro.feed(page);micro.close();results=collect(micro.recipes)
    if len(results)!=1:raise ValueError('recipe_no_data' if not results else 'recipe_multiple')
    return results[0]




def main():
    # The parent imposes a hard wall-clock timeout, including DNS and parsing.
    # On Linux additionally bound CPU and address space. Windows local tests
    # use the parent timeout and the same input/output limits.
    if sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(10,11))
        resource.setrlimit(resource.RLIMIT_AS,(192*1024*1024,192*1024*1024))
    try:
        data=json.loads(sys.stdin.buffer.read(4097))
        host,path=wn_recipe_url(data['url'])
        result=wn_recipe_extract(wn_recipe_fetch(host,path));result['source']=host
        out={'result':result}
    except (ValueError,TypeError,KeyError,OSError,wn_http.HTTPException,zlib.error,RecursionError,MemoryError) as e:
        code=str(e)
        out={'error':code if code in {'recipe_access_blocked','recipe_page_unavailable','recipe_no_data','recipe_multiple','recipe_site_unsupported'} else 'recipe_page_unavailable'}
    sys.stdout.write(json.dumps(out,ensure_ascii=True))

if __name__=='__main__':main()
