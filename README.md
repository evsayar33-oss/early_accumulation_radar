# Early Accumulation Radar — V1 research foundation

[![CI](https://github.com/evsayar33-oss/early_accumulation_radar/actions/workflows/ci.yml/badge.svg)](https://github.com/evsayar33-oss/early_accumulation_radar/actions/workflows/ci.yml)

**Research-only / NO REAL TRADES.** Free public **spot** top-of-book observations from Binance, OKX, Bybit, Bitget, Gate, Kraken and Coinbase for BTC / ETH / SOL. Strict quote age, schema, crossed-book, bid/ask and two-venue agreement checks. Missing or blocked providers are reported and never silently fabricated.

### Run
```sh
python -m unittest discover -s tests -v
python -m radar.scan --output out/latest.json
```

On GitHub: Actions > **Public spot multi-venue research scan** > **Run workflow**. The workflow is also scheduled at 17 and 47 minutes UTC every hour after merging. It uploads a per-run JSON artifact (30-day retention). GitHub timing is not real-time or guaranteed.

### What V1 does not do
No person/manipulator identification; no accumulation prediction; no continuous signed trade tape or CVD; no full depth or verified fills; no real or simulated trades; no backtest-based performance claims; no paid APIs. Top-book imbalance is a *snapshot observation*, not a predictive entry signal. Exchange outages and response incompatibilities remain visible.

### Roadmap (requires separate measured evidence)
V2: true trade tape + event timestamps + historical snapshots + immutable forward ledger and cost-envelope model.
V3: freeze and independently test accumulation/distribution signal families versus controls; paper fills and prospective NAV; DEX/security and US stocks/BIST added only after provider verification.

Setup/API documentation: [docs/API_KEYS_TR.md](docs/API_KEYS_TR.md). Secrets listed there are **reserved only**, not used by V1.

## V2 research extension (proposed in PR #2)

The V2 module adds independently timestamped public Binance/OKX/Bybit recent-trade *samples*, completed Binance 1m quote-volume and taker-buy-volume features, and strictly labeled OKX volume-only fallback. All accumulation and distribution flags remain **HYPOTHESIS_ONLY**, not actionable BUY/SELL signals. The branch smoke diagnostic executes real public API calls and writes JSON workflow artifacts.

Once merged, the new `Research V2 sampled tape and immutable evidence` Action runs on first main push, on demand and twice per hour (scheduled UTC :11/:41). Forward evidence is hash chained into `paper/early-radar-v2`; failure to push causes a red workflow. No missing intervals are backfilled. Optional advisory messages to Telegram require `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` already configured in Actions Secrets. See [V2 technical notes](docs/V2_RESEARCH_TR.md).

**Not yet implemented:** simulated fills/PAPER NAV, predictive win rates, US stocks/BIST/DEX execution-ready feeds, historical statistically independent validation. Real trading remains disabled.

## V4 original-target research tracks (separate from legacy large-cap crypto V3)

V3's BTC/ETH/SOL-led historical study failed its performance screen and **does not** establish profitability for the originally intended low-float / concentrated ownership / shallow-liquidity universe.

* DEX public discovery: `.github/workflows/v4_original_universe.yml` — a non-trading token-pair candidate and data-health sampler.
* **BIST + US small-cap free input diagnostics**: `.github/workflows/v4_equities.yml` — KAP/Yahoo, Nasdaq/Yahoo, optional SEC/optional free DataCedar. First-seen price and volume evidence is SHA-linked on independent `research/v4-equity-evidence` branch. A non-executable forward event outcome study runs only on observed future sessions, never on synthetic fills.
* Neither BIST nor US **float percentage, ownership concentration, depth, point-in-time historical universe or splits/dividends** is verified by this free-source sampler. PIT historical profitability, new PAPER NAV and real trading remain explicitly **blocked**. The existing large-cap crypto research/PAPER state remains unchanged.

Free source setup, transparent coverage limits and gate details: [V4 BIST/US research guide](docs/V4_EQUITIES_FREE_SOURCES_TR.md).

## V17 gerçek MVRV araştırması

Haftalık `V17 Real MVRV research (NO TRADING)` işi, Coin Metrics Community kaynağında hem piyasa değeri hem realized cap bulunan BTC ve ETH için gerçek MVRV’yi hesaplar. Fiyat tabanlı vekiller MVRV diye adlandırılmaz. `MVRV < 1`, yalnız keşif döneminde sabitlenen yüzdelikler ve expanding Z-score kuralları kronolojik doğrulama bölümünde, maliyet sonrası ve çakışmayan 90 günlük olaylarla ölçülür. İlk eşik teması dip veya alım sinyali değildir; sonuçlar Quant Superlab doğrulaması olmadan PAPER/Telegram işlem bildirimi üretemez.

## V18: başarısızlıktan öğrenen erken olay araştırması

[Yeni V18 adaptif araştırma hattı](docs/V18_ADAPTIVE_DISCOVERY_TR.md) V8/V13
anlık veri boşluklarından bağımsız gerçek kapanmış borsa mumlarıyla olay
sonuçlarını, kaçırılan hareketleri ve yanlış alarmları kaydeder. Eaverse
göstergeleri, Quant Superlab bağımsız doğrulaması ve tarihli Global Capital
Radar bağlamı kullanılır. Mevcut PAPER ve arşivlere dokunulmaz. Yeni
araştırma dalı `research/v18-adaptive-evidence` yalnız kanıtlar içindir;
gerçek emir veya resmi ACCEPT oluşturmaz.

## Araştırma Kapsamı ve Kontrol Alanı

- V18 `strategy_exact_coverage`: kaynak tanımı bulunan özellikler, boole değeri yoksa da katalogda yer alır; `BLOCKED_EVIDENCE` sıraları korunur. Henüz hiçbir kaynak tanımı olmayan özelliklerin veri açığı ayrıca raporlanır.
- `strategy_forward`: ölçülmüş stratejiler ve sırada planlanan tanımlı kombinasyonlar için bağımsız ileri kayıt. Tarihsel başarı veya minimum geçmiş işlem sayısı artık giriş kapısı değildir.
- Yetersiz 180 günlük dönem mühürlenir, sonraki çalışmada farklı kimlikli ve örtüşmeyen yeni dönem başlar. İlk dönem değiştirilmez. `previous_epoch` bağlantısı denetlenebilir.
- Piyasa çapında strateji (varlık başına sinyal gözlemi) ve PAPER/LIVE onayı ayrı tutulur; sonuçlar araştırma kanıtıdır.

- Büyük V18 tarama kayıtları 8 MiB dosya parçalarına kayıpsız ayrılır. Parça zinciri ve mantıksal kayıt özeti doğrulanır; eksik veya değiştirilmiş parça bütün taramayı geçersiz kılar. Aktif V18 kayıtları 40 MiB eşiğini geçince kapanmış parçalar içerik adresli GitHub Release arşivine kopyalanıp yeniden indirilerek SHA-256 ve boyut ile doğrulanır. Git kaydına manifest eklenir; tüm eski parça zinciri ve mantıksal kayıtları yeniden oynatılır. Arşiv eksik/bozuksa çalışma durur; eski veri silinmez. Aktif yazma sınırı 96 MiB korunur. Üretim zinciri doğrulaması sabit 1 GiB sınırı yerine ölçülen disk ve RAM ile çalışır. Doğrulanmış geçmiş, RAM bütçesi büyüdüğünde geçici SQLite dosyasına taşınır; arşivdeki deneyler eksiksiz kalır. Eski liste tabanlı API için 1 GiB koruması sürer. Fiziksel kaynak yetmezse açık hata verilir; sınırsız kapasite iddia edilmez.
- V18 ileri evren taraması Bitget ve Gate spot veri kimliklerini perpetual sözleşmelerden ayrı gözlemler. Bitget doğrulanmış kripto spot; Gate sınıfı doğrulanmamış yerel spot token olarak raporlanır. Yeni ve düşük likiditeli varlıklar için geçmiş veri şartı yoktur; bunlar PAPER veya işlem yetkisi değildir.
- V18 bekleyen kripto olaylarında güncel mum penceresi eksikse, aynı borsadan tam 15 dakikalık yerel sonuç penceresi sınırlı yeniden istenir; çakışan mumlar tutarlı olmalıdır. Eksik sonuçlar yedi gün içinde yeniden denenir, sonra eksik veri olarak kapanır. Eski gözlem ve sonuçlar değiştirilmez.

### V18 technical × fund-flow research

The scheduled V18 job preregisters up to 54 fixed, market-wide comparisons for
future observations: quiet-volume Z-score, compression release, and release
with 20-bar rolling VWAP distance (an observable proxy, not investor cost
basis). Each up/down setup compares three arms on the same verified-flow
population: technical-only, technical with positive flow, and technical with
negative flow. Zero and unavailable flow are distinct. IBIT, IWM and SGOV are
context proxies for crypto, US and BIST respectively; none is market-wide
underlying flow (SGOV in particular is not BIST fund flow).

Use `flow_synthesis` in the [V18 evidence report](https://github.com/evsayar33-oss/early_accumulation_radar/blob/research/v18-adaptive-evidence/research_archive/v18/latest.json)
to see the arms, measured sample counts, stressed mark returns, and forward
status. No rollout/backfill of older flow data, new scheduler, or live/paper
permission is added. A registration or zero samples is not a result.


## Araştırma kapsamı — ortak Superlab kontrolü

- [Native research Actions](../../actions/workflows/native_strategy_research.yml): `research_scope.json` teknik, temel/olay, hesaplama, yön, işlem, sentez, bağımsız doğrulama ve kapasite boyutlarını ayırır. `IMPLEMENTATION_PRESENT_NOT_TEST_PROOF` gerçek test sonucu değildir.
- Yerel veri yalnız kendi repo iş akışında; tek gerçek kaynak, sınırlı iş paketleri, mevcut guardian arşivi. PAPER ve LIVE onayından bağımsız.
- Mevcut kapsam motorları kendi katalog ve ileri kanıt kapılarıyla çalışmaya devam eder.

### V18 sonuçlarında örneklem belirsizliği (Eaverse istatistik denetimi)

Yeni gerçek testlerin precision, recall ve false-positive rate alanları için ayrı paydalar ve betimsel Wilson %95 aralıkları raporlanır. Eksik örneklem null kalır. Çapraz varlık bağımlılığı, örtüşen olaylar ve çoklu deneme etkisi düzeltilmiş değildir; hiçbir keşif eşiği, kural kimliği, ileri test, PAPER veya Telegram karar kuralı değişmez. Eski kayıtlar yeniden yazılmaz.

### V18 yeni kripto araştırma kapsamı ve performans
Yeni araştırma piyasa çapında aynı kuralın varlıklar arası aktarımına odaklanır. Ölçülmüş negatif exact kuralların aynı tarihsel keşif testi tekrar edilmez, fakat bağımsız ileri gözlem ayrı kanıttır: negatif geçmiş, yetersiz veri veya erken pozitif sinyal yokluğu tek başına ileri gözlemi engellemez veya kapatmaz. Açık ileri kayıtlar, koşullu PAPER ve izlemeler korunur; yeterli tamamlanmış negatif ileri sonuç yeniden aynı deneyi başlatmaz, yetersiz kanıt yeni dokunulmamış döneme devredebilir. PAPER/LIVE onay kuralları değişmez. Aynı gözlem aralığına ait ileri değerlendirmeler tek geçici pencereyi paylaşır. Eski varlığa özel yürütücü ve kendi testleri ana daldan kaldırılır; geçmiş commit ve kanıtlar korunur. V8/V13 ve diğer üretici/okuyucular bağımlılıkları çözülmeden durdurulmaz. Kayıpsız arşiv kodlaması ayrı gerçek-veri ve bağımsız okuyucu doğrulaması gerektirir.


### Crypto ownership & supply-shock research (V1)

Kriptoya özel bağımsız araştırma: [kapsam, kaynaklar ve sınırlamalar](docs/CRYPTO_SUPPLY_RESEARCH_TR.md). [Action](../../actions/workflows/crypto_supply_research.yml), [kanıt dalı](../../tree/research/crypto-supply-evidence/research_archive/crypto_supply). CoinGecko/CoinPaprika arzı, DefiLlama protokol ekonomisi, GoPlus/Blockscout sahiplik ve kontrat yetkileri, DEX havuzları; CoinPaprika tarihli olayları, spot piyasa/venue dağılımı ve exact kontrat adresinden coin kimliği çözümü eklendi. 95 özellik, 20.495 katalog koşulu; gerçek ilk gözlem sonrası 4/24/72 saat sonuçları. Kripto dışı yeni giriş yok, emir/PAPER onayı yok. Önceki V5/V18 ve PAPER kanıtları değişmez.


## Crypto motor synthesis

V18 crypto strategy experiments now combine with a rotating sample of crypto supply and ownership conditions when a fresh, unambiguous provider/ticker join exists. See [V18_CRYPTO_MOTOR_SYNTHESIS.md](docs/V18_CRYPTO_MOTOR_SYNTHESIS.md) for the time, coverage, and identity limits. The lane is first-seen and research-only.

### Crypto supply synthesis capacity
The supply motor writes seconds; V18 converts source clocks to milliseconds conservatively, without backfill. The supply state is restored byte-for-byte from a hash-verified checkpoint (legacy raw state still readable); above 8 MiB an economical compressed immutable base and one bounded cumulative delta reuse content-addressed chunks (fixed-part fallback for noncanonical or uneconomic input). The old 16 MiB state-only write ceiling is replaced with measured memory/disk headroom and the 128 MiB bounded logical checkpoint guard; receipt and report limits remain separate. The V18 consumer reads only a fresh, hash-bound snapshot projection from the exact source commit, not the supply motor's growing historical stats, pending records or receipts. Old source commits use a verified legacy fallback. No pending strategy or outcome is removed, no research gate changes. Guardian measures supply state, transport, receipts and context separately. Actual savings and natural consumer continuity must be verified.

V18's optional materialized cache now streams ordered records with a shared feature-key dictionary, retaining unknown and non-boolean values exactly; its authoritative archive format and all physical hash checks are unchanged. Cache v2 is isolated from v1 and falls back on any integrity/headroom error. Availability-aware supply condition rotation keeps the full catalogue, selects at most the existing per-source quota only from co-observed inputs, reports unavailable counts, and uses the exact chosen conditions for plans. No evidence backfill or new acceptance gate.
