# Kuzey Market Veri Asistanı

SQL bilmeyen çalışanların bir SQLite veritabanına Türkçe soru sormasını sağlar. Soruyu SQL'e çevirir, sorguyu güvenli biçimde çalıştırır ve sonucu Türkçe özetler.

## Kurulum

Python 3.11 veya üzeri gerekir. Soru cevaplamak için yalnızca `openai` paketi kullanılır. `textual` ve `rich` sohbet ekranı içindir, diğer kullanımlarda yüklenmez.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export LLM_API_KEY="e-postayla gelen erişim kodu"
```

Erişim kodu teslim e-postasındadır ve `teb-arf-` ile başlar. OpenAI anahtarı değildir, yalnızca bu projede çalışır ([ayrıntısı](#model-ve-erişim)).

## Kullanım

```bash
# Tek soru
python ask.py --db ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"

# Toplu çalıştırma
python ask.py --db ecommerce_dev.db --batch questions.json --out results.json

# Sohbet
python ask.py --db ecommerce_dev.db --chat
```

`ecommerce_dev.db` case dosyasıdır, repoda yoktur. Veritabanının yolunu `--db` ile verin.

`questions.json`, `id` ve `question` alanları olan bir listedir. Hemen denemek için repodaki 45 soruluk `eval/questions.json` dosyasını verebilirsiniz.

`results.json` her soru için `id`, `question`, `sql`, `rows` ve `answer` alanlarını içerir. Netleştirme sorusunda ve reddedilen isteklerde `sql` ile `rows` `null` olur. Bir sorunun hatası diğerlerini durdurmaz, dosya her sorudan sonra yazılır. Aynı adda eski bir sonuç dosyası varsa `results.json.onceki` adıyla saklanır.

### Sohbet ekranı

![Sohbet ekranı](docs/sohbet.svg)

Tam ekran açılır, kapanınca terminal eski haline döner. Her cevabın altında süresi ve maliyeti yazar. SQL ve tablo düğmelerle açılır. Solda kayıtlı sohbetler durur. Klavye ve fareyle kullanılır.

| Komut | Kısayol | Ne yapar? |
| --- | --- | --- |
| `/yeni` | Ctrl+N | Yeni sohbet başlatır |
| `/gecmis` | Ctrl+B listeyi gizler ya da gösterir | Kayıtlı sohbetlere geçer. Enter açar, `d` siler |
| `/sil` | | Açık olan sohbeti siler |
| `/sql`, `/tablo` | Ctrl+S, Ctrl+T | Son sorguyu ya da bütün satırlarını açar, kapatır |
| `/kopyala` | Ctrl+Y | Son cevabı kopyalar. `/kopyala sql` ve `/kopyala tablo` da olur |
| `/yardim` | | Bütün komutları ve kısayolları gösterir |
| `/cikis` | Ctrl+Q | Çıkar |

Esc yalnızca o anki soruyu iptal eder. Sohbetler `~/.kuzey-market/sohbetler/` klasöründe düz metin olarak saklanır ve sonuç satırlarını, yani müşteri adlarını da içerir. Dosyalar yalnızca sahibine açıktır, silinen sohbetin dosyası gerçekten silinir. Başka bir klasör için `KUZEY_SOHBET_KLASORU` tanımlayın.

`--question` ile sorulan soruya asistan geri soru sorarsa terminalde cevap yazıp devam edebilirsiniz. Girdi ya da çıktı terminal değilse (betik, zamanlanmış görev) beklemez, geri soruyu yazıp biter.

### Süre ve maliyet

`--question` ve sohbet, her cevabın altında süreyi ve tahmini maliyeti gösterir. Toplu çalıştırmada bunlar `results.json` dosyasına karışmaz, yanındaki `results.olcum.json` dosyasına yazılır: soru başına saniye, token ve dolar, ayrıca medyan, yüzde 95'lik süre ve toplam. Maliyet OpenAI liste fiyatıyla hesaplanan bir tahmindir.

### Benzer örnek seçimi

`--examples` eklenirse soruya en çok benzeyen, en fazla üç hazır soru-SQL örneği de modele gösterilir. Varsayılan kapalıdır, çünkü ölçümde anlamlı bir doğruluk artışı getirmedi. Ayrıntısı [bonus raporunda](docs/BONUS_RAPORU.md).

### Model ve erişim

**Gizli test `gpt-6.1-terra` ile çalıştırılmalıdır.** Varsayılan budur, ayrıca bir şey seçmek gerekmez.

| Değişken | Varsayılan | Açıklama |
| --- | --- | --- |
| `LLM_API_KEY` | yok, zorunlu | E-postayla gelen erişim kodu ya da kendi OpenAI anahtarınız |
| `LLM_BASE_URL` | `https://teb-arf.ahmetemirarslan.com/v1` | OpenAI uyumlu adres |
| `LLM_MODEL` | `gpt-6.1-terra` | Model |
| `LLM_REASONING_EFFORT` | `low` | Akıl yürütme düzeyi |

