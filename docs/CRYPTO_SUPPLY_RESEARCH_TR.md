# Kripto sahiplik, arz ve protokol şoku — V1
Bağımsız araştırma; gerçek işlem, PAPER onayı veya manipülasyon tespiti değildir.
Kripto sağlayıcı kimlikleri ve DEX zincir+sözleşme+havuz adresi kullanılır;
sembol üzerinden cüzdan, hisse veya başka borsadaki fiyat birleştirilmez.
On-chain tokenin gerçek ekonomik dayanağı teyit edilmiyorsa açıkça
ONCHAIN_TOKEN_UNVERIFIED_UNDERLYING olarak raporlanır. Bilinen stablecoin ve
tokenized stock/leveraged isimleri hedef dışında tutulur. V18 ve eski
kanıt defterleri değişmez.

## Kaynaklar
- CoinGecko markets (rotasyon + açık testlerin exact ID fiyatları), isteğe
  bağlı ücretsiz COINGECKO_DEMO_API_KEY. Ücretsiz erişim her koşulda garantili değil.
- CoinPaprika tickers (ücretsiz kişisel araştırma; dolaşım arzı ücretsiz planda
  boş olabilir; eksik alan sıfır sayılmaz).
- CoinPaprika olay takvimi (`/coins/{exact_coin_id}/events`) ve işlem yeri
  listesi (`/coins/{exact_coin_id}/markets`). Bunlar 8 CoinPaprika varlığı ve
  en fazla 4 exact kontrat eşleşmesi için döner. Desteklenen CoinPaprika
  kontrat platformları API'den doğrulanıp 30 gün önbelleğe alınır. Kontrat eşleşmesi yalnızca
  zincir platformu + sözleşme adresi endpoint'i ile yapılır; sembol eşleştirmesi
  yoktur. Olay metninden sınırlı ve açıkça bildirilen aileler çıkarılır;
  sağlayıcı yayın zamanı vermediği için geçmişe dönük duyuru zamanı veya
  nedensellik iddia edilmez. İşlem yerlerinde güncel ve aykırı işaretlenmemiş
  spot hacim özetleri kullanılır. Varlık başına her tur en fazla 2 istek,
  en fazla 21 istek/tur; platform listesi normalde ayda bir yenilenir. Üst sınır
  teorik olarak 7.560 ek istek/aydır. CoinPaprika fiyat taraması da aynı ücretsiz 20.000
  istek/ay IP kotasını paylaşır. Ücretsiz katman kişisel kullanım içindir ve
  `Powered by CoinPaprika` atfı ister; ticari kullanım için ücretsiz lisans
  varsayılmaz.
- DEXScreener latest profiles, boosts, ads, community takeovers ve exact
  token pools; yeni havuz, FDV farkı, aynı havuzun base/quote reserve ve USD
  likidite değişimi. Reklam/boost kanıtı talep veya manipülasyon kanıtı değildir.
- GoPlus EVM ve Solana beta: en büyük hesap, ilk 10 raporlanan hesap,
  var olan mint/freeze/blacklist/transfer/vergi yetkileri, bildirilmiş 7 günlük
  kilit bitişi; hesap cüzdan veya gerçek kişi değildir, LP/bridge/kurumsal
  hesaplar ayrıştırılamıyorsa toplanmaz. Solana beta erişim sınırlı olabilir.
- Blockscout exact-kontrat holder kaynağı Ethereum, Base, Optimism, Arbitrum,
  Gnosis, Polygon, Celo, Unichain, Ink, Soneium, Scroll ve zkSync ağlarına
  genişletildi. Desteklenen ağlar ayrı bütçede tur başına en fazla 3 farklı
  zincir olarak döner; her aday GoPlus seçimini tüketmez. Bu kamu explorer'ları
  rate-limit veya geçici erişim engeli uygulayabilir; yalnızca başarılı cevap
  kapsama sayılır. En büyük raporlanan hesap oranı, tam sahiplik dağılımı değil.
