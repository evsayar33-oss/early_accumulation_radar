"""Only independently replicated discoveries and strong new research observations.
State is preserved before delivery; durable receipts prevent routine messages.
"""
from __future__ import annotations
import argparse,json,os
from pathlib import Path
from research_v4.v13_notify import deliver

DIGEST_MS=7*86_400_000

def events(report):
    entries=[]
    for d in report["new_decisions"]:
        if d["status"]=="FORWARD_REPLICATED_RESEARCH_ONLY":
            r=d.get("rule",{})
            entries.append(("decision:"+d["lock_id"],f"Bağımsız ileri test doğrulandı · {r.get('market','')} · {r.get('direction','')}"))
    for s in report["new_shadows"]:
        entries.append(("shadow:"+s["lock_id"],f"Koşullu sanal izleme · {s['rule']['market']} · 90 gün (fiyat işaretlemesi)"))
    for a in report.get("new_alerts",[]):
        entries.append(("alert:"+a["id"],f"{a['market']} · {a['symbol']} · {'YÜKSELİŞ' if a['direction']=='UP' else 'DÜŞÜŞ'} ÖNCÜ OLAY ARAŞTIRMASI"))
    return entries

def format_lines(lines):
    if not lines:return None
    return "EAR V18 | YENİ ARAŞTIRMA KANITI\n"+"\n".join(lines)+"\nGerçek emir, kesin kazanç veya Superlab ACCEPT değildir."

def _rule_text(rule):
    joiner=" VE " if rule.get("operator","all")=="all" else " VEYA "
    return f"{rule.get('market','?')} {rule.get('direction','?')}: "+joiner.join(
        ("" if wanted else "DEĞİL ")+name for name,wanted in rule.get("terms",[]))

def digest_message(report):
    """A compact weekly audit, not a market alert or routine scan message."""
    tests=report.get("new_test_summary",[])
    if not tests and not report.get("active_locks"):return None
    reasons={}
    for item in tests:reasons[item["reason"]]=reasons.get(item["reason"],0)+1
    lines=["EAR V18 | HAFTALIK ARAŞTIRMA ÖZETİ",
           f"Yeni benzersiz test: {len(tests)} · Toplam gerçek test: {report.get('total_actual_tests',0)}",
           "Kulvarlar: "+", ".join(f"{k}={v}" for k,v in sorted(report.get("test_lanes",{}).items())),
           "Sonuçlar: "+", ".join(f"{k}={v}" for k,v in sorted(reasons.items()))]
    for item in tests[:3]:
        lift="?" if item.get("lift") is None else f"{item['lift']:.2f}"
        lines.append(f"• {_rule_text(item['rule'])} · {item['reason']} · lift {lift} · n={item['rows']}")
    locks=report.get("active_locks",[])
    if locks:
        lines.append("İleri testte: "+" | ".join(_rule_text(x["rule"]) for x in locks[:2]))
    lines.append("Aynı kural + aynı veri yeniden test edilmez; başarısızlık yeni hipotez kulvarını değiştirir.")
    lines.append("Bu araştırma raporudur; AL/SAT, PAPER onayı veya gerçek emir değildir.")
    return "\n".join(x for x in lines if not x.endswith(": "))

def message(report):
    if report.get("schema")!="EAR.adaptive.v18.1":raise ValueError("V18_REPORT_SCHEMA")
    return format_lines([text for _,text in events(report)])

def main():
    p=argparse.ArgumentParser();p.add_argument("--report",required=True)
    p.add_argument("--ledger");p.add_argument("--receipts");a=p.parse_args()
    current=json.loads(Path(a.report).read_text())
    if not a.ledger or not a.receipts:
        print(deliver(message(current),os.environ.get("TELEGRAM_BOT_TOKEN"),os.environ.get("TELEGRAM_CHAT_ID")));return
    from research_v4.v18_adaptive import iter_state,DAY
    latest=None
    for batch in iter_state(a.ledger):latest=batch["observed_ms"]
    if latest is None:raise ValueError("V18_NO_VERIFIED_NOTIFICATION_HISTORY")
    path=Path(a.receipts)
    delivered=json.loads(path.read_text()) if path.exists() else {}
    queue={}
    for b in iter_state(a.ledger):
        r={"new_decisions":b["decisions"],"new_shadows":b.get("shadows",[]),
           "new_alerts":[x for x in b.get("alerts",[]) if latest-x["seen"]<=DAY]}
        for key,txt in events(r):
            if key not in delivered and (key in queue or len(queue)<8):queue[key]=txt
    queue=list(queue.items())
    milestone=format_lines([v for _,v in queue])
    last_digest=int(delivered.get("weekly-digest",0))
    weekly=None
    if latest-last_digest>=DIGEST_MS:
        weekly=digest_message(current)
    body="\n\n".join(x for x in (milestone,weekly) if x) or None
    status=deliver(body,os.environ.get("TELEGRAM_BOT_TOKEN"),os.environ.get("TELEGRAM_CHAT_ID"))
    print(status)
    if status=="ALPHA_RESEARCH_MILESTONE_DELIVERED":
        delivered.update({k:latest for k,_ in queue})
        if weekly:delivered["weekly-digest"]=latest
        tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(delivered,sort_keys=True,indent=2)+"\n");tmp.replace(path)

if __name__=="__main__":main()
