# Kuzey Market Veri Asistanı

SQL bilmeyen çalışanların bir SQLite veritabanına Türkçe soru sormasını sağlar. Soruyu SQL'e çevirir, sorguyu güvenli biçimde çalıştırır ve sonucu Türkçe özetler.

## Kurulum

Python 3.10 veya üzeri gerekir. Tek bağımlılık `openai` paketidir.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export LLM_API_KEY="size iletilen erişim kodu"
```

## Kullanım

```bash
# Tek soru
python ask.py --db ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"

# Toplu çalıştırma
python ask.py --db ecommerce_dev.db --batch questions.json --out results.json
```

`ecommerce_dev.db` case dosyasıdır, repoda yoktur. Veritabanının yolunu `--db` ile verin.

`results.json` her soru için `id`, `question`, `sql`, `rows` ve `answer` alanlarını içerir. Netleştirme sorusunda ve reddedilen isteklerde `sql` ile `rows` `null` olur. Bir sorunun hatası diğerlerini durdurmaz, dosya her sorudan sonra yazılır.

### Model ve erişim

**Gizli test `gpt-6.1-terra` ile çalıştırılmalıdır.** Varsayılan budur, ayrıca bir şey seçmek gerekmez.

| Değişken | Varsayılan | Açıklama |
| --- | --- | --- |
| `LLM_API_KEY` | yok, zorunlu | Erişim kodu ya da kendi OpenAI anahtarınız |
| `LLM_BASE_URL` | `https://teb-arf.ahmetemirarslan.com/v1` | OpenAI uyumlu adres |
| `LLM_MODEL` | `gpt-6.1-terra` | Model |
| `LLM_REASONING_EFFORT` | `low` | Akıl yürütme düzeyi |

Varsayılan adres, OpenAI'ye istek ileten küçük bir Cloudflare Worker'dır. Gerçek anahtar yalnızca orada durur, repoda ve sizde bulunmaz. Erişim kodu 1 Mart 2027'ye kadar geçerlidir, toplam harcaması ve dakikalık istek sayısı (120) sınırlıdır. Worker soru içeriğini kaydetmez. Kendi anahtarınızla doğrudan OpenAI'ye bağlanmak için:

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
| `eval/` | Test soruları, ölçüm aracı, ikinci veritabanı üreticisi |
| `tests/` | API çağırmayan testler |

## Güvenlik

Koruma prompt'a bırakılmadı. Model ne yazarsa yazsın aşağıdakiler geçerlidir:

1. **Asıl dosyaya dokunulmaz.** Dosya salt okunur açılır ve belleğe kopyalanır. Modelin SQL'i yalnızca kopyada çalışır.
2. **E-postalar kopyada yoktur.** Kopya hazırlanırken `customers.email` boşaltılır.
3. **Tek `SELECT`.** Başka ifadeler ve birden fazla ifade reddedilir.
4. **SQLite authorizer.** Okuma dışındaki her işlem, sistem tabloları ve `customers.email` sorgu başlamadan reddedilir.
5. **Sınırlar.** 10 saniye, 500 satır, sonuç başına 1 milyon karakter ve SQLite için 256 MB ek bellek. Kesilen sonuç cevapta söylenir.
6. **Metin maskesi.** Açıklama gibi serbest metinlerde geçen e-posta adresleri kopyada ve cevapta gizlenir.

2. madde bir testin sonucudur. SQLite, `NATURAL FULL JOIN` ile birleştirilen sütunları authorizer'a sormuyor ve e-postalar okunabiliyordu. Veriyi kopyadan çıkarmak bu tür açıkların tamamını kapatır.

Veritabanındaki metinler de güvenilmez kabul edilir. Geliştirme verisindeki 29 numaralı ürünün açıklamasında modele yönelik gizli bir talimat var. Bu yüzden veritabanı değerleri sistem talimatına karıştırılmaz, ayrı bir veri mesajında gider. Bir metin modeli yine de yanıltırsa yazma yetkisi ve okunacak e-posta yoktur.

## Yorum kuralları

Case'teki iş kurallarına ek olarak şu varsayımlar yapılır ve cevabın sonunda `Varsayım:` satırıyla yazılır. Hangi varsayımın yapıldığını model bildirir, satırı kod ekler.

