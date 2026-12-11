"""Public, bounded crypto source adapters. No credentials needed for base sources."""
import os, re, math, json, time
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.error import HTTPError
from datetime import datetime, timezone
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from .crypto_supply_events import event_values, market_values

DEX="https://api.dexscreener.com"
CG="https://api.coingecko.com/api/v3"
LLAMA="https://api.llama.fi"
PAPRIKA="https://api.coinpaprika.com/v1"
EVM={"ethereum":1,"bsc":56,"polygon":137,"arbitrum":42161,"base":8453,"optimism":10,"avalanche":43114,
     "gnosis":100,"celo":42220,"unichain":130,"ink":57073,"soneium":1868,"scroll":534352,"zksync":324}
EXPLORERS={"ethereum":"https://eth.blockscout.com","base":"https://base.blockscout.com","optimism":"https://optimism.blockscout.com","arbitrum":"https://arbitrum.blockscout.com",
           "gnosis":"https://gnosis.blockscout.com","polygon":"https://polygon.blockscout.com","celo":"https://celo.blockscout.com",
           "unichain":"https://unichain.blockscout.com","ink":"https://ink.blockscout.com","soneium":"https://soneium.blockscout.com",
           "scroll":"https://scroll.blockscout.com","zksync":"https://zksync.blockscout.com"}
CP_PLATFORM={"ethereum":"eth-ethereum","bsc":"bnb-binance-coin","polygon":"matic-polygon","arbitrum":"arb-arbitrum","base":"base-base","optimism":"op-optimism","avalanche":"avax-avalanche","solana":"sol-solana"}
STABLE={"USDT","USDC","DAI","USDE","USDS","TUSD","FDUSD","PYUSD","USDP","BUSD","USD1","USDD","FRAX","GUSD","LUSD","USDB"}
MAX_BYTES=16_000_000

def https_redirect_target(origin,target):
    src=urlsplit(origin);dst=urlsplit(target)
    if src.hostname!=dst.hostname or dst.username or dst.password:raise ValueError("UNTRUSTED_SOURCE_REDIRECT")
    if src.scheme=="https" and dst.scheme=="http":dst=dst._replace(scheme="https")
    if dst.scheme!="https":raise ValueError("INSECURE_SOURCE_REDIRECT")
    return urlunsplit(dst)

class _SameHostHTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        safe=https_redirect_target(req.full_url,newurl)
        return super().redirect_request(req,fp,code,msg,headers,safe)

def now():return time.time()
def num(v):
    try:
        if isinstance(v,bool):return None
        x=float(v)
        return x if math.isfinite(x) and x>=0 else None
    except (ValueError,TypeError,OverflowError):return None

def ratio(a,b):
    a,b=num(a),num(b)
    return a/b if a is not None and b and a<=b else None

def addr(chain,address):
    if not isinstance(address,str):return None
    if chain in EVM:
        return address.lower() if re.fullmatch(r"0x[0-9a-fA-F]{40}",address) else None
    if chain=="solana":
        return address if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}",address) else None
    return None

def get_json(url):
    headers={"User-Agent":"EAR-public-crypto-research/1.0","Accept":"application/json"}
    if url.startswith(CG+"/") and os.getenv("COINGECKO_DEMO_API_KEY"):
        headers["x-cg-demo-api-key"]=os.environ["COINGECKO_DEMO_API_KEY"]
    with build_opener(_SameHostHTTPSRedirect()).open(Request(url,headers=headers),timeout=12) as r:body=r.read(MAX_BYTES+1)
    if len(body)>MAX_BYTES:raise ValueError("SOURCE_CAPACITY")
    return json.loads(body)

def eligible(symbol,name):
    # Known non-target units excluded, no inference of legal underlying from a symbol.
    s=str(symbol).upper(); n=str(name).lower()
    return s not in STABLE and not any(x in n for x in ("tokenized stock","tokenized equity","stock token","leveraged token","stablecoin","wrapped bitcoin","wrapped ether"))

