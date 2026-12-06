import urllib.request, concurrent.futures as cf, re, sys
UA={'User-Agent':'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36','Accept':'application/rss+xml,application/xml,text/xml,*/*'}
urls=[l.strip() for l in sys.stdin if l.strip()]
def t(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=20) as r:
            b=r.read(400000).decode('utf-8','ignore')
        n=len(re.findall(r'<item[\s>]|<entry[\s>]',b)); ti=re.findall(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>',b)[1:2]
        return f"{'OK ' if n else 'NO '}{n:3d} {u}  | {ti[0][:70] if ti else ''}"
    except Exception as e: return f"ERR     {u}  | {str(e)[:60]}"
with cf.ThreadPoolExecutor(16) as ex:
    for x in ex.map(t,urls): print(x)