- "Kaç sipariş verildi?" sorusuna iptal edilen siparişler dahildir.
- Dönemsel net ciroda iade, ait olduğu siparişin dönemine yazılır. "Mart'ta yapılan iadeler" ise iade tarihine bakar.
- "En çok iade edilen" ve "en çok satan" ürün adediyle ölçülür.
- Kategori kırılımı ürünün doğrudan bağlı olduğu kategoriye göredir. Adı verilen kategori alt kategorileriyle hesaplanır.
- "Geçen ay" gibi ifadeler verideki son sipariş tarihine göredir.
- Harcamaya göre müşteri sıralamasında hesabını silenler de yer alır, müşteri sayımında ve listesinde yer almaz.
- Ölçütü belli olmayan sorularda ("En iyi müşterimiz kim?") netleştirme sorusu sorulur.

## Seçimlerin gerekçesi

- **OpenAI ve `gpt-6.1-terra`:** Yapılandırılmış yanıtı ve değiştirilebilir adresi (`LLM_BASE_URL`) destekleyen hazır bir servis, kurulum gerektirmez. Dört model ayarı aynı 45 soruyla, iki veritabanında ikişer kez ölçüldü. Terra 180/180 ile en doğrusu oldu, soru başına yaklaşık 0,002 dolar. Ayrıntı [raporda](docs/DEGERLENDIRME.md#model-seçimi).
- **Python ve `sqlite3`:** SQLite authorizer'ına ve süre sınırına ek paket olmadan erişim verir.
- **Çatı kütüphane yok:** Akış iki LLM çağrısı ve bir döngüdür. LangChain gibi bir katman güvenlik sınırını izlemeyi zorlaştırırdı.
- **Yapılandırılmış yanıt:** Model serbest metin yerine JSON şemasına uyar. Eylem, SQL ve varsayımlar ayrı alanlarda gelir.
- **İki ayrı çağrı:** Cevap yalnızca gerçek sonuç satırları görüldükten sonra yazılır. Sayıların Türkçe biçimini kod verir. Kısa sonuçlarda her sayının cevapta geçtiğini de kod denetler, geçmiyorsa sonucu kendisi yazar.
- **Gerçek değerlerin prompt'a konması:** Şehirler tutarsız yazılmış (`İstanbul`, `ISTANBUL`, ` İstanbul`) ve SQLite `lower()` Türkçe harfleri çevirmiyor. Yazımlar kodda gruplanır, SQL'de düz `IN (...)` kullanılır. Böylece `sql` alanındaki sorgu herhangi bir SQLite'ta aynen çalışır.

## Test ve ölçüm

```bash
pip install -r requirements-dev.txt
pytest                                      # API çağırmaz
python eval/make_db.py eval/ikinci.db       # farklı verili ikinci veritabanı
python eval/run_eval.py --db ecommerce_dev.db eval/ikinci.db --runs 3 --out eval/results/deneme.json
```

Geliştirmede kullanılmayan 15 soruluk saklı sette 90/90 (iki veritabanı, üç tekrar), canlı Worker üzerinden uçtan uca denemede 150/150 doğru sonuç alındı. Bu sayıların sınırları ve hata analizi: [docs/DEGERLENDIRME.md](docs/DEGERLENDIRME.md). Tasarım notu: [docs/TASARIM_NOTU.md](docs/TASARIM_NOTU.md).

## Bilinen eksikler

- 1-5 numaralı iş kuralları modele talimat olarak verilir, kodla zorlanmaz. Doğru uygulandığını ölçüm gösterir. E-posta ve salt okuma kuralları kodla zorlanır.
- Üretilen SQL çalışıyor ama soruyu yanlış anlıyorsa sistem bunu fark etmez. Yalnızca SQL hataları düzeltilir.
- Sohbet hafızası yoktur. Netleştirme sorusundan sonra soru baştan, daha açık yazılmalıdır.
- Veritabanı belleğe kopyalanır. Bu boyutta sorun değildir, çok büyük dosyalarda uygun olmaz.
- Şema, ürün ve şehir adları ile sorgu sonuçları (müşteri adları dahil) OpenAI'ye gider. E-postalar gitmez.
- E-posta içeriğine dayanan sayımlar da ("kaç müşteri Gmail kullanıyor?") yapılamaz.