def market_rows(rows,source,seen):
    out={}
    if not isinstance(rows,list):raise ValueError("MARKET_SCHEMA")
    for r in rows:
        if not isinstance(r,dict) or not eligible(r.get("symbol"),r.get("name")):continue
        ident=r.get("id")
        if not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}",ident):continue
        cur=r if source=="COINGECKO" else r.get("quotes",{}).get("USD",{})
        px=num(cur.get("current_price" if source=="COINGECKO" else "price"))
        if not px:continue
        stamp=r.get("last_updated")
        try:
            ts=datetime.fromisoformat(stamp.replace("Z","+00:00")).timestamp()
            if not 0<=seen-ts<=7200:continue
        except (ValueError,TypeError,AttributeError):continue
        cs=num(r.get("circulating_supply")); total=num(r.get("total_supply")); maximum=num(r.get("max_supply"))
        cap=num(cur.get("market_cap")); vol=num(cur.get("total_volume" if source=="COINGECKO" else "volume_24h"))
        f={}
        for k,v in (("circulating_supply",cs),("total_supply",total),("max_supply",maximum),
                    ("market_cap",cap),("noncirculating_fraction",None if (q:=ratio(cs,total)) is None else 1-q),
                    ("max_unissued_fraction",None if (q:=ratio(cs,maximum)) is None else 1-q)):
            if v is not None:f[k]=v
        key=source.lower()+":"+ident
        out[key]={"id":key,"source":source,"asset":ident,"symbol":r.get("symbol",""),"price":px,
                  "seen":seen,"provider_time":ts,"liquidity":vol,"features":f,"identity":"PROVIDER_CRYPTO_ASSET_NOT_BENEFICIAL_OWNER"}
    return out

def coinpaprika_contract_id(obj):
    """Coin ID returned by exact platform+contract lookup; never symbol-match."""
    if not isinstance(obj,dict):raise ValueError("COINPAPRIKA_CONTRACT_SCHEMA")
    ident=obj.get("id")
    if not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}",ident):
        raise ValueError("COINPAPRIKA_CONTRACT_UNRESOLVED")
    return ident

def coinpaprika_platform_ids(rows):
    if not isinstance(rows,list) or any(not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}",x) for x in rows):
        raise ValueError("COINPAPRIKA_PLATFORMS_SCHEMA")
    return sorted(set(rows))

def dex_discover(rows):
    out=set()
    if not isinstance(rows,list):raise ValueError("DEX_DISCOVERY_SCHEMA")
    for r in rows:
        if not isinstance(r,dict):continue
        chain=r.get("chainId"); a=addr(chain,r.get("tokenAddress"))
        if a:out.add((chain,a))
    return out

def dex_pairs(rows,chain,addresses,seen):
    out={}
    if not isinstance(rows,list):raise ValueError("DEX_PAIR_SCHEMA")
    for r in rows:
        if not isinstance(r,dict) or r.get("chainId")!=chain:continue
        base=r.get("baseToken",{});a=addr(chain,base.get("address"))
        pair=r.get("pairAddress")
        if a not in addresses or not addr(chain,pair) or not eligible(base.get("symbol"),base.get("name")):continue
        px=num(r.get("priceUsd"));liq=num((r.get("liquidity") or {}).get("usd"))
        if not px or not liq or liq<1000:continue
        ident="dex:"+chain+":"+a+":"+addr(chain,pair)
        mc=num(r.get("marketCap"));fdv=num(r.get("fdv"));created=num(r.get("pairCreatedAt"))
        f={"pool_liquidity_usd":liq}
        for k,v in (("pool_base_reserve",num((r.get("liquidity") or {}).get("base"))),("pool_quote_reserve",num((r.get("liquidity") or {}).get("quote")))):
            if v is not None:f[k]=v
        # USD liquidity is a mark, not pure reserve flow. FDV/market cap is a
        # vendor dilution proxy; never interpret missing/invalid data as zero.
        if (v:=ratio(mc,fdv)) is not None:f["fdv_gap_proxy"]=1-v
        if created and 0<=seen-created/1000:
            f["pool_age_days"]=(seen-created/1000)/86400
            f["pool_new_7d"]=int(f["pool_age_days"]<=7)
        out[ident]={"id":ident,"source":"DEXSCREENER","asset":chain+":"+a,"chain":chain,"contract":a,"pair":addr(chain,pair),
                    "symbol":base.get("symbol",""),"price":px,"seen":seen,"provider_time":None,
                    "liquidity":liq,"features":f,"identity":"ONCHAIN_TOKEN_UNVERIFIED_UNDERLYING"}
    return out

