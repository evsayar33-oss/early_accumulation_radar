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
- DEXScreener latest profiles, boosts, ads, community takeovers ve exact
  token pools; yeni havuz, FDV farkı, aynı havuzun base/quote reserve ve USD
  likidite değişimi. Reklam/boost kanıtı talep veya manipülasyon kanıtı değildir.
- GoPlus EVM ve Solana beta: en büyük hesap, ilk 10 raporlanan hesap,
  var olan mint/freeze/blacklist/transfer/vergi yetkileri, bildirilmiş 7 günlük
  kilit bitişi; hesap cüzdan veya gerçek kişi değildir, LP/bridge/kurumsal
  hesaplar ayrıştırılamıyorsa toplanmaz. Solana beta erişim sınırlı olabilir.
- Blockscout Ethereum, Base, Optimism, Arbitrum exact kontrat ve ilk holder
  sayfası. En büyük raporlanan hesap oranı, tam sahiplik dağılımı değil.
- DefiLlama exact Gecko ID TVL, günlük ücret, gelir ve token sahiplerine
  atfedilen gelir. Birden fazla protokol aynı ID'ye bağlı ise birleştirilmez.
  Stablecoin chain arzı likidite bağlamı, USD TVL saf net sermaye akışı değildir.
  DefiLlama contract quote DEX ile doğrulama; farklı fiyatlar yeni test açmaz.

## Deney ve zaman
62 sayısal/olay özelliği; 148 tek koşul ve 10.560 anlamlı iki koşul (10.708)
katalogda. Tek koşullar sürekli, çiftler 48'lik rotasyon, yeterli gelişim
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
Ücretli izin gerektiren geniş vesting/unlock takvimi, stake/unstake takvimi,
etiketli CEX cüzdan net akışı, gerçek ekonomik sahip, tüm zincirlerin tarihsel
holder dağılımı, governance/exploit/listing resmi yayın zamanı kapsamı eksik.
Hiçbiri tahminle veri haline getirilmez. Güvenilir ücretli ya da ücretsiz
timestamped kaynak bulunmuşsa ayrı adapter ve test ile eklenebilir.