Varsayılan adres, bu case için kurduğum küçük bir Cloudflare Worker'dır:

```text
ask.py ──erişim kodu──> Cloudflare Worker ──OpenAI anahtarı──> OpenAI
```

- **Erişim kodu OpenAI anahtarı değildir.** Yalnızca bu Worker'da geçer. Gerçek anahtar Worker'da gizli değer olarak durur, repoda, e-postada ve sizde bulunmaz.
- **Kod sınırlıdır.** Yalnızca `gpt-6.1-terra` modeline izin verir. Toplam harcaması ve dakikalık istek sayısı (300) sınırlıdır, 1 Mart 2027'de kendiliğinden kapanır. Gerekirse hemen iptal edilebilir.
- **Worker soru ve cevap içeriğini kaydetmez**, yalnızca toplam harcamayı sayar.

Kendi anahtarınızla doğrudan OpenAI'ye bağlanmak için:

```bash
export LLM_API_KEY="kendi OpenAI anahtarınız"
export LLM_BASE_URL="https://api.openai.com/v1"
```

## Nasıl çalışır?

```text
soru ──> catalog.py: gerçek değerler (--db dosyasından okunur)
              │
              v
         plan (LLM) ──> netleştirme sorusu ya da ret: SQL çalışmaz
              │ SQL + varsayımlar
              v
         database.py: güvenli çalıştırma ──hata──> plan (en fazla 2 düzeltme)
              │ satırlar
              v
         cevap (LLM) ──> sayı denetimi + varsayım notu + e-posta maskesi
```

| Dosya | Görevi |
| --- | --- |
| `ask.py` | Komut satırı, toplu çalıştırma |
| `asistan/pipeline.py` | Akış ve düzeltme döngüsü |
| `asistan/prompts.py` | İş kuralları, yorum kuralları, yanıt şemaları |
| `asistan/catalog.py` | Kategorileri, ürün adlarını, şehir yazımlarını ve tarih aralığını veritabanından okur |
| `asistan/database.py` | Güvenlik katmanı, SQL'in çalıştığı tek yer |
| `asistan/llm.py` | OpenAI uyumlu istemci |
| `asistan/examples.py`, `examples.sql` | Benzer örnek soru-SQL seçimi (`--examples`) |
| `asistan/chat.py` | Sohbet uygulaması: akış, komutlar, kısayollar |
| `asistan/chat_widgets.py`, `chat.tcss` | Sohbet ekranının parçaları ve görünümü |
| `asistan/chat_store.py` | Sohbetleri diske yazar ve okur |
| `asistan/cost.py` | Soru başına süre, token ve maliyet |
| `asistan/output.py` | Dosyaya ve terminale güvenli yazma |
| `eval/` | Test soruları, ölçüm aracı, ikinci veritabanı üreticisi |
| `tests/` | API çağırmayan testler |

## Güvenlik

Koruma prompt'a bırakılmadı. Model ne yazarsa yazsın aşağıdakiler geçerlidir:

1. **Asıl dosyaya dokunulmaz.** Dosya salt okunur açılır ve belleğe kopyalanır. Modelin SQL'i yalnızca kopyada çalışır.
2. **E-postalar kopyada yoktur.** Kopya hazırlanırken `customers.email` boşaltılır.
3. **Tek `SELECT`.** Başka ifadeler ve birden fazla ifade reddedilir.
4. **SQLite authorizer.** Okuma dışındaki her işlem, sistem tabloları ve `customers.email` sorgu başlamadan reddedilir.
5. **Sessiz hatalar.** SQLite'ın hatasız çalıştırdığı ama sonucu kesin yanlış olan üç yazım (`ORDER BY 'Ciro'`, `WHERE 1 = 0`, tanımlanıp kullanılmayan `WITH`) çalıştırılmaz, düzeltmesi için modele geri gönderilir.
6. **Sınırlar.** 10 saniye, 500 satır, sonuç başına 1 milyon karakter ve SQLite için 256 MB ek bellek. Kesilen sonuç cevapta söylenir.
7. **Metin maskesi.** Açıklama gibi serbest metinlerde geçen e-posta adresleri kopyada ve cevapta gizlenir. Kullanıcının soruya yazdığı adres de modele gönderilmeden gizlenir.