def goplus_values(obj,address):
    if obj.get("code")!=1 or not isinstance(obj.get("result"),dict):raise ValueError("GOPLUS_SCHEMA")
    r=obj["result"].get(address)
    if not isinstance(r,dict):raise ValueError("GOPLUS_TOKEN_MISSING")
    f={}
    for k in ("owner_percent","creator_percent","buy_tax","sell_tax"):
        x=num(r.get(k))
        if x is not None and x<=1:f[k]=x
    for k in ("is_mintable","is_honeypot","is_blacklisted","transfer_pausable","can_take_back_ownership","is_proxy","hidden_owner"):
        if str(r.get(k)) in ("0","1"):f[k]=int(r[k])
    h=r.get("holders")
    if isinstance(h,list):
        items={}
        for x in h:
            if not isinstance(x,dict):continue
            a=x.get("address");v=num(x.get("percent"))
            if isinstance(a,str) and a and v is not None and v<=1:items[a.lower()]=v
        v=sorted(items.values(),reverse=True)
        if v and sum(v)<=1.000001:
            f["largest_reported_account"]=v[0];f["top10_reported_accounts"]=sum(v[:10])
    return f

def solana_values(obj,address,seen):
    if obj.get("code")!=1 or not isinstance(obj.get("result"),dict):raise ValueError("SOLANA_SECURITY_SCHEMA")
    r=obj["result"].get(address)
    if not isinstance(r,dict):raise ValueError("SOLANA_TOKEN_MISSING")
    f={}
    for k in ("mintable","freezable","closable","transfer_fee_upgradable","balance_mutable_authority","transfer_hook_upgradable"):
        v=r.get(k)
        if isinstance(v,dict) and str(v.get("status")) in ("0","1"):f[k]=int(v["status"])
    hs=r.get("holders")
    if isinstance(hs,list):
        accounts={}
        has_expiry=False
        for h in hs:
            a=h.get("token_account");pct=num(h.get("percent"))
            if isinstance(a,str) and pct is not None and pct<=1:accounts[a]=pct
            if str(h.get("is_locked"))=="1":
                for l in h.get("locked_detail",[]) or []:
                    t=num(l.get("end_time"))
                    if t and 0<=t-seen<=7*86400:has_expiry=True
        vals=sorted(accounts.values(),reverse=True)
        if vals and sum(vals)<=1.000001:
            f["largest_reported_account"]=vals[0];f["top10_reported_accounts"]=sum(vals[:10])
        if has_expiry:f["reported_lock_expiry_7d"]=1
    supply=num(r.get("total_supply"))
    if supply is not None:f["reported_total_supply"]=supply
    return f

def blockscout_values(token,holders,address):
    if str(token.get("address_hash",token.get("address",""))).lower()!=address.lower():raise ValueError("TOKEN_ID")
    supply=num(token.get("total_supply"))
    if not supply:raise ValueError("SUPPLY_MISSING")
    items=holders.get("items")
    if not isinstance(items,list):raise ValueError("HOLDERS_SCHEMA")
    seen={}
    for row in items:
        a=(row.get("address") or {}).get("hash");v=num(row.get("value"))
        if isinstance(a,str) and v is not None:seen[a.lower()]=v
    v=sorted(seen.values(),reverse=True)
    if not v or sum(v)>supply:raise ValueError("HOLDERS_SUPPLY_CONFLICT")
    return {"largest_reported_account":v[0]/supply,"top10_reported_accounts":sum(v[:10])/supply,"chain_total_supply_raw":supply}

def protocol_values(rows):
    # Do not sum multiple protocols associated with one token. A single
    # unambiguous exact gecko_id is required; TVL is not net flow.
    grouped=defaultdict(list)
    for r in rows:
        if isinstance(r,dict) and isinstance(r.get("gecko_id"),str) and num(r.get("tvl")) is not None:
            grouped[r["gecko_id"]].append(r)
    return {k:{"protocol_tvl_usd":num(v[0]["tvl"])} for k,v in grouped.items() if len(v)==1}

def protocol_keys(rows):
    """Build exact protocol ID and slug -> unambiguous token identity."""
    valid=protocol_values(rows);groups=defaultdict(set)
    for r in rows:
        g=r.get("gecko_id")
        if g not in valid:continue
        for kind,field in (("id","id"),("slug","slug")):
            v=r.get(field)
            if isinstance(v,(str,int)) and str(v):groups[(kind,str(v))].add(g)
    return {k:next(iter(v)) for k,v in groups.items() if len(v)==1}

