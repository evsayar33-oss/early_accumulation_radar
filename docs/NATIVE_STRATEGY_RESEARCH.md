# early_accumulation_radar: Veri önce, strateji sonra

Bu eklenti **araştırma amaçlıdır**; mevcut işlem stratejileri, PAPER veri
kayıtları, immutable deney saatleri, prod gate, Telegram ve broker ayarlarına
dokunmaz. Her gün Actions ile kendi mevcut kaynak kanıtını okur.

**Asıl veri kaynağı:** V8/V11/V13 ilk-gözlem perpetual ve equity evidence dalları.

**Repo içi ekonomik mantık:** Hareket öncesi akümülasyon, OI/funding/spread/cross-venue anomali; V9 vaka-kontrol, V11 birliktelik, V13 maliyetli işaretleme ayrı.

**Bloke terfi kriteri:** 4h snapshot sürekliliği ve 30 olay/200 kontrol olgunlaşmadan aday terfisi yok.

Gösterge/olay tekil fikirleri ve yalnızca ekonomik olarak anlamlı tamamlayıcı
eşleştirmeler, sürümü sabitlenmiş quant_superlab araştırma kataloğundan
çalıştırılır. Şimdilik bu kombinasyonlar yalnız tasarım kuyruğudur, **gerçek
strateji backtestleri değildir**. Kaynak verinin doğrudan doğrulanmış
olgunlaşmış sonuçları varsa yerel çalışmada ölçülür; yoksa hiçbir kazanç
veya kazanma oranı uydurulmaz.

**Kanıt saklama:** `research/strategy-mesh-evidence` ayrık dalında
`observations/strategy_mesh/observations.jsonl`; SHA-256 zinciri,
as-of zaman damgası, veri kaynak SHA'ları ve benzersiz verinin ayıklanması.
Aynı veriyi tekrar çalıştırmak yeni örnek yaratmaz. Değişen aynı-tarihli
veri ayrı revizyon sayılır; eski sonuçlar üzerine yazılmaz. Kaynak zamanının
geri sarılması hata üretir. Ayrıca 90 gün tutulan Actions JSON ve Markdown
raporları oluşur.

**Araştırmanın sıradaki aşaması:** repo içinde gerçekten yeterli gerçek
gözlem biriktikten sonra ilk gözlem anında sabitlenen sinyal ailesi,
kontrol grubu, tarihsel PIT ve risk/maliyet testleri, zaman sıralı bağımsız
OOS, gerçekçi fill ve ayrıca bağımsız forward değerlendirilmeli.
Başarı koşulları repo ekonomisine göre ayrı kalacak. Ancak o zaman
önce bağımsız PAPER değerlendirilebilir. Bu iş akışının kendisi asla
PAPER_ACCEPT, LIVE_ACCEPT, kurumsal alpha veya emir üretmez.

**Teknik güvenlik:** Üretim dosyalarını değiştirmez; yalnız kendi
reposunda ayrık araştırma dalına ve kendi Actions artifact'ına veri yazar.
Araştırma kodu `quant_superlab` kaynak commit'ine pinli:
`b5ca02a12d58730ac29b84badef8601b898540fe`. Diğer repo API'larına veya özel kaynaklara yazma yetkisi yoktur.
`Actions > Native data-first strategy research (NO ORDERS)` üzerinden
`workflow_dispatch` ile manuel başlatılabilir; günlük cron best effort.

## V18 strategy-first scope

EAR discovers transferable early-event **rules**, not symbol-specific
investment strategies. A V18 rule identity includes only the market, event
direction, feature conditions and their operator. BIST, US and crypto are
kept as distinct evidence populations because their horizons, thresholds
and sources differ. Within each market all eligible assets contribute
evidence to the same strategy, and cross-asset early correct detections
and equal-symbol-weighted stress results are reported in addition to
existing precision, recall and false-alert metrics.

The exact strategy catalogue has a single durable rank frontier per
market and shares identities and evidence fingerprints with the adaptive
research lane. Asset-specific scan/watch records from earlier revisions
are retained read-only in the hash-chained history, no longer advanced,
and cannot trigger alerts, priority allocations or PAPER approval.
Promising but thin **strategy** evidence enters a frozen market-wide
first-seen prospective watch, never a symbol-specific watch. Unavailable
evidence stays unresolved; genuine failure is retained. Existing
registered market-wide locks/holds and Telegram authorization rules
remain unchanged. New locks additionally check early detection across
multiple assets; the independent Superlab screen remains mandatory.


## Ortak kapsam ve kaynak politikası

`research_scope.json` içinde 8 boyutun yerel uygulama parmak izi bulunur. Kodun varlığı tamamlanmış deney veya ACCEPT değildir. Ana strateji değişmez; eksik veya gözlenemeyen boyut açık kalır.