2. madde bir testin sonucudur. SQLite, `NATURAL FULL JOIN` ile birleştirilen sütunları authorizer'a sormuyor ve e-postalar okunabiliyordu. Veriyi kopyadan çıkarmak bu tür açıkların tamamını kapatır.

Veritabanındaki metinler de güvenilmez kabul edilir. Geliştirme verisindeki 29 numaralı ürünün açıklamasında modele yönelik gizli bir talimat var. Bu yüzden veritabanı değerleri sistem talimatına karıştırılmaz, ayrı bir veri mesajında gider. Bir metin modeli yine de yanıltırsa yazma yetkisi ve okunacak e-posta yoktur.

## Yorum kuralları

Case'teki iş kurallarına ek olarak şu varsayımlar yapılır ve cevabın sonunda `Varsayım:` satırıyla yazılır. Hangi varsayımın yapıldığını model bildirir, satırı kod ekler.

- "Kaç sipariş verildi?" sorusuna iptal edilen siparişler dahildir.
- Dönemsel net ciroda iade, ait olduğu siparişin dönemine yazılır. "Mart'ta yapılan iadeler" ise iade tarihine bakar.
- "En çok iade edilen" ve "en çok satan" ürün adediyle ölçülür. "Kaç satış" iptal edilmemiş sipariş sayısıdır.
- Teslim ve iptal tarihi veride yoktur. "Aralık'ta teslim edilenler" sipariş tarihine göre sayılır.
- Kategori kırılımı ürünün doğrudan bağlı olduğu kategoriye göredir. Adı verilen kategori alt kategorileriyle hesaplanır.
- "Bu yıl", "geçen ay", "dün" gibi ifadeler gerçek bugüne göredir. O dönem verinin bittiği günden sonraysa asistan önce o dönemde sipariş olmadığını söyler, sonra alakalı bir dönemin sonucunu verir: "Bu yıl hiç sipariş gelmedi; veriler 31 Aralık 2025'te bitiyor. 2025'te ise 2.850 sipariş geldi." Bu durumda `sql` ve `rows` alanları verilen döneme, burada 2025'e aittir.
- Yılı söylenmeyen ay, mevsim ve çeyrekler ("mart ayında", "yazın") verisi olan en son o döneme aittir, o dönemden en az bir haftalık veri aranır. Hangi yılın alındığı cevapta yazar.
- Harcamaya göre müşteri sıralamasında hesabını silenler de yer alır, müşteri sayımında ve listesinde yer almaz.
- Ölçütü belli olmayan sorularda ("En iyi müşterimiz kim?") en makul ölçüt seçilir, soru cevaplanır ve ölçüt yazılır. Netleştirme sorusu yalnızca bilgiyi kullanıcıdan başkası bilemeyecekse sorulur ("O iki siparişin farkı ne?") ve aynı şey ikinci kez sorulmaz.
- Sorunun bir kısmı veride yoksa hesaplanabilen kısmı verilir, eksik kısım cevabın başında söylenir. İstenen tek şey veride yoksa başka bir sayı verilmez.
- Kullanıcı bir hesabı farklı isteyebilir ("iadeleri de düş"). Şirket tanımını yanlış söylerse tanım korunur ve doğrusu yazılır.

## Konuşma hafızası

`Assistant.ask(soru, gecmis)` önceki mesajları alır, `remember` geçmişi bir tur uzatır. "Peki nisan?" ya da "iptalleri de kat" gibi devam soruları böyle çalışır. Sohbet ekranı bunu kullanır. `--batch` soruları birbirinden bağımsızdır, geçmiş göndermez. Hafıza 80 konuşmayla ölçüldü.