def fee_values(obj,index):
    if not isinstance(obj,dict) or not isinstance(obj.get("protocols"),list):raise ValueError("FEE_SCHEMA")
    grouped=defaultdict(list)
    for p in obj["protocols"]:
        if not isinstance(p,dict):continue
        candidates=set()
        if isinstance(p.get("gecko_id"),str) and p["gecko_id"]:candidates.add(p["gecko_id"])
        for kind,field in (("id","defillamaId"),("slug","slug")):
            if (g:=index.get((kind,str(p.get(field))))) is not None:candidates.add(g)
        value=num(p.get("total24h"))
        if len(candidates)==1 and value is not None:grouped[next(iter(candidates))].append(value)
    # Multiple child/parent rows cannot be silently summed.
    return {k:v[0] for k,v in grouped.items() if len(v)==1}

def collect(state, get=get_json, clock=now):
    out={}; health={}; cycle=state.get("cycle",0)
    cooldowns=state.setdefault("cooldowns",{})
    def request(name,url,parser):
        try:
            if cooldowns.get(name,0)>clock():
                health[name]={"status":"COOLDOWN"};return None
            data=get(url);v=parser(data)
            health[name]={"status":"READY","rows":len(v)};return v
        except Exception as exc:
            code=exc.code if isinstance(exc,HTTPError) else None
            if code in (401,403,429):cooldowns[name]=clock()+6*3600
            health[name]={"status":"UNAVAILABLE","error":("HTTP_"+str(code)) if code else type(exc).__name__};return None
    # CoinPaprika free plan may omit circulating supply; absence stays missing.
    pap=request("COINPAPRIKA",PAPRIKA+"/tickers",lambda x:market_rows(x,"COINPAPRIKA",clock()))
    if pap:out.update(pap)
    platform_cache=state.get("coinpaprika_platform_cache",{})
    if not platform_cache or clock()-platform_cache.get("checked_at",0)>30*86400:
        platforms=request("COINPAPRIKA_CONTRACT_PLATFORMS",PAPRIKA+"/contracts",coinpaprika_platform_ids)
        if platforms:platform_cache={"ids":platforms,"checked_at":clock()};state["coinpaprika_platform_cache"]=platform_cache
    allowed_platforms=set(platform_cache.get("ids",[])) if clock()-platform_cache.get("checked_at",0)<=60*86400 else set()
    # Rotate pages instead of focusing only on the largest market caps. Page 1
    # always sampled to preserve benchmark and broad reference.
    for page in sorted({1,2+cycle%7}):
        cg=request("COINGECKO_"+str(page),CG+"/coins/markets?"+urlencode({"vs_currency":"usd","order":"market_cap_desc","per_page":250,"page":page}),lambda x:market_rows(x,"COINGECKO",clock()))
        if cg:out.update(cg)
    # Include all pending CoinGecko identities and matching control identities
    # independent of page rotation; source/time identity must not change.
    cg_ids={p["asset_id"].split(":",1)[1] for p in state.get("pending",{}).values() if p["source"]=="COINGECKO"}
    cg_ids.update(k.split(":",1)[1] for p in state.get("pending",{}).values() for k in p.get("controls",{}) if k.startswith("coingecko:"))
    for i in range(0,len(cg_ids),100):
        batch=sorted(cg_ids)[i:i+100]
        if i>=300:break
        existing=request("COINGECKO_PENDING_"+str(i),CG+"/coins/markets?"+urlencode({"vs_currency":"usd","ids":",".join(batch),"per_page":100}),lambda x:market_rows(x,"COINGECKO",clock()))
        if existing:out.update(existing)
    protocol_index={}
    def parse_protocols(raw):
        if not isinstance(raw,list):raise ValueError("PROTOCOL_SCHEMA")
        protocol_index.update(protocol_keys(raw))
        return protocol_values(raw)
    protocols=request("DEFILLAMA_PROTOCOLS",LLAMA+"/protocols",parse_protocols)
    if protocols:
        for row in out.values():
            if row["source"]=="COINGECKO" and row["asset"] in protocols:
                row["features"].update(protocols[row["asset"]]);row["protocol_provenance"]="DEFILLAMA_EXACT_GECKO_ID"
    for data_type,key in (("dailyFees","protocol_fees_usd"),("dailyRevenue","protocol_revenue_usd"),("dailyHoldersRevenue","protocol_holder_revenue_usd")):
        data=request("DEFILLAMA_"+data_type,LLAMA+"/overview/fees?"+urlencode({"excludeTotalDataChart":"true","excludeTotalDataChartBreakdown":"true","dataType":data_type}),lambda x:fee_values(x,protocol_index))
        if data:
            for row in out.values():
                if row["source"]=="COINGECKO" and row["asset"] in data:row["features"][key]=data[row["asset"]]
    def stable(obj):
        return {str(r["name"]).lower():num(r["totalCirculatingUSD"].get("peggedUSD")) for r in obj if isinstance(r.get("totalCirculatingUSD"),dict) and num(r["totalCirculatingUSD"].get("peggedUSD")) is not None}
    stable_data=request("DEFILLAMA_STABLE_CHAIN","https://stablecoins.llama.fi/stablecoinchains",stable)
    pool=state.setdefault("dex_universe",{})
    signals={}
    for label,path in (("profile","/token-profiles/latest/v1"),("paid_boost","/token-boosts/latest/v1"),("community_takeover","/community-takeovers/latest/v1"),("paid_ad","/ads/latest/v1")):
        data=request("DEX_"+label,DEX+path,dex_discover)
        if data is not None:
            for c,a in data:
                k=c+":"+a;pool.setdefault(k,{"chain":c,"address":a,"first":clock(),"last":0})
                signals.setdefault(k,[]).append(label)
    # Pending outcomes retain exact token identity first; new discoveries get
    # a bounded fair rotation. Never fetch by ticker or switch pair for outcome.
    due={p["asset"] for p in state.get("pending",{}).values() if p["source"]=="DEXSCREENER"}
    due.update(":".join(k.split(":")[1:3]) for p in state.get("pending",{}).values() for k in p.get("controls",{}) if k.startswith("dex:"))
    # Bound active discovery memory; retire stale entries only, preserve Git history.
    for k in list(pool):
        if k not in due and k not in signals and clock()-max(pool[k]["first"],pool[k]["last"])>30*86400:del pool[k]
    if len(pool)>1500:
        health["DEX_UNIVERSE"]={"status":"CAPACITY_REVIEW","count":len(pool)}
        # Keep pending first; excess candidates stay visible in discovery diagnostics.
        for k in sorted((k for k in pool if k not in due),key=lambda k:(pool[k]["last"],pool[k]["first"]))[:max(0,len(pool)-1500)]:del pool[k]
    ordered=sorted(pool,key=lambda k:(k not in due,pool[k]["last"],k))
    chosen=[k for k in ordered if k in due][:24]+[k for k in ordered if k not in due][:8]
    chosen+= [k for k in ordered if k not in chosen][:max(0,32-len(chosen))]
    by=defaultdict(list)
    for k in chosen:by[pool[k]["chain"]].append(pool[k]["address"]);pool[k]["last"]=clock()
    for c,addresses in by.items():
        for i in range(0,len(addresses),30):
            batch=addresses[i:i+30]
            pairs=request("DEX_PAIRS_"+c,DEX+"/tokens/v1/"+c+"/"+",".join(batch),lambda x:dex_pairs(x,c,set(batch),clock()))
            if not pairs:continue
            # Preserve pending pair, and use one deepest currently measured
            # pair per token for new registrations. Never sum pools.
            existing={p["asset_id"] for p in state.get("pending",{}).values()}|{k for p in state.get("pending",{}).values() for k in p.get("controls",{})}
            chosen_pairs={}
            for k,row in pairs.items():
                asset=row["asset"]
                if k in existing:out[k]=row
                if asset not in chosen_pairs or chosen_pairs[asset]["liquidity"]<row["liquidity"]:chosen_pairs[asset]=row
            for asset,row in chosen_pairs.items():
                for label in signals.get(asset,()):
                    row["features"]["observed_"+label]=1
                out[row["id"]]=row
    # A small rotating budget enriches CoinPaprika IDs with dated events and
    # venue structure. DEX contracts are linked only through its exact
    # platform+contract endpoint; ticker/symbol joins are forbidden.
    cp_rows=[r for r in out.values() if r["source"]=="COINPAPRIKA"]
    cp_last=state.setdefault("coinpaprika_enriched_last",{})
    pending_assets={p.get("asset") for p in state.get("pending",{}).values()}
    cp_rows.sort(key=lambda r:(r["asset"] not in pending_assets,cp_last.get("CP:"+r["asset"],0),r["asset"]))
    targets={}
    for row in cp_rows[:4]:targets.setdefault(row["asset"],[]).append(row)
    resolutions=state.setdefault("coinpaprika_contract_resolutions",{})
    dex_rows=[r for r in out.values() if r["source"]=="DEXSCREENER" and r.get("chain") in CP_PLATFORM]
    dex_rows.sort(key=lambda r:(r["asset"] not in pending_assets,cp_last.get("DEX:"+r["asset"],0),r["asset"]))
    resolver_jobs=[]
    for row in dex_rows:
        item=resolutions.get(row["asset"])
        platform=CP_PLATFORM[row["chain"]]
        if item and item.get("platform_id")==platform and clock()-item.get("checked_at",0)<=(90 if item.get("coin_id") else 7)*86400:
            if item.get("coin_id"):
                targets.setdefault(item["coin_id"],[]).append(row)
            continue
        if len(resolver_jobs)>=4 or platform not in allowed_platforms:continue
        key=row["asset"]
        url=PAPRIKA+"/contracts/"+platform+"/"+row["contract"]
        resolver_jobs.append((key,row,url))
    def resolve(job):
        key,row,url=job
        ident=request("COINPAPRIKA_CONTRACT_"+key.replace(":","_"),url,coinpaprika_contract_id)
        resolutions[key]={"coin_id":ident,"checked_at":clock(),"platform_id":CP_PLATFORM[row["chain"]]}
        cp_last["DEX:"+key]=clock()
        if ident:targets.setdefault(ident,[]).append(row)
    with ThreadPoolExecutor(max_workers=4) as executor:list(executor.map(resolve,resolver_jobs))
    # Keep two reserved breadth lanes: four provider coins and four exact
    # contract-linked DEX assets. De-duplicate canonical IDs after discovery.
    cp_ids={r["asset"] for r in cp_rows[:4]}
    dex_ids=[]
    for row in dex_rows:
        item=resolutions.get(row["asset"])
        if item and item.get("coin_id") and item["coin_id"] not in cp_ids and item["coin_id"] not in dex_ids:
            dex_ids.append(item["coin_id"])
        if len(dex_ids)>=4:break
    target_ids=list(dict.fromkeys(list(cp_ids)+dex_ids))[:8]
    # Include any CoinPaprika market row with the exact canonical ID.
    cp_by_id={r["asset"]:r for r in cp_rows}
    for ident in target_ids:
        if ident in cp_by_id:targets.setdefault(ident,[]).append(cp_by_id[ident])
    enrichers=[]
    for coin_id in target_ids:
        rows_for_id=targets.get(coin_id,[])
        def enrich(rs=rows_for_id,cid=coin_id):
            ev=request("COINPAPRIKA_EVENTS_"+cid,PAPRIKA+"/coins/"+cid+"/events",
                       lambda x:event_values(x,clock()))
            mk=request("COINPAPRIKA_MARKETS_"+cid,PAPRIKA+"/coins/"+cid+"/markets",
                       lambda x:market_values(x,clock()))
            for r in rs:
                if ev:
                    features,evidence=ev;r["features"].update(features);r["event_evidence"]=evidence
                    r["event_provenance"]="COINPAPRIKA_EXACT_COIN_ID"
                if mk:r["features"].update(mk);r["market_provenance"]="COINPAPRIKA_EXACT_COIN_ID"
                if ev or mk:cp_last[("CP:" if r["source"]=="COINPAPRIKA" else "DEX:")+r["asset"]]=clock()
            return bool(ev),bool(mk)
        enrichers.append(enrich)
    # Public API calls are light but kept under a fixed worker cap.
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda fn:fn(),enrichers))
    for cid,t in list(cp_last.items()):
        if clock()-t>90*86400:del cp_last[cid]
    for key,item in list(resolutions.items()):
        if clock()-item.get("checked_at",0)>(90 if item.get("coin_id") else 7)*86400:del resolutions[key]
    health["COINPAPRIKA_ENRICHMENT"]={"status":"READY" if cp_rows else "NO_COINPAPRIKA_ROWS",
        "selected_assets":len(target_ids),"new_contract_resolutions":sum(bool(resolutions.get(k,{}).get("coin_id")) for k,_,_ in resolver_jobs),
        "event_observations":sum(health.get("COINPAPRIKA_EVENTS_"+ident,{}).get("status")=="READY" for ident in target_ids),
        "market_observations":sum(health.get("COINPAPRIKA_MARKETS_"+ident,{}).get("status")=="READY" for ident in target_ids),
        "budget_calls_max":21,"coverage":"ROTATING_PROVIDER_IDS_AND_EXACT_CONTRACT_LINKS",
        "validated_contract_platforms":len(allowed_platforms)}
    # Independent address-based quote corroboration (not required for
    # source-only marks; disagreements are excluded from new registrations).
    dexrows=[r for r in out.values() if r["source"]=="DEXSCREENER"]
    if dexrows:
        names={"bsc":"bsc","polygon":"polygon","avalanche":"avax"}
        tokens={r["id"]:names.get(r["chain"],r["chain"])+":"+r["contract"] for r in dexrows}
        def quote(obj):return obj.get("coins",{})
        qs=request("DEFILLAMA_CONTRACT_QUOTES","https://coins.llama.fi/prices/current/"+",".join(sorted(set(tokens.values()))),quote)
        for r in dexrows:
            if stable_data:
                c={"bsc":"bsc","avalanche":"avalanche"}.get(r["chain"],r["chain"])
                if c in stable_data:r["features"]["chain_stable_supply_usd"]=stable_data[c]
            if qs:
                v=qs.get(tokens[r["id"]],{});px=num(v.get("price"));t=num(v.get("timestamp"))
                if px and t and 0<=clock()-t<=7200:
                    r["corroboration"]="AGREEMENT" if abs(px/r["price"]-1)<=.15 else "DISAGREEMENT"
    # Additional on-chain detailed source budget independent of breadth.
    # No public Solana largest-account calls: public RPC may disable method.
    candidates=sorted((r for r in out.values() if r["source"]=="DEXSCREENER" and r["chain"] in set(EVM)|{"solana"}),key=lambda r:(pool[r["asset"]].get("detail_last",0),r["chain"],r["asset"]))
    seen=set()
    for row in candidates:
        k=row["asset"]
        if k in seen:continue
        if len(seen)>=8:break
        seen.add(k);pool[k]["detail_last"]=clock()
        c,a=row["chain"],row["contract"]
        if c=="solana":
            gp=request("GOPLUS_SOLANA","https://api.gopluslabs.io/api/v1/solana/token_security?contract_addresses="+a,lambda x:solana_values(x,a,clock()))
            if gp:row["features"].update({"solana_"+k:v for k,v in gp.items()})
            continue
        gp=request("GOPLUS_"+c,"https://api.gopluslabs.io/api/v1/token_security/"+str(EVM[c])+"?contract_addresses="+a,lambda x:goplus_values(x,a))
        if gp:
            row["features"].update({"goplus_"+k:v for k,v in gp.items()})
    # Independent Blockscout budget. Rotate across supported chains separately
    # from GoPlus so unrelated early candidates cannot consume this source lane.
    chain_last=state.setdefault("blockscout_chain_last",{})
    bc_candidates=[r for r in out.values() if r["source"]=="DEXSCREENER" and r["chain"] in EXPLORERS]
    bc_candidates.sort(key=lambda r:(chain_last.get(r["chain"],0),pool[r["asset"]].get("blockscout_last",0),r["asset"]))
    used_chains=set();bc_count=0
    for row in bc_candidates:
        c,a=row["chain"],row["contract"]
        if c in used_chains:continue
        used_chains.add(c);bc_count+=1;chain_last[c]=clock();pool[row["asset"]]["blockscout_last"]=clock()
        host=EXPLORERS[c]
        def combined(x,host=host,contract=a):
            return blockscout_values(x,get(host+"/api/v2/tokens/"+contract+"/holders"),contract)
        bs=request("BLOCKSCOUT_"+c,host+"/api/v2/tokens/"+a,combined)
        if bs:row["features"].update({"blockscout_"+k:v for k,v in bs.items()})
        if bc_count>=3:break
    return out,health