- DefiLlama exact Gecko ID TVL, günlük ücret, gelir ve token sahiplerine
  atfedilen gelir. Birden fazla protokol aynı ID'ye bağlı ise birleştirilmez.
  Stablecoin chain arzı likidite bağlamı, USD TVL saf net sermaye akışı değildir.
  DefiLlama contract quote DEX ile doğrulama; farklı fiyatlar yeni test açmaz.

## Deney ve zaman
95 sayısal/olay özelliği; 204 tek koşul ve 20.291 anlamlı iki koşul (20.495)
katalogda. Yeni olay aileleri ve borsa yeri/hacim yoğunlaşması özellikleri bu
sayılara dahildir. Tek koşullar sürekli, çiftler 48'lik rotasyon, yeterli gelişim
örneğinde her iki yön başarısızsa en fazla 96 eşik mutasyonu. Holdout sonuçları
mutasyonu yönlendirmez. Gerçek test sayısı kayıt/sonuç ile ayrı raporlanır.
4/24/72 saat, iki yön, aynı sağlayıcı ve benzeyen likiditeli kontroller,
%0,7 ve %1,4 betimsel maliyet, gerçek DEX/CEX işlem maliyeti değildir.
Gözlemden sonraki ilk gerçek mark başlangıçtır, öncesi hareket ayrı raporlanır;
geç veya eksik mark censored. Tam OHLC yolu, intraday stop/TP fill'i ve
gerçek zamanlı ölçüm iddia edilmez. 4/24/72 saat alternatif çıkış süreleridir.
Aynı sağlayıcı ve varlık için açık dönemler örtüşmez. 360 açık kayıt üst sınırı,
kaynak başına 120 ve tur başına 4 yeni kayıt, 32 exact DEX aday/8 derin tarama,
kalan keşif kaynaklarında geniş kapsam; tüm evren tamamlandı denmez.
16 MiB state kapasite kontrolü, önceki hash başı doğrulaması ve immutable
per-run receipt; kapasite sınırı şeffaf hata, kanıt silinmez.

## Üretim
Action: Crypto ownership, supply and protocol shock research (NO ORDERS),
2 saatte bir hedef sıklık. Kanıt: research/crypto-supply-evidence,
research_archive/crypto_supply/latest.json, state.json ve receipts/.
GitHub gecikmesi gerçek zamanlılık garantisi değildir. İlk tur sonuç üretmez.
Kaynak kısıtlarında bağımsız kaynaklar devam eder; HTTP 401/403/429 cooldown.
CoinPaprika olay/piyasa ek taraması en fazla 20 varlık isteği/tur ile sınırlıdır;
ayda bir platform listesi isteği eklenir. Teorik üst sınır yaklaşık 7.560 ek
istek/aydır. Fiyat taraması ve aynı IP'yi kullanan diğer
işlemler kotayı paylaşır.
Ücretli izin gerektiren geniş vesting/unlock takvimi, stake/unstake takvimi,
etiketli CEX cüzdan net akışı, gerçek ekonomik sahip, tüm zincirlerin tarihsel
holder dağılımı, governance/exploit/listing resmi yayın zamanı kapsamı eksik.
Hiçbiri tahminle veri haline getirilmez. Güvenilir ücretli ya da ücretsiz
timestamped kaynak bulunmuşsa ayrı adapter ve test ile eklenebilir.

Kaynak araştırmasında CoinMarketCal ücretsiz katmanında ayda 3.000 çağrı
bulundu; hesap ve API anahtarı gerekir, ücretsiz veride 24 saat gecikme vardır.
Şok öncesi zamanlama için yetersiz kaldığından otomatik hatta bağlanmadı.
DefiLlama, unlock verisini vesting sözleşmeleri ve belgelenmiş tahsis
takvimlerinden oluşturduğunu belirtir; tüm veri kategorilerine API erişimi
ücretli API planındadır. Ücretsiz planda bu kapsama erişim varsayılmadı.
Proje bazlı açık vesting sözleşmeleri bulunabilir, ancak doğrulanmış kontrat ve
varlık bağlantısı olmadan güvenilir genel takvim üretmez.