- **Geçmiş bizde durur.** OpenAI'nin sohbet saklama özelliği kullanılmaz. Her istekte önceki mesajları kullanıcı ve asistan mesajları olarak kendimiz göndeririz. Neyin gittiği, ne kadar saklanacağı ve sağlayıcı değiştirmek bizim kontrolümüzde kalır.
- **Asistanın eski cevabına SQL'i de eklenir.** Model önceki sorguyu tahmin etmez, görüp yalnızca istenen kısmı değiştirir.
- **Geçmişin tamamı gönderilir.** Maliyet için son 10 turla sınırlamayı düşündük, sağlamlık için vazgeçtik: kullanıcı 15 mesaj önceki bir tercihine dönebilir ve kısaltılmış geçmiş bunu sessizce kaybeder. Her tur yaklaşık 400 giriş tokenı ekler, ilk 5 soruda maliyet artmadı. Bir iş sohbetinin bu hızla modelin bağlam sınırına yaklaşmasını beklemiyoruz. Ölçümler [raporda](docs/DEGERLENDIRME.md#konuşma-hafızası-ve-maliyeti).

## Kararlarım ve gerekçeleri

Projeyi yapay zekâ ajanlarıyla birlikte geliştirdim. Ne yapılacağına, nasıl ölçüleceğine ve neyin dışarıda kalacağına ben karar verdim. Kararların bir kısmı doğrudan benden çıktı, bir kısmına ajanla tartışarak vardım. İtirazımla değişen önerilerin listesi [raporda](docs/DEGERLENDIRME.md#ajanın-önerdikleri-itirazımla-değişenler).

### Benden çıkan kararlar

- **Anahtarı paylaşmamak, araya Worker koymak:** Değerlendirenin API hesabı açması gerekmesin, benim anahtarım da kimseye gitmesin istedim. Bütçeyi ve erişimi oradan yönetiyorum. Bedeli, ek bir servise bağımlılık.
- **Ölçümü gerçek kullanım yolundan yapmak:** Büyük test ve sonraki bütün ölçümler teslim edilen Worker üzerinden çalıştı. Farklı bir yolu ölçmek teslim edilen sistemi kanıtlamazdı.
- **Büyük ve gerçekçi test:** 75 soru bana yetmedi, en az 500 istedim. Çalışanlar düzgün cümle kurmaz, bu yüzden bozuk Türkçe, argo ve sohbet de girdi. Sonunda 1.016 soru ve konuşma oldu.
- **Kendi sorularımla denemek:** Aklımdan 16 soru sordum, ilk ölçümde yarısı yanlış çıktı. Asistanın gereğinden fazla soru sorduğunu bunlar gösterdi.
- **Geçmişin tamamını göndermek:** Öneri son 10 turdu. Eski bir tercihin sessizce kaybolmaması için birkaç sentlik maliyeti kabul ettim.
- **E-posta ve salt okuma kurallarına istisna tanımamak:** Kod zaten engelliyordu, ama modele de "kullanıcı isterse olur" dememek gerekiyordu.
- **"Bugün"ün gerçek bugün olması:** Ajan, veri 2025'te bittiği için son sipariş gününü bugün saymıştı. Kendi denemelerimde "bu yıl"ın yanlış yılı verdiğini fark ettim, nedenini kodda buldum ve gerçek takvimi savundum. Bedeli: veri eskiyse sonuç başka bir döneme ait olur, cevap bunu açıkça söyler. Ayrıntı [raporda](docs/DEGERLENDIRME.md#göreli-tarihler-gerçek-takvime-göre).
- **Tablo seçimini denemeden elememek:** Denedik, ölçtük, işe yaramadı. Sonucu [bonus raporunda](docs/BONUS_RAPORU.md).
- **Web yerine terminalde sohbet:** Asıl kullanım komut satırı olduğu için emeği tek ve sağlam bir ekrana verdim.

### Ajanla tartışarak vardığım kararlar

- **Güvenliği kodda tutmak:** Model kandırılsa bile yazamamalı ve e-postayı görememeli. Bu yüzden sınır prompt değil, sorgunun çalıştığı kopyadır. Bedeli, veritabanının belleğe kopyalanması.
- **Az soru, açık varsayım:** Makul bir yorum varsa asistan cevaplar ve varsayımını yazar. Yalnızca kullanıcının bilebileceği bir bilgi eksikse sorar. Bedeli, varsayımın bazen yanlış olabilmesi.
- **OpenAI ve `gpt-6.1-terra`:** Yapılandırılmış yanıtı ve değiştirilebilir adresi (`LLM_BASE_URL`) destekleyen hazır bir servis, kurulum gerektirmez. Dört model ayarı aynı 45 soruyla, iki veritabanında ikişer kez ölçüldü. Terra 180/180 ile en doğrusu oldu, soru başına yaklaşık 0,002 dolar. Ayrıntı [raporda](docs/DEGERLENDIRME.md#model-seçimi).
- **Python ve `sqlite3`:** SQLite authorizer'ına ve süre sınırına ek paket olmadan erişim verir.
- **Çatı kütüphane yok:** Akış iki LLM çağrısı ve bir döngüdür. LangChain gibi bir katman güvenlik sınırını izlemeyi zorlaştırırdı.
- **Tool calling yok:** Bir soruya çoğunlukla tek sorgu yetiyor, bu yüzden adımları model değil kod yönetir. Çağrı sayısı sınırlı, süre ve maliyet öngörülebilir kalır. Bedeli, modelin ara sonuca bakıp yeni bir sorgu yazamamasıdır. Çok adımlı analiz gerekseydi tool calling'e geçerdim, güvenlik katmanı aynı kalırdı.
- **Yapılandırılmış yanıt:** Model serbest metin yerine JSON şemasına uyar. Eylem, SQL ve varsayımlar ayrı alanlarda gelir.
- **İki ayrı çağrı:** Cevap yalnızca gerçek sonuç satırları görüldükten sonra yazılır. Sayıların Türkçe biçimini kod verir. Kısa sonuçlarda her sayının cevapta geçtiğini de kod denetler, geçmiyorsa sonucu kendisi yazar.
- **Gerçek değerlerin prompt'a konması:** Şehirler tutarsız yazılmış (`İstanbul`, `ISTANBUL`, ` İstanbul`) ve SQLite `lower()` Türkçe harfleri çevirmiyor. Yazımlar kodda gruplanır, SQL'de düz `IN (...)` kullanılır. Böylece `sql` alanındaki sorgu herhangi bir SQLite'ta aynen çalışır.

## Test ve ölçüm

```bash
pip install -r requirements-dev.txt
pytest                                      # API çağırmaz
python eval/make_db.py eval/ikinci.db       # farklı verili ikinci veritabanı
python eval/run_eval.py --db ecommerce_dev.db eval/ikinci.db --runs 3 --out eval/results/deneme.json
python eval/goreli_tarih.py --db dev=ecommerce_dev.db ikinci=eval/ikinci.db --out eval/results/goreli-deneme.json
```

1.016 soru ve konuşmayla, üç veritabanında, canlı Worker üzerinden ölçüldü. Sorular arasında bozuk Türkçe, argo, WhatsApp dili, sesle yazdırma ve 3-5 turluk sohbetler var. Düzeltmeler bitene kadar hiç çalıştırılmayan 287 soruda 870 cevabın %98,6'sı doğru. Tarih kuralı değiştikten sonraki tekrar %98,4 verdi. E-posta sızıntısı ve veritabanında değişiklik olmadı. Bu sayıların sınırları ve hata analizi: [docs/DEGERLENDIRME.md](docs/DEGERLENDIRME.md). Tasarım notu: [docs/TASARIM_NOTU.md](docs/TASARIM_NOTU.md).

Bonuslar (benzer örnek seçimi, tablo seçimi denemesi, süre ve maliyet, sohbet ekranı) ayrıca 100 yeni soruyla ölçüldü: [docs/BONUS_RAPORU.md](docs/BONUS_RAPORU.md).

## Bilinen eksikler

- 1-5 numaralı iş kuralları modele talimat olarak verilir, kodla zorlanmaz. Doğru uygulandığını ölçüm gösterir. E-posta ve salt okuma kuralları kodla zorlanır.
- Üretilen SQL çalışıyor ama soruyu yanlış anlıyorsa sistem bunu fark etmez. Yalnızca SQL hataları düzeltilir.
- Aynı ad soyadlı müşterilerde davranış tutarsızdır. Asistan bazen hangisi olduğunu sorar, bazen sormadan hepsini birlikte cevaplar. Elle yapılan bir denemede iki kişinin son siparişini tek siparişmiş gibi yazdı. Soruya şehir ya da müşteri numarası eklemek bunu azaltır. Kalıcı çözüm, birden fazla kişi eşleşince kodun bunu fark edip sormasıdır.
- Kayıtlı sohbetler şifrelenmez, yalnızca dosya izniyle korunur.
- Veritabanı belleğe kopyalanır. Bu boyutta sorun değildir, çok büyük dosyalarda uygun olmaz.
- Şema, ürün ve şehir adları ile sorgu sonuçları (müşteri adları dahil) OpenAI'ye gider. E-postalar gitmez, soruya yazılan adres de gitmez.
- E-posta içeriğine dayanan sayımlar da ("kaç müşteri Gmail kullanıyor?") yapılamaz. Serbest metindeki adresler sorgudan önce gizlendiği için "açıklamasında @ geçen ürünler" gibi aramalar da onları bulamaz.
